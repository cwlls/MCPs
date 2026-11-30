# Slack MCP Server

Read-only MCP server for Slack, authenticated via a User OAuth Token or Bot Token.

> **Note:** `search_messages` requires a **User Token** (`xoxp-`) with the `search:read` scope. The other tools work with either a User Token or a Bot Token (`xoxb-`).

## Tools

| Tool | Description |
|------|-------------|
| `search_messages` | Full-text search across all accessible channels and DMs |
| `list_channels` | List channels the token has access to |
| `get_channel_history` | Retrieve recent messages from a channel |
| `get_thread` | Retrieve all replies in a message thread |
| `get_user` | Look up a user's profile by ID |

## Setup

### 1. Create a Slack app and generate a token

#### For `search_messages` (User Token)

1. Go to [api.slack.com/apps](https://api.slack.com/apps) and create a new app (from scratch).
2. Under **OAuth & Permissions → User Token Scopes**, add:
   - `search:read` — required for `search_messages`
   - `channels:read` — for `list_channels`
   - `channels:history` — for `get_channel_history` and `get_thread`
   - `groups:read` / `groups:history` — for private channels
   - `im:read` / `im:history` — for DMs
   - `users:read` — for `get_user`
3. Install the app to your workspace.
4. Copy the **User OAuth Token** (starts with `xoxp-`).

#### For bot-only use (no message search)

Add the same scopes under **Bot Token Scopes** instead and copy the **Bot User OAuth Token** (`xoxb-`).

### 2. Install dependencies

```bash
cd slack
uv sync
```

### 3. Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `SLACK_TOKEN` | Yes | User OAuth Token (`xoxp-`) or Bot Token (`xoxb-`) |

### 4. Register with Claude Desktop / Claude Code

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`) and
Claude Code (`claude mcp add-json`, or `.mcp.json` in a project) take the same block:

```json
{
  "mcpServers": {
    "slack": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "--directory",
        "/absolute/path/to/MCPs/slack",
        "run",
        "python",
        "server.py"
      ],
      "env": {
        "SLACK_TOKEN": "xoxp-your-token"
      }
    }
  }
}
```

- Use the **absolute** path to `uv` (`which uv`); Claude Desktop does not inherit your shell `PATH`.
- `--directory` makes uv use this folder's `pyproject.toml`, `uv.lock` and `.python-version`
  no matter which directory the client launches from.

See the [top-level README](../README.md) for the full multi-server setup.

### 5. Run manually (for testing)

```bash
SLACK_TOKEN=xoxp-your-token uv run python server.py
```

## Search query syntax

`search_messages` supports Slack's full search modifier syntax:

| Modifier | Example | Description |
|----------|---------|-------------|
| `in:` | `in:#ops-alerts` | Limit to a channel |
| `from:` | `from:@alice` | Messages from a specific user |
| `before:` | `before:2024-01-01` | Messages before a date |
| `after:` | `after:2024-01-01` | Messages after a date |
| `during:` | `during:january` | Messages during a month |
| `has:reaction` | `has::thumbsup:` | Messages with a specific reaction |
| `is:starred` | `is:starred` | Starred messages only |
