# GitHub MCP Server

Read-only MCP server for GitHub, authenticated via a Personal Access Token (PAT).

## Tools

| Tool | Description |
|------|-------------|
| `search_repos` | Search repositories by query |
| `get_repo` | Get metadata for a single repository |
| `get_file` | Retrieve the contents of a file |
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

### 4. Claude Code configuration

Add to your `claude_desktop_config.json` (or `.claude/settings.json` MCP block):

```json
{
  "mcpServers": {
    "github": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/MCPs/github", "python", "server.py"],
      "env": {
        "GITHUB_PAT": "<your-token>"
      }
    }
  }
}
```

### 5. Run manually (for testing)

```bash
GITHUB_PAT=<your-token> uv run python server.py
```
