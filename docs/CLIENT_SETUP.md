# Client Setup & Multi-Tool Guide (13 Tools & Platforms)

**English** | [Tiếng Việt](CLIENT_SETUP.vi.md) · [Back to README](../README.md) · [Features (EN)](FEATURES.en.md) · [VPS Deployment](DEPLOY_VPS.md)

Connect any Streamable HTTP (`2025-03-26`) MCP-compatible IDE, terminal agent, desktop app, or CI/CD pipeline to your centralized **`graphify-remote-mcp`** server.

---

## Compatibility Matrix

| Group | Tool / Platform | Transport / Config Key | Default Config Location | `client-config` Flag |
| :--- | :--- | :--- | :--- | :--- |
| **AI IDEs & Editors** | **Google Antigravity** | Native HTTP (`serverUrl`) | `~/.gemini/antigravity/mcp_config.json` | `--client antigravity` |
| | **Cursor** | Native HTTP (`url`) | `~/.cursor/mcp.json` or `.cursor/mcp.json` | `--client cursor` |
| | **VS Code (Copilot Chat)** | Native HTTP (`type: "http"`) | `.vscode/mcp.json` / User MCP config | `--client vscode` |
| | **Windsurf (Codeium)** | Native HTTP (`serverUrl`) | `~/.codeium/windsurf/mcp_config.json` | `--client windsurf` |
| | **Zed Editor** | `context_servers` (`mcp-remote`) | `~/.config/zed/settings.json` | — (snippet below) |
| | **JetBrains IDEs** (IntelliJ / WebStorm / PyCharm) | AI Assistant → MCP Streamable HTTP | Settings → Tools → AI Assistant → MCP | — (UI steps below) |
| **CLI & Terminal Agents** | **Claude Code** | Native HTTP (`type: "http"`) | `claude mcp add` / `.mcp.json` | `--client claude` |
| | **OpenAI Codex CLI** | Native HTTP (TOML `url`) | `~/.codex/config.toml` | `--client codex` |
| | **Gemini CLI** | Native HTTP (`httpUrl`) | `~/.gemini/settings.json` | `--client gemini` |
| | **OpenCode** | Native HTTP (`type: "remote"`) | `opencode.json` | `--client opencode` |
| **IDE Extensions** | **Cline / Roo Code / Kilo Code** | Native HTTP (`type: "streamableHttp"`) | `cline_mcp_settings.json` / `.kilocode/mcp.json` | `--client cline` |
| **Desktop Apps** | **Claude Desktop** | Custom Connectors / `mcp-remote` | `claude_desktop_config.json` | `--client claude-desktop` |
| **CI / CD Automation** | **GitHub Actions & GitLab CI** | REST API / `graphify-remote` CLI | `.github/workflows/*.yml` / `.gitlab-ci.yml` | — (YAML below) |

---

## Before You Start

1. Open `https://graphify.example.com/ui`, sign in with `GRAPHIFY_ADMIN_KEY`, and open **Auth Tokens**.
2. Create a **dedicated token per user/device**:
   - **`read`** for normal coding and querying across devices.
   - **`write`** for devices or CI runners that trigger `sync_branch` or push local WIP graphs with `graphify-remote upload`.
   - Restrict **`allowed_repos`** to only the repositories that device needs.
3. Copy the plaintext token (`gmcp_<8hex>_<32random>`) immediately — it is shown **only once**.

### URL Scoping Options (3-Tier Context)

| URL Pattern | Behavior |
| :--- | :--- |
| `https://graphify.example.com/mcp` | Server defaults (override per tool call with `repo`, `branch`) |
| `https://graphify.example.com/mcp/r/<repo>` | Pinned to `<repo>`, uses its `default_branch` |
| `https://graphify.example.com/mcp/r/<repo>/b/<branch>` | Pinned to `<repo>` and `<branch>` (supports `/` or `%2F` in branch names) |

You can also pass `?repo=<repo>&branch=<branch>` or headers `X-Graphify-Repo` / `X-Graphify-Branch`. Direct tool arguments always take highest priority.

> **Auto-generate configs from your server or CLI:**
> - **Web UI:** Open `/ui` → **Quick Connect** → pick your client, optional repo/branch, and copy.
> - **CLI:** `graphify-remote --url https://graphify.example.com client-config --client <name> [--repo my-app] [--branch feat/auth]`

---

## AI IDEs & Editors

### 1. Google Antigravity

Config path: `~/.gemini/antigravity/mcp_config.json` (or workspace config).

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

**Workspace-pinned to a branch:** change `serverUrl` to `https://graphify.example.com/mcp/r/my-app/b/feat/new-ui`.

---

### 2. Cursor

- **Global:** `~/.cursor/mcp.json`
- **Project:** `<project>/.cursor/mcp.json` (add to `.gitignore` if it contains a token)

```json
{
  "mcpServers": {
    "graphify": {
      "url": "https://graphify.example.com/mcp/r/my-app/b/main",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

### 3. VS Code (GitHub Copilot Chat)

- **Workspace:** `<project>/.vscode/mcp.json`
- **Global:** Command Palette → **MCP: Open User Configuration**

Use `${input:...}` so secrets stay out of Git history:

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

---

### 4. Windsurf (Codeium)

Config path: `~/.codeium/windsurf/mcp_config.json`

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

---

### 5. Zed Editor

Config path: `~/.config/zed/settings.json` (uses `npx -y mcp-remote` bridge if your Zed build uses stdio context servers):

```json
{
  "context_servers": {
    "graphify": {
      "command": {
        "path": "npx",
        "args": [
          "-y",
          "mcp-remote",
          "https://graphify.example.com/mcp",
          "--header",
          "Authorization:${AUTH_HEADER}"
        ],
        "env": {
          "AUTH_HEADER": "Bearer gmcp_YOUR_TOKEN_HERE"
        }
      },
      "settings": {}
    }
  }
}
```

---

### 6. JetBrains IDEs (IntelliJ IDEA / WebStorm / PyCharm)

1. Open **Settings → Tools → AI Assistant → Model Context Protocol (MCP)**.
2. Click **+** → select **Add HTTP / Streamable HTTP Server**.
3. Set:
   - **Name:** `graphify`
   - **URL:** `https://graphify.example.com/mcp` (or `/mcp/r/<repo>/b/<branch>`)
   - **Header:** `Authorization` = `Bearer gmcp_YOUR_TOKEN_HERE`
4. Click **Apply** and verify all 13 tools load.

---

## CLI & Terminal Agents

### 7. Claude Code

**CLI one-liner (recommended):**

```bash
# Global (all repos allowed by token)
claude mcp add --transport http graphify \
  https://graphify.example.com/mcp \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"

# Workspace-scoped to a repo & branch (writes project .mcp.json)
claude mcp add --transport http --scope project graphify-my-app \
  https://graphify.example.com/mcp/r/my-app/b/main \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"
```

**Or edit `.mcp.json` directly:**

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

### 8. OpenAI Codex CLI

Config path: `~/.codex/config.toml`

Set `export GRAPHIFY_TOKEN="gmcp_YOUR_TOKEN_HERE"` in your shell profile so no secret sits in `config.toml`:

```toml
[mcp_servers.graphify]
url = "https://graphify.example.com/mcp"
bearer_token_env_var = "GRAPHIFY_TOKEN"
# Or inline (keep private):
# http_headers = { Authorization = "Bearer gmcp_YOUR_TOKEN_HERE" }
```

---

### 9. Gemini CLI

Config path: `~/.gemini/settings.json`

```json
{
  "mcpServers": {
    "graphify": {
      "httpUrl": "https://graphify.example.com/mcp",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

### 10. OpenCode

Config path: `opencode.json` (project root or global `~/.config/opencode/opencode.json`)

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "graphify": {
      "type": "remote",
      "url": "https://graphify.example.com/mcp",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      },
      "enabled": true
    }
  }
}
```

---

## IDE Extensions

### 11. Cline / Roo Code / Kilo Code

Config path:
- **Cline / Roo Code:** open MCP Servers panel → *Configure MCP Servers* (`cline_mcp_settings.json`)
- **Kilo Code:** `.kilocode/mcp.json`

```json
{
  "mcpServers": {
    "graphify": {
      "type": "streamableHttp",
      "url": "https://graphify.example.com/mcp",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

## Desktop Apps

### 12. Claude Desktop

- **Option A — Custom Connectors (Pro/Max/Team):** Settings → **Connectors** → add `https://graphify.example.com/mcp` with Bearer auth if supported by your plan.
- **Option B — `mcp-remote` bridge (all plans, requires Node.js):**
  - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
  - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
  - Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "graphify": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://graphify.example.com/mcp",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": {
        "AUTH_HEADER": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

---

## CI / CD Automation

### 13. GitHub Actions & GitLab CI

Trigger a remote git sync or push a locally built graph after every push (use a dedicated `write` token stored in CI secrets as `GRAPHIFY_TOKEN`):

**GitHub Actions (`.github/workflows/graphify-sync.yml`):**

```yaml
name: Sync Graphify MCP
on:
  push:
    branches: [main, develop, "feat/*", "fix/*"]

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - name: Trigger Graphify branch sync
        run: |
          curl -fsS -X POST \
            -H "Authorization: Bearer ${{ secrets.GRAPHIFY_TOKEN }}" \
            -H "Content-Type: application/json" \
            -d "{\"branch\":\"${GITHUB_REF_NAME}\"}" \
            "${{ secrets.GRAPHIFY_SERVER_URL }}/api/v1/repos/${GITHUB_EVENT_REPOSITORY_NAME}/sync"
        env:
          GITHUB_EVENT_REPOSITORY_NAME: ${{ github.event.repository.name }}
```

**GitLab CI (`.gitlab-ci.yml`):**

```yaml
graphify_sync:
  stage: deploy
  image: curlimages/curl:latest
  rules:
    - if: $CI_COMMIT_BRANCH
  script:
    - |
      curl -fsS -X POST \
        -H "Authorization: Bearer ${GRAPHIFY_TOKEN}" \
        -H "Content-Type: application/json" \
        -d "{\"branch\":\"${CI_COMMIT_BRANCH}\"}" \
        "${GRAPHIFY_SERVER_URL}/api/v1/repos/${CI_PROJECT_NAME}/sync"
```

*(Prefer native HMAC webhooks when possible — see [DEPLOY_VPS.md](DEPLOY_VPS.md).)*

---

## `graphify-remote` CLI Workflow

Install the CLI on any laptop or CI runner:

```bash
uv tool install "git+https://github.com/DNCTrung/graphify-remote-mcp.git"
# or inside a cloned checkout:
uv sync
```

Set environment variables (matching `cli.py` defaults — `GRAPHIFY_URL` and `GRAPHIFY_API_KEY` are also accepted as aliases):

```bash
export GRAPHIFY_SERVER_URL="https://graphify.example.com"
export GRAPHIFY_TOKEN="gmcp_YOUR_TOKEN_HERE"
```

### Generate Configs for Any Supported Client

```bash
graphify-remote client-config --client antigravity
graphify-remote client-config --client claude
graphify-remote client-config --client claude-desktop
graphify-remote client-config --client cursor
graphify-remote client-config --client vscode
graphify-remote client-config --client codex
graphify-remote client-config --client gemini
graphify-remote client-config --client windsurf
graphify-remote client-config --client opencode
graphify-remote client-config --client cline
# Pin to a repo & branch:
graphify-remote client-config --client cursor --repo my-app --branch feat/auth
```

### Install Agent Rules (Stop Using Local `graphify update`)

In addition to the server's built-in MCP `instructions` sent on `initialize`, install a concise rule block so AI tools always use `graphify-remote` (`sync_branch`, `query_graph`, `compare_branches`) instead of the local `graphify update` skill:

```bash
# Global rule (preserves existing rules such as CodeGraph)
graphify-remote install-rules --platform antigravity --scope global
graphify-remote install-rules --platform claude --scope global
graphify-remote install-rules --platform codex --scope global
graphify-remote install-rules --platform gemini --scope global

# Project-scoped rule (Cursor, VS Code, Windsurf, OpenCode, Cline, etc.)
graphify-remote install-rules --platform cursor --scope project --dir .
graphify-remote install-rules --platform vscode --scope project --dir .

# Remove cleanly anytime
graphify-remote install-rules --platform antigravity --scope global --uninstall
```

If you previously installed local git hooks from `graphify`, run `graphify hook uninstall` inside those repositories.

### Upload Unpushed Local Work-in-Progress

When working offline or before pushing a branch, upload your local `graphify-out/` (requires `write` or `admin` token):

```bash
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" upload \
  --repo my-app \
  --branch feat/wip-auth
```

### Sync & Status

```bash
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" status
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" sync \
  --repo my-app --branch main --wait
```

### Manage Tokens (`admin` token required)

```bash
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens list

graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens create \
  --name "alice-macbook" \
  --owner "alice" \
  --device "macbook-pro" \
  --role read \
  --repos my-app \
  --expires-days 90

graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_ADMIN_KEY" tokens revoke <TOKEN_ID>
```

---

## Multi-Branch Daily Workflow & Prompt Cheatsheet

- **Explore architecture on the current branch:** *"Call `query_graph` for authentication flow on `my-app` branch `feat/auth-v2`."*
- **Check blast radius before refactoring:** *"Run `affected_nodes` on `verify_token` before I change its signature."*
- **Review branch drift before opening a PR:** *"Call `compare_branches` with `base_branch='main'` and `head_branch='feat/auth-v2'`."*
- **Switching laptops mid-feature:** Push your branch (`git push`) → webhook updates the central graph in seconds → open the second laptop and keep querying immediately without running local extraction.
- **Unpushed edits:** Run `graphify-remote upload` from your laptop so your other devices immediately see the WIP graph (marked `source: "upload"` in `/ui`).

---

## Security Best Practices

- Never commit `gmcp_...` tokens into Git repositories — use env vars (`GRAPHIFY_TOKEN`), VS Code `${input:...}`, or `.gitignore`.
- Give developers `read` tokens by default; grant `write` only to CI runners or machines that upload WIP graphs.
- Name every token after its owner and device (e.g., `alice-macbook`, `ci-github-actions`) so audit columns (`last_used_at`, `last_ip`, `use_count`) stay meaningful and revocation is surgical.
- Set `--expires-days` for temporary or contractor devices.
