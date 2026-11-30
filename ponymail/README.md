# Ponymail MCP Server

Read-only MCP server for [Apache Ponymail Foal](https://github.com/apache/incubator-ponymail-foal) mailing list archives.

## Setup

```bash
cd ponymail
uv sync
```

## Configuration

Set the following environment variable:

| Variable | Required | Description |
|---|---|---|
| `PONYMAIL_BASE_URL` | Yes | Base URL of your Ponymail instance, e.g. `https://lists.apache.org` |

## Tools

| Tool | Description |
|---|---|
| `search_emails` | Search emails in a mailing list with optional full-text, month or date-range, sender, subject, and body filters (newest first) |
| `get_email` | Retrieve full email content (subject, body, message-id, in-reply-to, permalinks, attachments list) by ID |
| `get_list_stats` | Get email/participant/thread counts and top participants for a list |
| `list_threads` | List email threads grouped by conversation (with total email count per thread) |

With no `month` or date range, Ponymail only covers roughly the last 30 days.

## Register with Claude Desktop / Claude Code

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`) and
Claude Code (`claude mcp add-json`, or `.mcp.json` in a project) take the same block:

```json
{
  "mcpServers": {
    "ponymail": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "--directory",
        "/absolute/path/to/MCPs/ponymail",
        "run",
        "python",
        "server.py"
      ],
      "env": {
        "PONYMAIL_BASE_URL": "https://lists.apache.org"
      }
    }
  }
}
```

- Use the **absolute** path to `uv` (`which uv`); Claude Desktop does not inherit your shell `PATH`.
- `--directory` makes uv use this folder's `pyproject.toml`, `uv.lock` and `.python-version`
  no matter which directory the client launches from.

See the [top-level README](../README.md) for the full multi-server setup.

## Example usage

- Search for emails about a bug fix on a dev list: `search_emails(list_name="dev", domain="httpd.apache.org", query="fix segfault")`
- Get stats for a list this month: `get_list_stats(list_name="users", domain="httpd.apache.org")`
- Read a specific email: `get_email(email_id="<message-id>")`
