# Jira Data Center MCP Server

An MCP server for Jira Data Center over stdio: JQL search, issue/comment retrieval, and guarded write tools (create, comment, resolve). Built for use with Claude Desktop and Claude Code.

## Tools

| Tool | Description |
|------|-------------|
| `search_issues` | Search issues via JQL. Returns key, summary, status, assignee, priority, type, created, updated, plus any extra `fields` you request (`*all` for everything). |
| `get_issue` | Get full details for a single issue by key (includes description, labels, components, fix versions). |
| `get_comments` | List comments on an issue. |
| `list_transitions` | List workflow transitions currently available on an issue. |
| `get_create_fields` | Discover required/available fields for a project + issue type (Jira 9+ createmeta, with legacy fallback). |
| `add_comment` ✍️ | Post a comment. Preview first; posts only with `confirm=True` + the server-issued token. |
| `create_issue` ✍️ | Create an issue or sub-task. Preview → confirm token; rate-limited (default 5/60s). |
| `resolve_ticket` ✍️ | Apply a transition (default `Done`) with a closing comment. Preview → confirm token; rate-limited. |

✍️ = writes to Jira. Each write tool returns a preview and a single-use `confirmation_token` first; nothing changes until it is called again with the same arguments, `confirm=True`, and that token (valid `JIRA_CONFIRM_TTL` seconds, default 300).

## Setup

### 1. Install dependencies

```bash
cd jira-mcp-server
pip install -e .
# or with uv:
uv pip install -e .
```

### 2. Set environment variables

**Option A — Basic auth (username + password):**
```bash
export JIRA_BASE_URL="https://jira.yourcompany.com"
export JIRA_USERNAME="your-username"
export JIRA_PASSWORD="your-password"
```

**Option B — Personal Access Token (recommended):**
```bash
export JIRA_BASE_URL="https://jira.yourcompany.com"
export JIRA_PAT="your-personal-access-token"
```

### 3. Register with Claude Desktop / Claude Code

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`) and
Claude Code (`claude mcp add-json`, or `.mcp.json` in a project) take the same block:

```json
{
  "mcpServers": {
    "jira": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "--directory",
        "/absolute/path/to/MCPs/jira",
        "run",
        "python",
        "server.py"
      ],
      "env": {
        "JIRA_BASE_URL": "https://issues.apache.org/jira",
        "JIRA_PAT": "your-personal-access-token"
      }
    }
  }
}
```

- Use the **absolute** path to `uv` (`which uv`); Claude Desktop does not inherit your shell `PATH`.
- `--directory` makes uv use this folder's `pyproject.toml`, `uv.lock` and `.python-version`
  no matter which directory the client launches from.

See the [top-level README](../README.md) for the full multi-server setup.

## Example usage in Claude Code

Once registered, you can ask Claude things like:

- "Search Jira for all open bugs in project MYPROJ"
- "Find issues assigned to me that are in progress"
- "Get the details of PROJ-123"

Claude will call the appropriate MCP tool automatically.

## Self-signed certificates

If your Jira instance uses a self-signed cert, you can set `verify=False` in the httpx client calls in `server.py`, or set the `SSL_CERT_FILE` environment variable to your CA bundle.
