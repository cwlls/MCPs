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
| `search_emails` | Search emails in a mailing list with optional full-text, date, sender, and subject filters |
| `get_email` | Retrieve full email content (subject, body, headers, attachments list) by ID |
| `get_list_stats` | Get participation statistics and word cloud for a mailing list |
| `list_threads` | List email threads grouped by conversation |

## Claude Desktop / Claude Code

Add to your MCP config:

```json
{
  "mcpServers": {
    "ponymail": {
      "command": "uv",
      "args": ["--directory", "/path/to/MCPs/ponymail", "run", "python", "server.py"],
      "env": {
        "PONYMAIL_BASE_URL": "https://lists.example.org"
      }
    }
  }
}
```

## Example usage

- Search for emails about a bug fix on a dev list: `search_emails(list_name="dev", domain="httpd.apache.org", query="fix segfault")`
- Get stats for a list this month: `get_list_stats(list_name="users", domain="httpd.apache.org")`
- Read a specific email: `get_email(email_id="<message-id>")`
