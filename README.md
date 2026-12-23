# graphify-remote-mcp

**Language / Ngôn ngữ:** **English** | [Tiếng Việt](README.vi.md)

[![CI](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/ci.yml)
[![Docker Multi-Arch](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/docker-publish.yml)
[![Platforms](https://img.shields.io/badge/Docker-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white)](https://github.com/DNCTrung/graphify-remote-mcp/pkgs/container/graphify-remote-mcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP Streamable HTTP](https://img.shields.io/badge/MCP-2025--03--26%20Streamable%20HTTP-6E56CF)](https://modelcontextprotocol.io/)
[![Docker + Caddy 2](https://img.shields.io/badge/Deploy-Docker%20%2B%20Caddy%20Auto--HTTPS-00ADD8?logo=docker&logoColor=white)](docs/DEPLOY_VPS.md)

A **centralized, multi-repo, multi-branch [Graphify](https://github.com/safishamsi/graphify) MCP Server** over **Streamable HTTP (`2025-03-26`)**. Host your codebase knowledge graphs once on a VPS behind Caddy Auto-HTTPS, keep every active branch automatically indexed via Git webhooks and worktrees, and connect **Antigravity, Claude Code, Cursor, VS Code**, or any MCP client using scoped per-device tokens.

> Stop rebuilding `graphify-out/` on every developer laptop or passing huge local stdio processes around. One server, every repo, every branch, live RBAC & Web UI.

---

## Key Features

- **Centralized Streamable HTTP MCP Server** — 13 MCP tools + 3 MCP resources served over `/mcp`, `/mcp/r/{repo}`, and `/mcp/r/{repo}/b/{branch}` with SSE streaming.
- **Multi-Repo & Multi-Branch Indexing** — Bare git clones, lightweight `git worktree` checkouts, base-branch graph seeding, deterministic collision-free slugs, LRU graph caching with hot-reload, and automatic TTL pruning.
- **3-Tier Context Scoping & Safe Fallback** — Resolve `repo`/`branch` from tool arguments, URL/query/headers, or server defaults, with a clear fallback banner when a newly pushed branch is still building.
- **Automated Git Sync** — Signed GitHub (`X-Hub-Signature-256`) and GitLab (`X-Gitlab-Token`) webhooks, background poller (`POLL_INTERVAL_SECONDS`), and on-demand `sync_branch` MCP/API trigger.
- **Fallback Upload API & CLI** — Push unpushed local work-in-progress graphs straight from your machine via `graphify-remote upload` or `POST /api/v1/graphs/{repo}/{branch}`.
- **Free AST + Optional Gemini Semantic Extraction** — Zero-cost Tree-sitter AST code graphs by default; opt in per repo (`semantic: true`) for Gemini-powered doc/markdown enrichment.
- **Built-in Web UI Dashboard (`/ui`)** — Live overview, repository & branch status, one-click sync, `GRAPH_REPORT.md` viewer, token lifecycle management, and copy-paste Quick Connect configs.
- **Per-User / Per-Device Token RBAC** — `gmcp_<8hex>_<32random>` tokens stored SHA-256 hashed in SQLite (WAL), with `read` / `write` / `admin` roles, `allowed_repos` ACL, expiration, instant revoke, rotation, and usage audit.
- **Production VPS Ready** — Non-root Docker image, internal-only backend network, Caddy 2 Auto-HTTPS (HTTP/3, `flush_interval -1`, 60 MB upload cap, security headers).

> Full deep-dive: **[Features Guide (EN)](docs/FEATURES.en.md)** | **[Hướng dẫn tính năng (VI)](docs/FEATURES.vi.md)**

---

## Architecture

```mermaid
flowchart LR
    subgraph Clients["Developer Machines & CI"]
        IDE["IDE / AI Agents<br/>(Antigravity, Claude Code, Cursor, VS Code)"]
        CLI["graphify-remote CLI<br/>(unpushed WIP upload)"]
        Browser["Web Browser<br/>(/ui Dashboard)"]
        Git["GitHub / GitLab<br/>(push & delete webhooks)"]
    end

    subgraph VPS["Production VPS (Docker Compose)"]
        Caddy["Caddy 2 Reverse Proxy<br/>Auto-HTTPS (80/443/UDP)<br/>flush_interval -1"]

        subgraph App["graphify-mcp Container (Python 3.12, non-root)"]
            Auth["Auth & RBAC Middleware<br/>SHA-256 Tokens + Session Cookie"]
            MCP["Streamable HTTP MCP<br/>13 Tools + 3 Resources"]
            API["REST API & Web UI<br/>/api/v1/* & /ui"]
            WH["Webhook & Poller Engine<br/>HMAC-SHA256 / GitLab Token"]
            Builder["Graph Builder<br/>AST + Optional Gemini"]
            Cache["Thread-Safe LRU Cache<br/>Hot-Reload on mtime+size"]
        end

        subgraph Storage["Persistent Volume (/data)"]
            DB[("SQLite (WAL)<br/>state.db")]
            Bare["Bare Git Repos<br/>/data/bare"]
            WT["Git Worktrees<br/>/data/worktrees"]
            Graphs["graph.json & GRAPH_REPORT.md<br/>/data/graphs"]
        end
    end

    IDE -->|"HTTPS + Bearer gmcp_..."| Caddy
    CLI -->|"HTTPS Upload / Sync"| Caddy
    Browser -->|"HTTPS Cookie / Admin Key"| Caddy
    Git -->|"Webhook POST"| Caddy

    Caddy -->|"Internal HTTP :8080"| Auth
    Auth --> MCP
    Auth --> API
    Auth --> WH

    MCP --> Cache
    API --> Cache
    API --> DB
    Auth --> DB
    WH --> Builder
    Builder --> Bare
    Builder --> WT
    Builder --> Graphs
    Builder --> DB
    Cache --> Graphs
```

---

## Quick Start (Docker Compose)

```bash
git clone https://github.com/DNCTrung/graphify-remote-mcp.git
cd graphify-remote-mcp

# 1. Configure environment & repositories
cp .env.example .env
cp repos.example.yaml repos.yaml
mkdir -p data ssh && chmod 700 ssh
chown -R 1000:1000 data ssh

# 2. Generate strong secrets for .env
python3 -c "import secrets; print('GRAPHIFY_ADMIN_KEY=gmcp_admin_' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('WEBHOOK_SECRET=' + secrets.token_hex(32))"

# 3. Edit .env (set GRAPHIFY_DOMAIN, GRAPHIFY_ADMIN_KEY, WEBHOOK_SECRET, GITHUB_TOKEN/GITLAB_TOKEN)
#    and edit repos.yaml with your repositories

# 4. Start the stack
docker compose up -d --build
```

Verify the server is healthy:

```bash
curl -fsS https://graphify.example.com/health
```

Open `https://graphify.example.com/ui`, sign in with `GRAPHIFY_ADMIN_KEY`, and mint your first per-device token!

---

## Connect an MCP Client

Most IDEs support Streamable HTTP MCP directly with a Bearer token. Scope to a repo or branch right in the URL:

```json
{
  "mcpServers": {
    "graphify-my-app": {
      "url": "https://graphify.example.com/mcp/r/my-app/b/main",
      "headers": {
        "Authorization": "Bearer gmcp_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

Or generate a snippet via the CLI:

```bash
graphify-remote client-config --client cursor
graphify-remote client-config --client claude
graphify-remote client-config --client antigravity
graphify-remote client-config --client vscode
```

See **[Client Setup Guide](docs/CLIENT_SETUP.md)** for full IDE/Agent configs and local WIP uploads.

---

## 13 MCP Tools & 3 Resources

| Category | Tool / Resource | Scope / Role | Purpose |
| :--- | :--- | :--- | :--- |
| **Query Core** | `query_graph` | `read` | Search/traverse graph nodes and relationships (`repo`, `branch` optional) |
| | `get_node` | `read` | Retrieve full details for a specific node |
| | `get_neighbors` | `read` | List incoming and outgoing neighbors around a node |
| | `get_community` | `read` | Inspect members and summary of a detected community |
| | `god_nodes` | `read` | Return highest-degree architectural hubs |
| | `graph_stats` | `read` | Node, edge, and community counts and metadata |
| | `shortest_path` | `read` | Find the shortest dependency/call path between two nodes |
| | `affected_nodes` | `read` | Impact analysis: nodes transitively affected by changes |
| | `get_graph_report` | `read` | Read the generated `GRAPH_REPORT.md` summary |
| **Multi-Repo / Branch** | `list_repos` | `read` | List configured and uploaded repositories visible to the token |
| | `list_branches` | `read` | List indexed branches, status, commit SHA, and graph counts |
| | `compare_branches` | `read` | Diff nodes/edges/communities between two branches |
| | `sync_branch` | `write` | Trigger a fresh git fetch + graph rebuild for a branch |
| **MCP Resources** | `graphify://repos` | `read` | Repository catalog as JSON resource |
| | `graphify://{repo}/{branch}/report` | `read` | Full `GRAPH_REPORT.md` resource |
| | `graphify://{repo}/{branch}/stats` | `read` | Branch graph statistics resource |

---

## Prebuilt Multi-Arch Docker Images (`amd64` + `arm64`)

Every push to `main` and every SemVer tag (`vX.Y.Z`) builds **native** `linux/amd64` and `linux/arm64` images (ideal for x86_64 VPS, Oracle Cloud Ampere, AWS Graviton, Hetzner CAX, Raspberry Pi 4/5, and Apple Silicon):

```bash
# Latest release
docker pull ghcr.io/dnctrung/graphify-remote-mcp:latest

# Pin a specific version tag
docker pull ghcr.io/dnctrung/graphify-remote-mcp:0.1.0
```

To publish a new version tag across GHCR (plus optional Docker Hub / custom registries configured via Actions secrets), push a SemVer tag:

```bash
git tag -a v0.2.0 -m "Release v0.2.0"
git push origin v0.2.0
```

See **[VPS Deployment Guide](docs/DEPLOY_VPS.md)** for optional Docker Hub & custom registry secrets.

---

## Documentation

| Document | Description |
| :--- | :--- |
| **[README.vi.md](README.vi.md)** | Vietnamese overview (Tổng quan tiếng Việt) |
| **[docs/FEATURES.en.md](docs/FEATURES.en.md)** | Detailed feature-by-feature guide (English) |
| **[docs/FEATURES.vi.md](docs/FEATURES.vi.md)** | Detailed feature-by-feature guide (Tiếng Việt) |
| **[docs/DEPLOY_VPS.md](docs/DEPLOY_VPS.md)** | Ubuntu/Debian VPS deployment, firewall, DNS, SSH keys, webhooks, backups & upgrades |
| **[docs/CLIENT_SETUP.md](docs/CLIENT_SETUP.md)** | Setup for 13 tools & platforms (Antigravity, Cursor, VS Code, Claude Code/Desktop, Codex, Gemini CLI, Windsurf, OpenCode, Cline/Roo/Kilo, Zed, JetBrains, CI/CD) + CLI workflow |
| **[docs/CLIENT_SETUP.vi.md](docs/CLIENT_SETUP.vi.md)** | Vietnamese multi-tool setup guide (Hướng dẫn kết nối 13 công cụ tiếng Việt) |

---

## Tech Stack

- **Runtime:** Python 3.12 (`>=3.11` package compatibility)
- **Graph Engine:** [`graphifyy[mcp]>=0.9.57`](https://pypi.org/project/graphifyy/) + optional `graphifyy[gemini]>=0.9.57` (`[semantic]` extra)
- **Web & Transport:** Starlette, Uvicorn, Streamable HTTP MCP (`2025-03-26`)
- **State & Storage:** SQLite (WAL mode), bare Git repositories, `git worktree`
- **Deployment:** Docker, Docker Compose, Caddy 2 (Auto-HTTPS & HTTP/3)

---

## Local Development

```bash
uv sync --extra semantic --extra dev
uv run graphify-mcp-server
```

Run checks:

```bash
uv run pytest
uv run ruff check src tests
```

---

## License

Released under the [MIT License](LICENSE).
