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
Apache Ponymail MCP Server
Read-only access to a Ponymail Foal mailing list archive.
"""

import json
import logging
import os
from datetime import date, datetime, timezone

import httpx
from mcp.server.mcpserver import MCPServer

PONYMAIL_BASE_URL = os.environ.get("PONYMAIL_BASE_URL", "").rstrip("/")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ponymail-mcp")

mcp = MCPServer("ponymail-server")


def _base() -> str:
    if not PONYMAIL_BASE_URL:
        raise ValueError("PONYMAIL_BASE_URL environment variable is not set")
    return PONYMAIL_BASE_URL


async def _get(path: str, params: dict | None = None) -> dict | list:
    url = f"{_base()}{path}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={k: v for k, v in (params or {}).items() if v is not None})
        resp.raise_for_status()
        return resp.json()


def _err(e: Exception) -> str:
    if isinstance(e, ValueError):
        return json.dumps({"error": str(e)})
    if isinstance(e, httpx.HTTPStatusError):
        return json.dumps({
            "error": f"Ponymail returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    return json.dumps({"error": str(e)})


def _epoch_to_iso(epoch) -> str | None:
    """Convert a Ponymail epoch (int or numeric string) to ISO-8601 UTC."""
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _date_param(month: str, date_from: str, date_to: str) -> str | None:
    """
    Build Ponymail Foal's `d` parameter. Foal does not accept separate
    dfrom/dto query params; ranges are encoded as d=dfr=YYYY-MM-DD|dto=YYYY-MM-DD
    and both ends are required (a one-sided range is silently ignored).
    """
    if date_from or date_to:
        dfr = date_from or "1990-01-01"
        dto = date_to or date.today().isoformat()
        return f"dfr={dfr}|dto={dto}"
    return month or None


def _count_thread(node: dict) -> int:
    """Count a thread node and all nested replies."""
    return 1 + sum(_count_thread(c) for c in node.get("children", []))


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def search_emails(
    list_name: str,
    domain: str,
    query: str = "",
    month: str = "",
    date_from: str = "",
    date_to: str = "",
    from_filter: str = "",
    subject_filter: str = "",
    body_filter: str = "",
    max_results: int = 50,
) -> str:
    """
    Search for emails in a Ponymail mailing list archive.

    Args:
        list_name: Mailing list name or prefix, e.g. 'dev' or '*' for all lists on the domain
        domain: Domain for the mailing list, e.g. 'httpd.apache.org'
        query: Full-text search query; supports wildcards and negation, e.g. 'fix bug -spam'
        month: Restrict to a specific month in yyyy-mm format, e.g. '2024-03'
        date_from: Start date in yyyy-mm-dd format, e.g. '2024-01-01'
        date_to: End date in yyyy-mm-dd format, e.g. '2024-03-31'
                 (date_from/date_to take precedence over month; if only one
                 end is given the other defaults to 1990-01-01 / today)
        from_filter: Filter by sender email address
        subject_filter: Filter by words in the subject line
        body_filter: Filter by words in the email body
        max_results: Maximum number of emails to return (default 50, max 500)

    Note: with no month or date range, Ponymail searches only the last ~30 days.

    Returns:
        JSON with matching emails (newest first) and basic statistics.
    """
    max_results = min(max(1, max_results), 500)
    params: dict = {
        "list": list_name,
        "domain": domain,
        "q": query or None,
        "d": _date_param(month, date_from, date_to),
        "header_from": from_filter or None,
        "header_subject": subject_filter or None,
        "header_body": body_filter or None,
    }
    try:
        data = await _get("/api/stats.lua", params)
    except Exception as e:
        return _err(e)

    emails_raw = sorted(data.get("emails", []), key=lambda e: e.get("epoch") or 0, reverse=True)
    emails = [
        {
            "id": e.get("id") or e.get("mid"),
            "subject": e.get("subject"),
            "from": e.get("from"),
            "date": _epoch_to_iso(e.get("epoch")),
            "list": e.get("list_raw") or e.get("list"),
            "snippet": e.get("body"),
        }
        for e in emails_raw[:max_results]
    ]
    return json.dumps({
        "hits": data.get("hits", len(emails)),
        "count": len(emails),
        "emails": emails,
    }, indent=2)


@mcp.tool()
async def get_email(email_id: str) -> str:
    """
    Retrieve the full content of a single email by its Ponymail ID.

    Args:
        email_id: The Ponymail email ID (from search results), e.g. 'abc123@domain'

    Returns:
        JSON with full email content including subject, sender, body, and headers.
    """
    try:
        data = await _get("/api/email.lua", {"id": email_id})
    except Exception as e:
        return _err(e)

    email = data.get("email", data)
    return json.dumps({
        "id": email.get("id") or email.get("mid"),
        "message_id": email.get("message-id"),
        "in_reply_to": email.get("in-reply-to"),
        "subject": email.get("subject"),
        "from": email.get("from"),
        "to": email.get("to"),
        "cc": email.get("cc") or None,
        "date": _epoch_to_iso(email.get("epoch")) or email.get("date"),
        "list": email.get("list_raw") or email.get("list"),
        "permalinks": email.get("permalinks"),
        "body": email.get("body"),
        "attachments": [
            {"name": a.get("name"), "content_type": a.get("content-type"), "hash": a.get("hash")}
            for a in email.get("attachments", [])
        ],
    }, indent=2)


@mcp.tool()
async def get_list_stats(
    list_name: str,
    domain: str,
    month: str = "",
) -> str:
    """
    Get statistics for a mailing list, including participant counts and top senders.

    Args:
        list_name: Mailing list name or prefix, e.g. 'dev'
        domain: Domain for the mailing list, e.g. 'httpd.apache.org'
        month: Restrict to a specific month in yyyy-mm format; defaults to the last ~30 days

    Returns:
        JSON with email/participant/thread counts, top participants, and the
        list's archive span (first/last month).
    """
    params: dict = {
        "list": list_name,
        "domain": domain,
        "d": month or None,
    }
    try:
        data = await _get("/api/stats.lua", params)
    except Exception as e:
        return _err(e)

    return json.dumps({
        "hits": data.get("hits", 0),
        "num_participants": data.get("numparts"),
        "num_threads": data.get("no_threads"),
        "top_participants": data.get("participants", []),
        "first_month": f"{data.get('firstYear')}-{data.get('firstMonth'):02d}" if data.get("firstYear") and data.get("firstMonth") else None,
        "last_month": f"{data.get('lastYear')}-{data.get('lastMonth'):02d}" if data.get("lastYear") and data.get("lastMonth") else None,
    }, indent=2)


@mcp.tool()
async def list_threads(
    list_name: str,
    domain: str,
    month: str = "",
    query: str = "",
    max_results: int = 30,
) -> str:
    """
    List email threads in a mailing list, grouped by conversation.

    Args:
        list_name: Mailing list name or prefix, e.g. 'dev'
        domain: Domain for the mailing list, e.g. 'httpd.apache.org'
        month: Restrict to a specific month in yyyy-mm format
        query: Optional full-text search query to filter threads
        max_results: Maximum number of threads to return (default 30, max 500)

    Note: with no month, Ponymail covers only the last ~30 days.

    Returns:
        JSON with thread summaries: subject, root email id, total email count, sender, date.
    """
    max_results = min(max(1, max_results), 500)
    params: dict = {
        "list": list_name,
        "domain": domain,
        "d": month or None,
        "q": query or None,
    }
    try:
        data = await _get("/api/stats.lua", params)
    except Exception as e:
        return _err(e)

    thread_struct = data.get("thread_struct", [])
    emails_by_id = {e.get("id"): e for e in data.get("emails", [])}

    threads = []
    for thread in thread_struct[:max_results]:
        root_id = thread.get("tid")
        root_email = emails_by_id.get(root_id, {})
        threads.append({
            "subject": root_email.get("subject") or thread.get("subject"),
            "root_id": root_id,
            "emails": _count_thread(thread),
            "from": root_email.get("from"),
            "date": _epoch_to_iso(root_email.get("epoch") or thread.get("epoch")),
        })

    return json.dumps({
        "count": len(threads),
        "threads": threads,
    }, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
