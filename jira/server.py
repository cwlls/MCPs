# Copyright 2026 Chris Wells <chris@rhza.org>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# /// script
# dependencies = [
#   "mcp[cli]>=2.3.0,<3",
#   "httpx>=0.27.0"
# ]
# ///

"""
Jira Data Center MCP Server
Exposes JQL search as a tool over stdio transport for use with Claude Code.
"""

import os
import json
import time
import uuid
import hashlib
import logging
import threading
from collections import deque
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer

# --- Configuration via environment variables ---
JIRA_BASE_URL = os.environ.get("JIRA_BASE_URL", "")          # e.g. https://jira.yourcompany.com
JIRA_USERNAME = os.environ.get("JIRA_USERNAME", "")
JIRA_PASSWORD = os.environ.get("JIRA_PASSWORD", "")           # password or personal access token
JIRA_PAT = os.environ.get("JIRA_PAT", "")                     # alternative: bearer token

# create_issue rate limiting: at most N creations per rolling window (seconds).
JIRA_CREATE_RATE_LIMIT = int(os.environ.get("JIRA_CREATE_RATE_LIMIT", "5"))
JIRA_CREATE_RATE_WINDOW = int(os.environ.get("JIRA_CREATE_RATE_WINDOW", "60"))

# resolve_ticket rate limiting: at most N resolutions per rolling window (seconds).
JIRA_RESOLVE_RATE_LIMIT = int(os.environ.get("JIRA_RESOLVE_RATE_LIMIT", "5"))
JIRA_RESOLVE_RATE_WINDOW = int(os.environ.get("JIRA_RESOLVE_RATE_WINDOW", "60"))

# How long (seconds) a pending confirmation token stays valid after preview.
JIRA_CONFIRM_TTL = int(os.environ.get("JIRA_CONFIRM_TTL", "300"))

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("jira-mcp")

mcp = MCPServer("jira-server")


def _auth_headers() -> dict[str, str]:
    """Build auth headers. Supports basic auth or personal access token (bearer)."""
    if JIRA_PAT:
        return {"Authorization": f"Bearer {JIRA_PAT}"}
    return {}  # httpx basic auth is passed separately


def _auth_kwarg() -> dict:
    """Return httpx auth kwarg for basic auth, or empty dict for PAT."""
    if JIRA_PAT:
        return {}
    if JIRA_USERNAME and JIRA_PASSWORD:
        return {"auth": (JIRA_USERNAME, JIRA_PASSWORD)}
    return {}


# --- rate limiters (in-process, thread-safe) -------------------------------
_rate_lock = threading.Lock()
_rate_events: dict[str, deque[float]] = {}


def _rate_limit_check(bucket: str, limit: int, window: int) -> dict | None:
    """
    Enforce a rolling-window rate limit for a named bucket.

    Returns an error dict if the limit is exceeded, otherwise records the
    timestamp and returns None. Only call this when the guarded action is
    actually about to happen (not on preview/dry-run).
    """
    now = time.monotonic()
    with _rate_lock:
        events = _rate_events.setdefault(bucket, deque())
        # Drop events outside the window.
        while events and now - events[0] > window:
            events.popleft()

        if len(events) >= limit:
            retry_after = int(window - (now - events[0])) + 1
            return {
                "error": "rate_limited",
                "detail": (
                    f"{bucket} is limited to {limit} action(s) per "
                    f"{window}s. Try again in ~{retry_after}s."
                ),
                "retry_after_seconds": retry_after,
            }

        events.append(now)
        return None


# --- pending confirmations (server-issued, single-use UUID tokens) ---------
# A destructive action must first be previewed. The preview generates a random
# UUID that the server stores, bound to a hash of the exact payload. The token
# is unguessable, so an agent cannot skip the preview by fabricating a token
# and calling straight through with confirm=True. On confirm the token is
# verified against the payload and consumed (single-use).
_confirm_lock = threading.Lock()
_pending_confirms: dict[str, tuple[str, float]] = {}  # token -> (payload_hash, created)


def _payload_hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()
    ).hexdigest()


def _issue_confirmation(payload: dict) -> str:
    """Register a pending confirmation for a payload and return a fresh UUID."""
    token = uuid.uuid4().hex
    now = time.monotonic()
    with _confirm_lock:
        # Opportunistically purge expired tokens.
        expired = [t for t, (_, ts) in _pending_confirms.items()
                   if now - ts > JIRA_CONFIRM_TTL]
        for t in expired:
            del _pending_confirms[t]
        _pending_confirms[token] = (_payload_hash(payload), now)
    return token


def _consume_confirmation(token: str, payload: dict) -> dict | None:
    """
    Validate and consume a confirmation token against a payload.

    Returns an error dict if the token is missing, unknown, expired, or does
    not match the payload. On success the token is deleted (single-use) and
    None is returned.
    """
    if not token:
        return {
            "error": "confirmation_required",
            "detail": (
                "confirm=True requires a confirmation_token issued by a prior "
                "preview call (confirm=False). No token was supplied."
            ),
        }
    now = time.monotonic()
    with _confirm_lock:
        entry = _pending_confirms.pop(token, None)
        if entry is None:
            return {
                "error": "confirmation_required",
                "detail": (
                    "Unknown or already-used confirmation_token. Call again "
                    "with confirm=False to obtain a fresh token, then resubmit."
                ),
            }
        payload_hash, created = entry
        if now - created > JIRA_CONFIRM_TTL:
            return {
                "error": "confirmation_expired",
                "detail": (
                    f"confirmation_token expired (valid for {JIRA_CONFIRM_TTL}s). "
                    "Call again with confirm=False to obtain a fresh token."
                ),
            }
        if payload_hash != _payload_hash(payload):
            return {
                "error": "confirmation_required",
                "detail": (
                    "confirmation_token does not match the submitted fields. "
                    "The request changed since preview; call with confirm=False "
                    "to review the new values and get a fresh token."
                ),
            }
    return None


_STANDARD_SEARCH_FIELDS = {
    "summary", "status", "assignee", "priority", "issuetype", "created", "updated",
}


def _simplify_field(value):
    """Reduce a Jira field value to something readable (name/value/key)."""
    if isinstance(value, list):
        return [_simplify_field(v) for v in value]
    if isinstance(value, dict):
        for k in ("displayName", "name", "value", "key"):
            if k in value:
                return value[k]
    return value


@mcp.tool()
async def search_issues(
    jql: str,
    max_results: int = 50,
    fields: str = "summary,status,assignee,priority,issuetype,created,updated",
) -> str:
    """
    Search Jira issues using a JQL query.

    Args:
        jql: A JQL query string, e.g. 'project = MYPROJ AND status = "In Progress"'
        max_results: Maximum number of issues to return (default 50, max 1000)
        fields: Comma-separated list of fields to include in results.
                Defaults to: summary, status, assignee, priority, issuetype, created, updated.
                Any other field you list (e.g. 'labels,resolution,customfield_12345')
                is added to each result; '*all' includes every non-empty field.

    Returns:
        JSON string with matching issues and their requested fields.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    max_results = min(max(1, max_results), 1000)
    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/search"

    params = {
        "jql": jql,
        "maxResults": max_results,
        "fields": fields,
    }

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            resp = await client.get(
                url,
                params=params,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    **_auth_headers(),
                },
                **_auth_kwarg(),
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    requested = [x.strip() for x in fields.split(",") if x.strip()]
    want_all = any(x.startswith("*") for x in requested)

    # Flatten the response into a concise format
    issues = []
    for item in data.get("issues", []):
        f = item.get("fields", {})
        issue = {
            "key": item.get("key"),
            "summary": f.get("summary"),
            "status": (f.get("status") or {}).get("name"),
            "assignee": (f.get("assignee") or {}).get("displayName"),
            "priority": (f.get("priority") or {}).get("name"),
            "type": (f.get("issuetype") or {}).get("name"),
            "created": f.get("created"),
            "updated": f.get("updated"),
        }
        # Pass through any other requested fields (e.g. labels, resolution,
        # customfield_12345) so the `fields` argument actually takes effect.
        extra_names = (
            [k for k, v in f.items() if v not in (None, [], "")]
            if want_all else [x for x in requested if not x.startswith("*")]
        )
        for name in extra_names:
            if name not in _STANDARD_SEARCH_FIELDS and name in f:
                issue[name] = _simplify_field(f[name])
        issues.append(issue)

    return json.dumps({
        "total": data.get("total", 0),
        "count": len(issues),
        "issues": issues,
    }, indent=2)


@mcp.tool()
async def get_issue(issue_key: str) -> str:
    """
    Get full details for a single Jira issue by key.

    Args:
        issue_key: The issue key, e.g. 'PROJ-123'

    Returns:
        JSON string with the issue's fields.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue/{issue_key}"

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            resp = await client.get(
                url,
                headers={
                    "Accept": "application/json",
                    **_auth_headers(),
                },
                **_auth_kwarg(),
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    f = data.get("fields", {})
    result = {
        "key": data.get("key"),
        "summary": f.get("summary"),
        "description": f.get("description"),
        "status": (f.get("status") or {}).get("name"),
        "assignee": (f.get("assignee") or {}).get("displayName"),
        "reporter": (f.get("reporter") or {}).get("displayName"),
        "priority": (f.get("priority") or {}).get("name"),
        "type": (f.get("issuetype") or {}).get("name"),
        "labels": f.get("labels", []),
        "created": f.get("created"),
        "updated": f.get("updated"),
        "components": [c.get("name") for c in f.get("components", [])],
        "fix_versions": [v.get("name") for v in f.get("fixVersions", [])],
    }

    return json.dumps(result, indent=2)


@mcp.tool()
async def get_comments(issue_key: str, max_results: int = 50) -> str:
    """
    Get comments on a Jira issue.

    Args:
        issue_key: The issue key, e.g. 'PROJ-123'
        max_results: Maximum number of comments to return (default 50, max 1000)

    Returns:
        JSON string with the issue's comments (author, body, timestamps).
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    max_results = min(max(1, max_results), 1000)
    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue/{issue_key}/comment"

    params = {"maxResults": max_results}

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            resp = await client.get(
                url,
                params=params,
                headers={
                    "Accept": "application/json",
                    **_auth_headers(),
                },
                **_auth_kwarg(),
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    comments = []
    for c in data.get("comments", []):
        comments.append({
            "id": c.get("id"),
            "author": (c.get("author") or {}).get("displayName"),
            "body": c.get("body"),
            "created": c.get("created"),
            "updated": c.get("updated"),
        })

    return json.dumps({
        "issue": issue_key,
        "total": data.get("total", len(comments)),
        "count": len(comments),
        "comments": comments,
    }, indent=2)


@mcp.tool()
async def add_comment(
    issue_key: str,
    body: str,
    confirm: bool = False,
    confirmation_token: str = "",
) -> str:
    """
    Add a comment to a Jira issue.

    Guarded by a hard confirmation. By default (`confirm=False`) nothing is
    posted: a preview is returned showing the issue and comment body along with
    a server-issued `confirmation_token`. To actually post, call again with the
    SAME issue_key and body, `confirm=True`, and that exact token. The token is
    a random, single-use UUID, so the preview step cannot be skipped.

    Args:
        issue_key: The issue key, e.g. 'PROJ-123'
        body: The comment text (Jira wiki markup is supported).
        confirm: Must be True to actually post. False returns a preview only.
        confirmation_token: The token from the preview. Required when confirm
                            is True; must match the submitted fields.

    Returns:
        JSON string. When confirm is False: a preview of the pending comment.
        When confirm is True: the created comment's id, author, and timestamps.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    if not body or not body.strip():
        return json.dumps({"error": "Comment body must not be empty."})

    token_payload = {"issue_key": issue_key, "body": body}

    # --- Preview / confirmation gate ---
    if not confirm:
        token = _issue_confirmation(token_payload)
        return json.dumps({
            "status": "preview",
            "message": (
                "No comment was posted. Review it below, then call add_comment "
                "again with the SAME issue_key and body, confirm=True, and the "
                "confirmation_token below to post it."
            ),
            "will_comment": {
                "issue": issue_key,
                "body": body,
            },
            "confirmation_token": token,
        }, indent=2)

    # --- Hard block: server-issued token must match the reviewed fields ---
    bad = _consume_confirmation(confirmation_token, token_payload)
    if bad is not None:
        return json.dumps(bad, indent=2)

    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue/{issue_key}/comment"

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            resp = await client.post(
                url,
                json={"body": body},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    **_auth_headers(),
                },
                **_auth_kwarg(),
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    return json.dumps({
        "issue": issue_key,
        "id": data.get("id"),
        "author": (data.get("author") or {}).get("displayName"),
        "body": data.get("body"),
        "created": data.get("created"),
        "updated": data.get("updated"),
    }, indent=2)


async def _jira_get(client: "httpx.AsyncClient", path: str, params: dict | None = None) -> httpx.Response:
    return await client.get(
        f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2{path}",
        params=params or {},
        headers={"Accept": "application/json", **_auth_headers()},
        **_auth_kwarg(),
    )


async def _fetch_create_meta(
    client: "httpx.AsyncClient", project_key: str, issue_type: str,
) -> dict:
    """
    Return {"name": <issue type name>, "fields": {field_id: meta}} for creating
    an issue_type issue in project_key, or an error dict.

    Uses the paginated createmeta endpoints (Jira 8.4+; the only ones in Jira
    9+), falling back to the legacy ?expand=projects.issuetypes.fields form
    for older servers.
    """
    pkey = quote(project_key, safe="")
    resp = await _jira_get(client, f"/issue/createmeta/{pkey}/issuetypes", {"maxResults": 200})

    if resp.status_code == 404:
        # Pre-8.4 server: legacy createmeta.
        resp = await _jira_get(client, "/issue/createmeta", {
            "projectKeys": project_key,
            "issuetypeNames": issue_type,
            "expand": "projects.issuetypes.fields",
        })
        resp.raise_for_status()
        projects = resp.json().get("projects", [])
        if not projects:
            return {
                "error": "not_found",
                "detail": (
                    f"No create metadata for project '{project_key}'. Check the key "
                    "and that you have permission to create issues in it."
                ),
            }
        issuetypes = projects[0].get("issuetypes", [])
        match = next((it for it in issuetypes
                      if it.get("name", "").lower() == issue_type.lower()), None)
        if match is None:
            return {
                "error": "issue_type_not_found",
                "detail": f"Issue type '{issue_type}' is not available in {project_key}.",
                "available_issue_types": [it.get("name") for it in issuetypes],
            }
        return {"name": match.get("name"), "fields": match.get("fields") or {}}

    resp.raise_for_status()
    body = resp.json()
    issuetypes = body.get("values") or body.get("issueTypes") or []
    match = next((it for it in issuetypes
                  if it.get("name", "").lower() == issue_type.lower()), None)
    if match is None:
        return {
            "error": "issue_type_not_found",
            "detail": f"Issue type '{issue_type}' is not available in {project_key}.",
            "available_issue_types": [it.get("name") for it in issuetypes],
        }

    fields: dict = {}
    start = 0
    while True:
        resp = await _jira_get(
            client,
            f"/issue/createmeta/{pkey}/issuetypes/{quote(str(match.get('id')), safe='')}",
            {"startAt": start, "maxResults": 100},
        )
        resp.raise_for_status()
        page = resp.json()
        values = page.get("values") or page.get("fields") or []
        for v in values:
            fid = v.get("fieldId") or v.get("key")
            if fid:
                fields[fid] = v
        start += len(values)
        if not values or page.get("isLast", True) or start >= page.get("total", start):
            break
    return {"name": match.get("name"), "fields": fields}


@mcp.tool()
async def get_create_fields(
    project_key: str,
    issue_type: str,
    required_only: bool = True,
) -> str:
    """
    Discover the fields available (and required) when creating an issue in a
    given project and issue type, via Jira's createmeta endpoint.

    Use this to find out which fields a project requires and the exact shape /
    allowed values they expect, then pass them to create_issue (named params
    where they exist, otherwise extra_fields). This is the reliable way to
    resolve "field is required" 400s, e.g. a required custom field.

    Args:
        project_key: Project key, e.g. 'INFRA'
        issue_type: Issue type name, e.g. 'Bug'
        required_only: If True (default), only return fields marked required.
                       Set False to list every settable field.

    Returns:
        JSON string listing each field's id, name, required flag, schema type,
        and (when the field is a fixed set) its allowed values with the shape
        create_issue should send.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            meta_result = await _fetch_create_meta(client, project_key, issue_type)
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    if "error" in meta_result:
        return json.dumps(meta_result)
    match = meta_result

    fields_out = []
    for field_id, meta in (match.get("fields") or {}).items():
        required = bool(meta.get("required"))
        if required_only and not required:
            continue
        schema = meta.get("schema") or {}
        entry = {
            "id": field_id,
            "name": meta.get("name"),
            "required": required,
            "type": schema.get("type"),
        }
        if schema.get("custom"):
            entry["custom_type"] = schema.get("custom")
        if "items" in schema:
            entry["items"] = schema.get("items")

        # When a field has a fixed set of options, surface a few so the caller
        # knows both valid values and the shape create_issue must send.
        allowed = meta.get("allowedValues")
        if isinstance(allowed, list) and allowed:
            sample = []
            for a in allowed[:20]:
                if isinstance(a, dict):
                    sample.append({
                        k: a[k] for k in ("id", "value", "name", "key")
                        if k in a
                    })
                else:
                    sample.append(a)
            entry["allowed_values"] = sample
            if len(allowed) > 20:
                entry["allowed_values_truncated"] = len(allowed)

        fields_out.append(entry)

    # Required fields first, then alphabetical for stable reading.
    fields_out.sort(key=lambda f: (not f["required"], f["id"]))

    return json.dumps({
        "project": project_key,
        "issue_type": match["name"],
        "required_only": required_only,
        "count": len(fields_out),
        "fields": fields_out,
    }, indent=2)


def _build_issue_payload(
    project_key: str,
    issue_type: str,
    summary: str,
    description: str,
    priority: str,
    labels: list[str] | None,
    assignee: str | None,
    parent_key: str = "",
    components: list[str] | None = None,
    extra_fields: dict | None = None,
) -> dict:
    """Assemble the Jira create-issue REST payload from the given fields."""
    fields: dict = {
        "project": {"key": project_key},
        "issuetype": {"name": issue_type},
        "summary": summary,
    }
    if description:
        fields["description"] = description
    if priority:
        fields["priority"] = {"name": priority}
    if labels:
        fields["labels"] = labels
    if assignee:
        fields["assignee"] = {"name": assignee}
    if parent_key:
        # Makes the new issue a child/sub-task of parent_key. The issue_type
        # must be one that Jira allows under that parent (e.g. 'Sub-task').
        fields["parent"] = {"key": parent_key}
    if components:
        fields["components"] = [{"name": c} for c in components]
    if extra_fields:
        # Raw passthrough for any field the named params don't cover, including
        # custom fields. Values must already be in Jira's expected shape, e.g.
        # {"customfield_12312823": {"value": "INFRA"}}. Merged last so an
        # explicit override wins if the caller really means to.
        fields.update(extra_fields)
    return {"fields": fields}


@mcp.tool()
async def create_issue(
    project_key: str,
    issue_type: str,
    summary: str,
    description: str = "",
    priority: str = "",
    labels: list[str] | None = None,
    assignee: str | None = None,
    parent_key: str = "",
    components: list[str] | None = None,
    extra_fields: dict | None = None,
    confirm: bool = False,
    confirmation_token: str = "",
) -> str:
    """
    Create a new Jira issue, optionally as a sub-task of another issue.

    This tool is guarded in two ways:

    1. Hard confirmation. By default (`confirm=False`) NO issue is created.
       Instead a preview is returned showing exactly what will be created and
       a `confirmation_token`. To actually create the issue, call again with
       the SAME fields, `confirm=True`, and that exact `confirmation_token`.
       Creation is blocked unless the token matches the token computed from the
       submitted fields, so a review step cannot be skipped or altered.

    2. Rate limit. Creation is capped at JIRA_CREATE_RATE_LIMIT issues per
       JIRA_CREATE_RATE_WINDOW seconds (defaults: 5 per 60s).

    Args:
        project_key: Project key the issue belongs to, e.g. 'MYPROJ'
        issue_type: Issue type name, e.g. 'Task', 'Bug', 'Story'. When creating
                    a sub-task, use a sub-task type (commonly 'Sub-task').
        summary: Short one-line summary / title of the issue
        description: Longer description body (optional)
        priority: Priority name, e.g. 'High' (optional)
        labels: List of labels to apply (optional)
        assignee: Username to assign the issue to (optional)
        parent_key: If set, create this issue as a child/sub-task of the given
                    parent issue, e.g. 'PROJ-123' (optional). The parent must be
                    in the same project and issue_type must be one Jira permits
                    under that parent (typically a sub-task type).
        components: List of component names to set on the issue (optional). Some
                    projects (e.g. INFRA) require at least one component.
        extra_fields: Escape hatch for any other field, including custom fields
                    a project marks required. Keys are Jira field ids, values
                    must be in Jira's expected shape. Examples:
                    {"customfield_12312823": {"value": "INFRA"}},
                    {"customfield_10001": "free text"},
                    {"versions": [{"name": "1.0"}]}. If a create still 400s with
                    a "field is required" error, add that field id here. The
                    project's createmeta lists required fields and their shapes.
        confirm: Must be True to actually create. False returns a preview only.
        confirmation_token: The token from the preview. Required when confirm
                            is True; must match the submitted fields.

    Returns:
        JSON string. When confirm is False: a preview of the pending issue.
        When confirm is True: the created issue's key and URL.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    # Basic validation up front so previews surface problems too.
    missing = [
        name for name, val in (
            ("project_key", project_key),
            ("issue_type", issue_type),
            ("summary", summary),
        ) if not (val and str(val).strip())
    ]
    if missing:
        return json.dumps({
            "error": "missing_required_fields",
            "detail": f"These fields are required: {', '.join(missing)}",
        })

    payload = _build_issue_payload(
        project_key, issue_type, summary, description, priority, labels,
        assignee, parent_key, components, extra_fields,
    )

    # --- Preview / confirmation gate ---
    if not confirm:
        token = _issue_confirmation(payload)
        return json.dumps({
            "status": "preview",
            "message": (
                "No issue was created. Review the ticket below, then call "
                "create_issue again with the SAME fields, confirm=True, and "
                "the confirmation_token below to create it."
            ),
            "will_create": {
                "project": project_key,
                "type": issue_type,
                "summary": summary,
                "description": description or None,
                "priority": priority or None,
                "labels": labels or [],
                "assignee": assignee or None,
                "parent": parent_key or None,
                "components": components or [],
                "extra_fields": extra_fields or {},
            },
            "confirmation_token": token,
            "rate_limit": (
                f"{JIRA_CREATE_RATE_LIMIT} per {JIRA_CREATE_RATE_WINDOW}s"
            ),
        }, indent=2)

    # --- Hard block: server-issued token must match the reviewed fields ---
    bad = _consume_confirmation(confirmation_token, payload)
    if bad is not None:
        return json.dumps(bad, indent=2)

    # --- Confirmed: enforce rate limit, then create ---
    limited = _rate_limit_check(
        "create_issue", JIRA_CREATE_RATE_LIMIT, JIRA_CREATE_RATE_WINDOW,
    )
    if limited is not None:
        return json.dumps(limited, indent=2)

    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue"

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            resp = await client.post(
                url,
                json=payload,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    **_auth_headers(),
                },
                **_auth_kwarg(),
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    key = data.get("key")
    return json.dumps({
        "status": "created",
        "key": key,
        "id": data.get("id"),
        "parent": parent_key or None,
        "url": f"{JIRA_BASE_URL.rstrip('/')}/browse/{key}" if key else None,
    }, indent=2)


async def _fetch_transitions(client: "httpx.AsyncClient", issue_key: str) -> list[dict]:
    """Fetch the transitions currently available on an issue (raw Jira dicts)."""
    url = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue/{issue_key}/transitions"
    resp = await client.get(
        url,
        headers={"Accept": "application/json", **_auth_headers()},
        **_auth_kwarg(),
    )
    resp.raise_for_status()
    return resp.json().get("transitions", [])


@mcp.tool()
async def list_transitions(issue_key: str) -> str:
    """
    List the workflow transitions currently available on a Jira issue.

    The result reflects what can be done to the issue from its current status
    given the caller's permissions - not every transition in the workflow. Use
    this to discover the correct `transition` name to pass to resolve_ticket.

    Args:
        issue_key: The issue key, e.g. 'PROJ-123'

    Returns:
        JSON string listing each available transition's id, name, and the
        status it would move the issue to.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            transitions = await _fetch_transitions(client, issue_key)
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    result = [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "to_status": (t.get("to") or {}).get("name"),
        }
        for t in transitions
    ]
    return json.dumps({
        "issue": issue_key,
        "count": len(result),
        "transitions": result,
    }, indent=2)


@mcp.tool()
async def resolve_ticket(
    issue_key: str,
    message: str,
    transition: str = "Done",
    confirm: bool = False,
    confirmation_token: str = "",
) -> str:
    """
    Close / resolve a Jira issue by applying a workflow transition and posting
    a closing comment.

    This tool is guarded in two ways:

    1. Hard confirmation. By default (`confirm=False`) NOTHING is changed.
       A preview is returned showing the issue, the target transition, the
       closing message, and a `confirmation_token`. To actually resolve, call
       again with the SAME issue_key, message, and transition, `confirm=True`,
       and that exact token. The transition is blocked unless the token
       matches, so the close message and target cannot be altered unreviewed.

    2. Rate limit. Resolution is capped at JIRA_RESOLVE_RATE_LIMIT tickets per
       JIRA_RESOLVE_RATE_WINDOW seconds (defaults: 5 per 60s).

    Args:
        issue_key: The issue key to resolve, e.g. 'PROJ-123'
        message: Closing comment posted with the transition.
        transition: Name of the workflow transition to apply (default 'Done').
                    Must be an available transition on the issue.
        confirm: Must be True to actually resolve. False returns a preview only.
        confirmation_token: The token from the preview. Required when confirm
                            is True; must match the submitted fields.

    Returns:
        JSON string. When confirm is False: a preview. When confirm is True:
        the result of the transition.
    """
    if not JIRA_BASE_URL:
        return json.dumps({"error": "JIRA_BASE_URL environment variable is not set."})

    missing = [
        name for name, val in (
            ("issue_key", issue_key),
            ("message", message),
            ("transition", transition),
        ) if not (val and str(val).strip())
    ]
    if missing:
        return json.dumps({
            "error": "missing_required_fields",
            "detail": f"These fields are required: {', '.join(missing)}",
        })

    # Token covers exactly what will be reviewed: which issue, which
    # transition, and the exact closing message.
    token_payload = {
        "issue_key": issue_key,
        "transition": transition,
        "message": message,
    }

    # --- Preview / confirmation gate ---
    if not confirm:
        token = _issue_confirmation(token_payload)
        return json.dumps({
            "status": "preview",
            "message": (
                "Nothing was changed. Review the closure below, then call "
                "resolve_ticket again with the SAME fields, confirm=True, and "
                "the confirmation_token below to resolve it."
            ),
            "will_resolve": {
                "issue": issue_key,
                "transition": transition,
                "close_message": message,
            },
            "confirmation_token": token,
            "rate_limit": (
                f"{JIRA_RESOLVE_RATE_LIMIT} per {JIRA_RESOLVE_RATE_WINDOW}s"
            ),
        }, indent=2)

    # --- Hard block: server-issued token must match the reviewed fields ---
    bad = _consume_confirmation(confirmation_token, token_payload)
    if bad is not None:
        return json.dumps(bad, indent=2)

    # --- Confirmed: enforce rate limit ---
    limited = _rate_limit_check(
        "resolve_ticket", JIRA_RESOLVE_RATE_LIMIT, JIRA_RESOLVE_RATE_WINDOW,
    )
    if limited is not None:
        return json.dumps(limited, indent=2)

    base = f"{JIRA_BASE_URL.rstrip('/')}/rest/api/2/issue/{issue_key}/transitions"

    try:
        async with httpx.AsyncClient(timeout=30, verify=True) as client:
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                **_auth_headers(),
            }
            # Look up available transitions to resolve the name -> id
            # (shared with the list_transitions tool).
            transitions = await _fetch_transitions(client, issue_key)

            match = next(
                (t for t in transitions
                 if t.get("name", "").lower() == transition.lower()),
                None,
            )
            if match is None:
                return json.dumps({
                    "error": "transition_not_available",
                    "detail": (
                        f"'{transition}' is not an available transition for "
                        f"{issue_key}."
                    ),
                    "available_transitions": [t.get("name") for t in transitions],
                }, indent=2)

            # Apply the transition, attaching the closing comment.
            post_resp = await client.post(
                base,
                json={
                    "transition": {"id": match.get("id")},
                    "update": {"comment": [{"add": {"body": message}}]},
                },
                headers=headers,
                **_auth_kwarg(),
            )
            post_resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        return json.dumps({
            "error": f"Jira returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    except httpx.RequestError as e:
        return json.dumps({"error": f"Request failed: {str(e)}"})

    return json.dumps({
        "status": "resolved",
        "issue": issue_key,
        "transition": match.get("name"),
        "to_status": (match.get("to") or {}).get("name"),
        "close_message": message,
        "url": f"{JIRA_BASE_URL.rstrip('/')}/browse/{issue_key}",
    }, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
