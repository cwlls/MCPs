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
Slack MCP Server
Read-only access to Slack via a User OAuth Token (xoxp-) or Bot Token (xoxb-).
Note: search_messages requires a User Token with the search:read scope.
"""

import json
import logging
import os
from datetime import datetime, timezone

import httpx
from mcp.server.mcpserver import MCPServer

SLACK_TOKEN = os.environ.get("SLACK_TOKEN", "")
SLACK_API = "https://slack.com/api"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("slack-mcp")

mcp = MCPServer("slack-server")


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {SLACK_TOKEN}",
        "Content-Type": "application/json",
    }


async def _get(method: str, params: dict | None = None) -> dict:
    url = f"{SLACK_API}/{method}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, headers=_headers(), params=params or {})
        resp.raise_for_status()
        data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("error", "unknown Slack API error"))
    return data


def _err(e: Exception) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        return json.dumps({
            "error": f"Slack returned HTTP {e.response.status_code}",
            "detail": e.response.text[:500],
        })
    return json.dumps({"error": str(e)})


def _ts_to_iso(ts: str | None) -> str | None:
    """Convert a Slack timestamp (e.g. '1609459200.000100') to an ISO-8601 string."""
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OSError, OverflowError):
        return ts


async def _resolve_channel(channel: str) -> str:
    """
    Accept a channel ID or a name ('#general' / 'general') and return the ID.
    Slack's conversations.* methods only take IDs, so names are looked up via
    conversations.list (paged).
    """
    name = channel.lstrip("#")
    if not channel.startswith("#") and name[:1] in ("C", "G", "D") and name.isupper():
        return name  # already looks like an ID
    cursor = ""
    while True:
        params = {"types": "public_channel,private_channel", "limit": 1000, "exclude_archived": "true"}
        if cursor:
            params["cursor"] = cursor
        data = await _get("conversations.list", params)
        for c in data.get("channels", []):
            if c.get("name") == name:
                return c["id"]
        cursor = (data.get("response_metadata") or {}).get("next_cursor", "")
        if not cursor:
            raise RuntimeError(f"channel_not_found: no channel named '{name}' visible to this token")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def search_messages(
    query: str,
    max_results: int = 20,
    sort: str = "timestamp",
    sort_dir: str = "desc",
) -> str:
    """
    Search messages across all accessible Slack channels and DMs.

    Requires a User Token (xoxp-) with the search:read scope.

    Args:
        query: Slack search query, e.g. 'deployment failed in:#ops-alerts'
               Supports modifiers: in:<channel>, from:<user>, before:<date>,
               after:<date>, during:<month>, has:reaction, is:starred
        max_results: Maximum number of messages to return (default 20, max 100)
        sort: Sort order — 'timestamp' (default) or 'score'
        sort_dir: Direction — 'desc' (default, newest/most-relevant first) or 'asc'

    Returns:
        JSON list of matching messages with channel, author, timestamp, text, and permalink.
    """
    max_results = min(max(1, max_results), 100)
    try:
        data = await _get("search.messages", {
            "query": query,
            "count": max_results,
            "sort": sort,
            "sort_dir": sort_dir,
        })
    except Exception as e:
        return _err(e)

    messages = data.get("messages", {})
    matches = messages.get("matches", [])
    results = [
        {
            "channel": (m.get("channel") or {}).get("name"),
            "channel_id": (m.get("channel") or {}).get("id"),
            "user": m.get("username") or (m.get("user")),
            "text": m.get("text"),
            "ts": m.get("ts"),
            "timestamp": _ts_to_iso(m.get("ts")),
            "permalink": m.get("permalink"),
            "thread_ts": m.get("thread_ts"),
        }
        for m in matches
    ]
    return json.dumps({
        "total": messages.get("pagination", {}).get("total_count", len(matches)),
        "count": len(results),
        "messages": results,
    }, indent=2)


@mcp.tool()
async def list_channels(
    types: str = "public_channel,private_channel",
    max_results: int = 200,
) -> str:
    """
    List Slack channels accessible to the token.

    Args:
        types: Comma-separated channel types to include. Options: public_channel,
               private_channel, mpim, im (default: public_channel,private_channel)
        max_results: Maximum number of channels to return (default 200, max 1000)

    Returns:
        JSON list of channels with id, name, topic, purpose, and member count.
    """
    max_results = min(max(1, max_results), 1000)
    raw: list[dict] = []
    cursor = ""
    try:
        while len(raw) < max_results:
            params = {"types": types, "limit": 200, "exclude_archived": "true"}
            if cursor:
                params["cursor"] = cursor
            data = await _get("conversations.list", params)
            raw.extend(data.get("channels", []))
            cursor = (data.get("response_metadata") or {}).get("next_cursor", "")
            if not cursor:
                break
    except Exception as e:
        return _err(e)

    channels = [
        {
            "id": c["id"],
            "name": c.get("name") or c.get("id"),
            "is_private": c.get("is_private", False),
            "is_im": c.get("is_im", False),
            "is_mpim": c.get("is_mpim", False),
            "num_members": c.get("num_members"),
            "topic": (c.get("topic") or {}).get("value") or None,
            "purpose": (c.get("purpose") or {}).get("value") or None,
        }
        for c in raw[:max_results]
    ]
    return json.dumps({"count": len(channels), "channels": channels}, indent=2)


@mcp.tool()
async def get_channel_history(
    channel: str,
    max_results: int = 50,
    oldest: str = "",
    latest: str = "",
) -> str:
    """
    Retrieve recent messages from a Slack channel.

    Args:
        channel: Channel ID (e.g. 'C012AB3CD') or name with # prefix (e.g. '#general').
                 Use list_channels to find channel IDs.
        max_results: Maximum number of messages to return (default 50, max 200)
        oldest: Only return messages after this Unix timestamp, e.g. '1609459200'
        latest: Only return messages before this Unix timestamp, e.g. '1640995200'

    Returns:
        JSON list of messages with author, text, timestamp, and thread info.
    """
    max_results = min(max(1, max_results), 200)
    try:
        params: dict = {"channel": await _resolve_channel(channel), "limit": max_results}
        if oldest:
            params["oldest"] = oldest
        if latest:
            params["latest"] = latest
        data = await _get("conversations.history", params)
    except Exception as e:
        return _err(e)

    messages = [
        {
            "user": m.get("user") or m.get("bot_id"),
            "username": m.get("username"),
            "text": m.get("text"),
            "ts": m.get("ts"),
            "timestamp": _ts_to_iso(m.get("ts")),
            "reply_count": m.get("reply_count", 0),
            "thread_ts": m.get("thread_ts"),
            "reactions": [
                {"name": r["name"], "count": r["count"]}
                for r in m.get("reactions", [])
            ],
        }
        for m in data.get("messages", [])
        if m.get("type") == "message"
    ]
    return json.dumps({"count": len(messages), "messages": messages}, indent=2)


@mcp.tool()
async def get_thread(channel: str, thread_ts: str, max_results: int = 100) -> str:
    """
    Retrieve all replies in a Slack message thread.

    Args:
        channel: Channel ID (e.g. 'C012AB3CD') or name (e.g. '#general') containing the thread
        thread_ts: Timestamp of the parent message (e.g. '1609459200.000100').
                   This is the thread_ts value returned by other tools.
        max_results: Maximum number of replies to return (default 100, max 200)

    Returns:
        JSON with the parent message and all threaded replies.
    """
    max_results = min(max(1, max_results), 200)
    try:
        data = await _get("conversations.replies", {
            "channel": await _resolve_channel(channel),
            "ts": thread_ts,
            "limit": max_results,
        })
    except Exception as e:
        return _err(e)

    messages = [
        {
            "user": m.get("user") or m.get("bot_id"),
            "username": m.get("username"),
            "text": m.get("text"),
            "ts": m.get("ts"),
            "timestamp": _ts_to_iso(m.get("ts")),
            "is_parent": m.get("ts") == thread_ts,
            "reactions": [
                {"name": r["name"], "count": r["count"]}
                for r in m.get("reactions", [])
            ],
        }
        for m in data.get("messages", [])
        if m.get("type") == "message"
    ]
    return json.dumps({"count": len(messages), "thread": messages}, indent=2)


@mcp.tool()
async def get_user(user_id: str) -> str:
    """
    Look up a Slack user's profile by their user ID.

    Args:
        user_id: Slack user ID, e.g. 'U012AB3CD'

    Returns:
        JSON with the user's display name, real name, email, title, and timezone.
    """
    try:
        data = await _get("users.info", {"user": user_id})
    except Exception as e:
        return _err(e)

    u = data.get("user", {})
    profile = u.get("profile", {})
    return json.dumps({
        "id": u.get("id"),
        "name": u.get("name"),
        "real_name": u.get("real_name"),
        "display_name": profile.get("display_name"),
        "email": profile.get("email"),
        "title": profile.get("title"),
        "tz": u.get("tz"),
        "is_bot": u.get("is_bot", False),
        "deleted": u.get("deleted", False),
    }, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
