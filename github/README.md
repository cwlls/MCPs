# GitHub MCP Server

Read-only MCP server for GitHub, authenticated via a Personal Access Token (PAT).

## Tools

| Tool | Description |
|------|-------------|
| `search_repos` | Search repositories by query |
| `get_repo` | Get metadata for a single repository |
| `list_branches` | List branches with head SHAs |
| `get_file` | Retrieve a file's contents (raw fetch for files >1 MB), or list a directory |
| `list_issues` | List issues (filterable by state and labels) |
| `get_issue` | Get full details for a single issue |
| `list_pull_requests` | List pull requests (filterable by state) |
| `get_pull_request` | Get full details for a single PR |
| `search_code` | Search code across GitHub |

## Setup

### 1. Create a PAT

Go to **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens** (or classic tokens) and create a token with read-only scopes. For public repos no scopes are required; for private repos add `Contents` and `Metadata` read access.

### 2. Install dependencies

```bash
cd github
uv sync
```

### 3. Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GITHUB_PAT` | No* | Personal Access Token. Without it, requests are unauthenticated (60 req/hr). With it, rate limit is 5 000 req/hr. |

*Unauthenticated access works for public repos at a lower rate limit.

### 4. Register with Claude Desktop / Claude Code

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`) and
Claude Code (`claude mcp add-json`, or `.mcp.json` in a project) take the same block:

```json
{
  "mcpServers": {
    "github": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "--directory",
        "/absolute/path/to/MCPs/github",
        "run",
        "python",
        "server.py"
      ],
      "env": {
        "GITHUB_PAT": "github_pat_your-token"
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
GITHUB_PAT=<your-token> uv run python server.py
```
