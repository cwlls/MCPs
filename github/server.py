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
GitHub MCP Server
Read-only access to GitHub via a Personal Access Token (PAT).
"""

import base64
import json
import logging
import os
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer

GITHUB_PAT = os.environ.get("GITHUB_PAT", "")
GITHUB_API = "https://api.github.com"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("github-mcp")

mcp = MCPServer("github-server")


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if GITHUB_PAT:
        headers["Authorization"] = f"Bearer {GITHUB_PAT}"
    return headers


async def _get(path: str, params: dict | None = None) -> dict | list:
    url = f"{GITHUB_API}{path}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, headers=_headers(), params=params or {})
        resp.raise_for_status()
        return resp.json()


async def _get_raw(path: str, params: dict | None = None) -> bytes:
    url = f"{GITHUB_API}{path}"
    headers = {**_headers(), "Accept": "application/vnd.github.raw+json"}
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        resp = await client.get(url, headers=headers, params=params or {})
        resp.raise_for_status()
        return resp.content


def _err(e: Exception) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        return json.dumps({
            "error": f"GitHub returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    return json.dumps({"error": str(e)})


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def search_repos(query: str, max_results: int = 30) -> str:
    """
    Search GitHub repositories.

    Args:
        query: GitHub search query, e.g. 'language:python stars:>1000'
        max_results: Maximum number of results to return (default 30, max 100)

    Returns:
        JSON with matching repositories including name, description, stars, and URL.
    """
    max_results = min(max(1, max_results), 100)
    try:
        data = await _get("/search/repositories", {"q": query, "per_page": max_results})
    except Exception as e:
        return _err(e)

    items = [
        {
            "full_name": r["full_name"],
            "description": r.get("description"),
            "stars": r["stargazers_count"],
            "language": r.get("language"),
            "url": r["html_url"],
            "updated_at": r.get("updated_at"),
        }
        for r in data.get("items", [])
    ]
    return json.dumps({"total": data.get("total_count", 0), "count": len(items), "repos": items}, indent=2)


@mcp.tool()
async def get_repo(owner: str, repo: str) -> str:
    """
    Get details for a single GitHub repository.

    Args:
        owner: Repository owner (user or org), e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'

    Returns:
        JSON with repository metadata.
    """
    try:
        r = await _get(f"/repos/{owner}/{repo}")
    except Exception as e:
        return _err(e)

    return json.dumps({
        "full_name": r["full_name"],
        "description": r.get("description"),
        "stars": r["stargazers_count"],
        "forks": r["forks_count"],
        "open_issues": r["open_issues_count"],
        "language": r.get("language"),
        "default_branch": r["default_branch"],
        "url": r["html_url"],
        "created_at": r.get("created_at"),
        "updated_at": r.get("updated_at"),
        "topics": r.get("topics", []),
        "license": (r.get("license") or {}).get("spdx_id"),
    }, indent=2)

@mcp.tool()
async def list_branches(owner: str, repo: str, max_results: int = 100) -> str:
    """
    List branches for a GitHub repository.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        max_results: Maximum number of branches to return (default 100, max 100)

    Returns:
        JSON with branch names and head commit SHAs.
    """
    max_results = min(max(1, max_results), 100)
    try:
        data = await _get(f"/repos/{owner}/{repo}/branches", {"per_page": max_results})
    except Exception as e:
        return _err(e)
    branches = [{"name": b["name"], "sha": b["commit"]["sha"]} for b in data]
    return json.dumps({"count": len(branches), "branches": branches}, indent=2)

@mcp.tool()
async def get_file(
    owner: str, repo: str, path: str, ref: str = "", max_bytes: int = 200_000,
) -> str:
    """
    Get the contents of a file from a GitHub repository, or list a directory.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        path: Path to the file within the repo, e.g. 'src/main.py'.
              A directory path (or '' for the repo root) returns its entries.
        ref: Branch, tag, or commit SHA (defaults to the repo's default branch)
        max_bytes: Truncate file content beyond this many bytes (default 200000)

    Returns:
        The decoded file contents as a string plus metadata, or a directory listing.
    """
    params = {"ref": ref} if ref else {}
    api_path = f"/repos/{owner}/{repo}/contents/{quote(path.strip('/'))}"
    try:
        data = await _get(api_path, params)
    except Exception as e:
        return _err(e)

    # A directory path returns a list of entries rather than a file object.
    if isinstance(data, list):
        return json.dumps({
            "path": path,
            "type": "dir",
            "entries": [
                {"name": d.get("name"), "path": d.get("path"), "type": d.get("type"), "size": d.get("size")}
                for d in data
            ],
        }, indent=2)

    if data.get("type") != "file":
        return json.dumps({"error": f"Path is not a file (type={data.get('type')})"})

    if data.get("content") or data.get("size", 0) == 0:
        raw = base64.b64decode(data.get("content", ""))
    else:
        # Files over 1 MB come back with empty content; fetch the raw bytes instead.
        try:
            raw = await _get_raw(api_path, params)
        except Exception as e:
            return _err(e)

    truncated = len(raw) > max_bytes
    content = raw[:max_bytes].decode("utf-8", errors="replace")
    return json.dumps({
        "path": data["path"],
        "sha": data["sha"],
        "size": data["size"],
        "truncated": truncated,
        "content": content,
    }, indent=2)


@mcp.tool()
async def list_issues(
    owner: str,
    repo: str,
    state: str = "open",
    labels: str = "",
    max_results: int = 30,
) -> str:
    """
    List issues for a GitHub repository.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        state: Issue state — 'open', 'closed', or 'all' (default 'open')
        labels: Comma-separated label names to filter by, e.g. 'bug,help wanted'
        max_results: Maximum number of results to return (default 30, max 100)

    Returns:
        JSON with a list of issues.
    """
    max_results = min(max(1, max_results), 100)
    params: dict = {"state": state, "per_page": max_results}
    if labels:
        params["labels"] = labels
    try:
        data = await _get(f"/repos/{owner}/{repo}/issues", params)
    except Exception as e:
        return _err(e)

    # /issues returns both issues and PRs; filter to issues only
    issues = [
        {
            "number": i["number"],
            "title": i["title"],
            "state": i["state"],
            "author": (i.get("user") or {}).get("login"),
            "labels": [lb["name"] for lb in i.get("labels", [])],
            "created_at": i.get("created_at"),
            "updated_at": i.get("updated_at"),
            "url": i["html_url"],
        }
        for i in data
        if "pull_request" not in i
    ]
    return json.dumps({"count": len(issues), "issues": issues}, indent=2)


@mcp.tool()
async def get_issue(owner: str, repo: str, number: int) -> str:
    """
    Get full details for a single GitHub issue.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        number: Issue number, e.g. 42

    Returns:
        JSON with issue details including body and comments count.
    """
    try:
        i = await _get(f"/repos/{owner}/{repo}/issues/{number}")
    except Exception as e:
        return _err(e)

    return json.dumps({
        "number": i["number"],
        "title": i["title"],
        "state": i["state"],
        "author": (i.get("user") or {}).get("login"),
        "body": i.get("body"),
        "labels": [lb["name"] for lb in i.get("labels", [])],
        "assignees": [a["login"] for a in i.get("assignees", [])],
        "comments": i.get("comments", 0),
        "created_at": i.get("created_at"),
        "updated_at": i.get("updated_at"),
        "url": i["html_url"],
    }, indent=2)


@mcp.tool()
async def list_pull_requests(
    owner: str,
    repo: str,
    state: str = "open",
    max_results: int = 30,
) -> str:
    """
    List pull requests for a GitHub repository.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        state: PR state — 'open', 'closed', or 'all' (default 'open')
        max_results: Maximum number of results to return (default 30, max 100)

    Returns:
        JSON with a list of pull requests.
    """
    max_results = min(max(1, max_results), 100)
    try:
        data = await _get(f"/repos/{owner}/{repo}/pulls", {"state": state, "per_page": max_results})
    except Exception as e:
        return _err(e)

    prs = [
        {
            "number": pr["number"],
            "title": pr["title"],
            "state": pr["state"],
            "author": (pr.get("user") or {}).get("login"),
            "head": pr["head"]["label"],
            "base": pr["base"]["label"],
            "draft": pr.get("draft", False),
            "created_at": pr.get("created_at"),
            "updated_at": pr.get("updated_at"),
            "url": pr["html_url"],
        }
        for pr in data
    ]
    return json.dumps({"count": len(prs), "pull_requests": prs}, indent=2)


@mcp.tool()
async def get_pull_request(owner: str, repo: str, number: int) -> str:
    """
    Get full details for a single GitHub pull request.

    Args:
        owner: Repository owner, e.g. 'octocat'
        repo: Repository name, e.g. 'Hello-World'
        number: Pull request number, e.g. 7

    Returns:
        JSON with PR details including body, changed files count, and review status.
    """
    try:
        pr = await _get(f"/repos/{owner}/{repo}/pulls/{number}")
    except Exception as e:
        return _err(e)

    return json.dumps({
        "number": pr["number"],
        "title": pr["title"],
        "state": pr["state"],
        "author": (pr.get("user") or {}).get("login"),
        "body": pr.get("body"),
        "head": pr["head"]["label"],
        "base": pr["base"]["label"],
        "draft": pr.get("draft", False),
        "mergeable": pr.get("mergeable"),
        "changed_files": pr.get("changed_files"),
        "additions": pr.get("additions"),
        "deletions": pr.get("deletions"),
        "commits": pr.get("commits"),
        "created_at": pr.get("created_at"),
        "updated_at": pr.get("updated_at"),
        "url": pr["html_url"],
    }, indent=2)


@mcp.tool()
async def search_code(query: str, max_results: int = 30) -> str:
    """
    Search code across GitHub repositories.

    Args:
        query: GitHub code search query, e.g. 'addClass repo:jquery/jquery'
        max_results: Maximum number of results to return (default 30, max 100)

    Returns:
        JSON with matching code snippets and file locations.
    """
    max_results = min(max(1, max_results), 100)
    try:
        data = await _get("/search/code", {"q": query, "per_page": max_results})
    except Exception as e:
        return _err(e)

    items = [
        {
            "repo": item["repository"]["full_name"],
            "path": item["path"],
            "url": item["html_url"],
        }
        for item in data.get("items", [])
    ]
    return json.dumps({"total": data.get("total_count", 0), "count": len(items), "results": items}, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
