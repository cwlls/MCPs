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
#   "mcp[cli]>=1.2.0",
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

import httpx
from mcp.server.fastmcp import FastMCP

PONYMAIL_BASE_URL = os.environ.get("PONYMAIL_BASE_URL", "").rstrip("/")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ponymail-mcp")

mcp = FastMCP("ponymail-server")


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
        from_filter: Filter by sender email address
        subject_filter: Filter by words in the subject line
        body_filter: Filter by words in the email body
        max_results: Maximum number of emails to return (default 50)

    Returns:
        JSON with matching emails and basic statistics.
    """
    params: dict = {
        "list": list_name,
        "domain": domain,
        "q": query or None,
        "d": month or None,
        "dfrom": date_from or None,
        "dto": date_to or None,
        "header_from": from_filter or None,
        "header_subject": subject_filter or None,
        "header_body": body_filter or None,
    }
    try:
        data = await _get("/api/stats.lua", params)
    except Exception as e:
        return _err(e)

    emails_raw = data.get("emails", [])[:max_results]
    emails = [
        {
            "id": e.get("id"),
            "subject": e.get("subject"),
            "from": e.get("from"),
            "date": e.get("date"),
            "list": e.get("list"),
            "list_raw": e.get("list_raw"),
        }
        for e in emails_raw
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
        "subject": email.get("subject"),
        "from": email.get("from"),
        "to": email.get("to"),
        "date": email.get("date"),
        "list": email.get("list"),
        "body": email.get("body"),
        "headers": email.get("headers"),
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
        month: Restrict to a specific month in yyyy-mm format; defaults to the current month

    Returns:
        JSON with email count, top participants, and word cloud data.
    """
    params: dict = {
        "list": list_name,
        "domain": domain,
        "quick": "true",
        "d": month or None,
    }
    try:
        data = await _get("/api/stats.lua", params)
    except Exception as e:
        return _err(e)

    return json.dumps({
        "hits": data.get("hits", 0),
        "participants": data.get("participants", []),
        "wordcloud": data.get("cloud", {}),
        "lists": data.get("lists", {}),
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
        max_results: Maximum number of threads to return (default 30)

    Returns:
        JSON with thread summaries including subject, participant count, and reply count.
    """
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
        root_id = thread.get("tid") or (thread.get("emails", [{}])[0].get("id") if thread.get("emails") else None)
        root_email = emails_by_id.get(root_id, {})
        threads.append({
            "subject": root_email.get("subject") or thread.get("subject"),
            "root_id": root_id,
            "emails": len(thread.get("children", [])) + 1,
            "from": root_email.get("from"),
            "date": root_email.get("date"),
        })

    return json.dumps({
        "count": len(threads),
        "threads": threads,
    }, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
