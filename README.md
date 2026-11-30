# MCPs

Personal collection of MCP servers for use with Claude Desktop and Claude Code.

## Servers

| Server | Directory | Tools |
|--------|-----------|-------|
| **Jira** | [`jira/`](jira/README.md) | `search_issues`, `get_issue`, `get_comments`, `list_transitions`, `get_create_fields`, and the guarded writes `add_comment`, `create_issue`, `resolve_ticket` |
| **Confluence** | [`confluence/`](confluence/README.md) | `search_pages`, `get_page`, `list_spaces` |
| **GitHub** | [`github/`](github/README.md) | `search_repos`, `get_repo`, `list_branches`, `get_file`, `list_issues`, `get_issue`, `list_pull_requests`, `get_pull_request`, `search_code` |
| **Ponymail** | [`ponymail/`](ponymail/README.md) | `search_emails`, `get_email`, `get_list_stats`, `list_threads` |
| **Slack** | [`slack/`](slack/README.md) | `search_messages`, `list_channels`, `get_channel_history`, `get_thread`, `get_user` |

All servers are read-only except Jira's write tools. Each of those returns a preview and a single-use confirmation token first, and only acts when called again with `confirm=True` and that token.

## Conventions

- **Runtime**: Python 3.12 (pinned per server in `.python-version`), managed with `uv`
- **Framework**: `MCPServer` from `mcp.server.mcpserver` (`mcp[cli]>=2.3.0,<3`; this was `FastMCP` in 1.x)
- **Transport**: stdio
- **Auth/config**: environment variables only
- **HTTP client**: `httpx` (async)

## Setup

Install [uv](https://docs.astral.sh/uv/) (`brew install uv`), then build each server's environment:

```sh
for d in jira confluence github ponymail slack; do (cd "$d" && uv sync); done
```

## Claude Desktop (macOS)

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (Claude Desktop → Settings → Developer → Edit Config). Merge an `mcpServers` block into the existing top-level object; keep any other keys such as `preferences`, and mind the commas:

```json
{
  "mcpServers": {
    "jira": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/MCPs/jira", "run", "python", "server.py"],
      "env": {
        "JIRA_BASE_URL": "https://issues.apache.org/jira",
        "JIRA_PAT": "your-token"
      }
    },
    "confluence": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/MCPs/confluence", "run", "python", "server.py"],
      "env": {
        "CONFLUENCE_BASE_URL": "https://cwiki.apache.org/confluence",
        "CONFLUENCE_PAT": "your-token"
      }
    },
    "github": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/MCPs/github", "run", "python", "server.py"],
      "env": {
        "GITHUB_PAT": "github_pat_your-token"
      }
    },
    "ponymail": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/MCPs/ponymail", "run", "python", "server.py"],
      "env": {
        "PONYMAIL_BASE_URL": "https://lists.apache.org"
      }
    },
    "slack": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/MCPs/slack", "run", "python", "server.py"],
      "env": {
        "SLACK_TOKEN": "xoxp-your-token"
      }
    }
  }
}
```

Why this exact form:

- **Absolute `uv` path.** Claude Desktop is a GUI app and does not inherit your shell's `PATH`, so a bare `"uv"` often fails with "spawn uv ENOENT". Use the output of `which uv`.
- **`--directory`.** Claude Desktop launches servers from `/`. Without `--directory`, uv can't find the server's `pyproject.toml`/`uv.lock` and runs a bare interpreter with no `mcp` installed.
- **`run python server.py`, not `run server.py`.** Invoking via `python` makes uv use the locked project environment rather than the script's inline (PEP 723) metadata.

After saving, fully quit Claude Desktop (⌘Q) and reopen it. Logs live in `~/Library/Logs/Claude/mcp-server-<name>.log`.

## Claude Code

The same JSON works in a project's `.mcp.json`. You can also register a server from the CLI:

```sh
claude mcp add jira --scope user \
  -e JIRA_BASE_URL=https://issues.apache.org/jira -e JIRA_PAT=your-token \
  -- uv --directory /absolute/path/to/MCPs/jira run python server.py
```

## Testing a server by hand

```sh
cd ponymail && PONYMAIL_BASE_URL=https://lists.apache.org uv run mcp dev server.py   # MCP Inspector UI
```

## Adding a new server

1. Create a subdirectory: `<name>/`
2. Add `server.py`, `pyproject.toml` (with `mcp[cli]>=2.3.0,<3`, `httpx`, and `requires-python >=3.11`), `.python-version`, and `README.md`
3. Create `mcp = MCPServer("<name>-server")` and use `@mcp.tool()` to expose tools; accept all config via env vars
4. Run `uv lock` to generate the lockfile
5. Update this README and `CLAUDE.md`
