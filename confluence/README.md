# Confluence MCP Server

Read-only MCP server for Confluence (Data Center or Cloud). Exposes three tools:

| Tool | Description |
|------|-------------|
| `search_pages` | CQL search across all content |
| `get_page` | Fetch full page content by ID |
| `list_spaces` | List available spaces |

## Setup

```bash
cd confluence
uv sync
```

## Configuration

All config is via environment variables:

| Variable | Required | Description |
|----------|----------|-------------|
| `CONFLUENCE_BASE_URL` | Yes | Base URL, e.g. `https://confluence.yourcompany.com` (Data Center) or `https://yourcompany.atlassian.net/wiki` (Cloud) |
| `CONFLUENCE_PAT` | One of these | Personal Access Token (Data Center) — uses Bearer auth |
| `CONFLUENCE_USERNAME` + `CONFLUENCE_PASSWORD` | One of these | Basic auth credentials (Cloud: use API token as password) |

## Running

```bash
CONFLUENCE_BASE_URL=https://confluence.example.com \
CONFLUENCE_PAT=your_token \
uv run python server.py
```

## Register with Claude Desktop / Claude Code

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`) and
Claude Code (`claude mcp add-json`, or `.mcp.json` in a project) take the same block:

```json
{
  "mcpServers": {
    "confluence": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "--directory",
        "/absolute/path/to/MCPs/confluence",
        "run",
        "python",
        "server.py"
      ],
      "env": {
        "CONFLUENCE_BASE_URL": "https://cwiki.apache.org/confluence",
        "CONFLUENCE_PAT": "your-token"
      }
    }
  }
}
```

- Use the **absolute** path to `uv` (`which uv`); Claude Desktop does not inherit your shell `PATH`.
- `--directory` makes uv use this folder's `pyproject.toml`, `uv.lock` and `.python-version`
  no matter which directory the client launches from.

See the [top-level README](../README.md) for the full multi-server setup.

## CQL examples

```
# Pages in a specific space modified recently
space = "ENG" AND type = page ORDER BY lastModified DESC

# Full-text search
text ~ "deployment runbook" AND type = page

# Pages under a parent
ancestor = 12345

# By label
label = "architecture" AND space = "ARCH"
```
