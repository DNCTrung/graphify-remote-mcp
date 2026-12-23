# Client Setup & CLI Guide

[Back to README](../README.md) · [Features (EN)](FEATURES.en.md) · [VPS Deployment](DEPLOY_VPS.md)

Connect **Antigravity**, **Claude Code**, **Cursor**, **VS Code**, or any MCP-compatible client to your **`graphify-remote-mcp`** server over Streamable HTTP (`2025-03-26`).

---

## Before You Start

1. Open `https://graphify.example.com/ui`, sign in with `GRAPHIFY_ADMIN_KEY`, and go to **Auth Tokens**.
2. Create a **dedicated token per user/device**:
   - Use role **`read`** for normal coding/querying.
   - Use role **`write`** if the device should trigger `sync_branch` or upload local WIP graphs with `graphify-remote upload`.
   - Restrict **`allowed_repos`** to only the repos that device needs.
3. Copy the token (`gmcp_<8hex>_<32random>`) immediately — it is shown **once**.

### URL Scoping Options

| URL Pattern | Scope |
| :--- | :--- |
| `https://graphify.example.com/mcp` | Server defaults (override per call with `repo`, `branch` args) |
| `https://graphify.example.com/mcp/r/<repo>` | Scoped to `<repo>`, default branch |
| `https://graphify.example.com/mcp/r/<repo>/b/<branch>` | Scoped to `<repo>` and `<branch>` |

You can also pass `?repo=<repo>&branch=<branch>` query parameters or headers `X-Graphify-Repo` / `X-Graphify-Branch`. Tool arguments always take highest priority.

---

## 1. Antigravity

Edit your MCP config file (global or workspace):

**Global (multi-repo via tool args or default repo):**

```json
{
  "mcpServers": {
    "graphify": {
      "serverUrl": "https://graphify.example.com/mcp",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

**Workspace-scoped (pinned to a repo & branch):**

```json
{
  "mcpServers": {
    "graphify-my-app": {
      "serverUrl": "https://graphify.example.com/mcp/r/my-app/b/feat/new-ui",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

## 2. Claude Code

**CLI one-liner (recommended):**

```bash
# Global (all repos accessible to token)
claude mcp add --transport http graphify \
  https://graphify.example.com/mcp \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"

# Workspace-scoped to a repo & branch (writes project .mcp.json when using --scope project)
claude mcp add --transport http --scope project graphify-my-app \
  https://graphify.example.com/mcp/r/my-app/b/main \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"
```

**Or edit `.mcp.json` directly (remember not to commit secrets — use env var expansion if supported or add `.mcp.json` to `.gitignore`):**

```json
{
  "mcpServers": {
    "graphify-my-app": {
      "type": "http",
      "url": "https://graphify.example.com/mcp/r/my-app/b/main",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

## 3. Cursor

**Global:** `~/.cursor/mcp.json`  
**Workspace-scoped:** `<project>/.cursor/mcp.json` (git-ignore if it contains your token)

**Global config:**

```json
{
  "mcpServers": {
    "graphify": {
      "url": "https://graphify.example.com/mcp",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

**Workspace-scoped config (pinned to repo & branch):**

```json
{
  "mcpServers": {
    "graphify-my-app": {
      "url": "https://graphify.example.com/mcp/r/my-app/b/develop",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

## 4. VS Code

**Workspace config:** `<project>/.vscode/mcp.json`

Use `${input:...}` so your token stays out of git history:

```json
{
  "inputs": [
    {
      "id": "graphify-token",
      "type": "promptString",
      "description": "Graphify Remote MCP Bearer Token",
      "password": true
    }
  ],
  "servers": {
    "graphify-my-app": {
      "type": "http",
      "url": "https://graphify.example.com/mcp/r/my-app/b/main",
      "headers": {
        "Authorization": "Bearer ${input:graphify-token}"
      }
    }
  }
}
```

For a **global** connection, run **MCP: Open User Configuration** in the Command Palette and use `https://graphify.example.com/mcp`.

---

## 5. `graphify-remote` CLI Workflow

Install the CLI locally on your developer laptop or CI runner:

```bash
uv tool install "git+https://github.com/DNCTrung/graphify-remote-mcp.git"
# or inside a cloned checkout:
uv sync
```

Configure environment variables (e.g., in your shell profile):

```bash
export GRAPHIFY_URL="https://graphify.example.com"
export GRAPHIFY_TOKEN="gmcp_YOUR_TOKEN_HERE"
```

### Generate Ready-to-Paste IDE Configs

```bash
graphify-remote client-config --client antigravity
graphify-remote client-config --client claude
graphify-remote client-config --client cursor
graphify-remote client-config --client vscode
```

### Upload Unpushed Local Work-in-Progress

When working on uncommitted code or a branch not yet pushed to GitHub/GitLab, build `graphify-out/` locally and upload it to the central server (requires a **`write`** or **`admin`** token):

```bash
# Upload local ./graphify-out to my-app / feat/wip-auth
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_TOKEN" upload \
  --repo my-app \
  --branch feat/wip-auth
```

Uploaded graphs are immediately hot-reloaded by the server's LRU cache and tagged with `source: "upload"` in `/ui` and `list_branches`.

### Trigger Remote Git Sync & Check Status

```bash
# Check server status, cache stats, and indexed branches
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_TOKEN" status

# Trigger remote git fetch + graph rebuild
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_TOKEN" sync --repo my-app --branch main
```

### Manage Tokens from the CLI (`admin` token required)

```bash
# List active/revoked tokens
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens list

# Create a per-device read token scoped to one repo
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens create \
  --name "alice-macbook" \
  --owner "alice" \
  --device "macbook-pro" \
  --role read \
  --repos my-app

# Revoke a lost or retired device immediately
graphify-remote --url "$GRAPHIFY_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens revoke <TOKEN_ID>
```

> **Tip:** Run `graphify-remote --help` or `graphify-remote <command> --help` to see all flags supported by your installed version.

---

## Security Best Practices

- Never commit `gmcp_...` tokens into Git repositories — use `.gitignore` for project MCP configs with inline secrets, or use VS Code `${input:...}` prompts.
- Give developers `read` tokens by default; grant `write` only to CI runners or machines that upload WIP graphs.
- Name every token after its owner and device (e.g., `alice-macbook`, `ci-github-actions`) so audit columns (`last_used_at`, `last_ip`, `use_count`) remain meaningful and revocation is surgical.
- Set `expires_at` for contractor or temporary tokens.
