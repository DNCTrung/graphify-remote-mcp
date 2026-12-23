# Features Guide

**Language / Ngôn ngữ:** **English** | [Tiếng Việt](FEATURES.vi.md) · [Back to README](../README.md)

This document provides a complete, feature-by-feature reference for **`graphify-remote-mcp`**.

---

## Table of Contents

1. [Centralized Streamable HTTP MCP Server](#1-centralized-streamable-http-mcp-server)
2. [Multi-Repo & Multi-Branch Management](#2-multi-repo--multi-branch-management)
3. [3-Tier Context Scoping & Safe Fallback](#3-3-tier-context-scoping--safe-fallback)
4. [Automated Git Sync](#4-automated-git-sync)
5. [Fallback Upload API & `graphify-remote` CLI](#5-fallback-upload-api--graphify-remote-cli)
6. [Free AST Extraction + Optional Gemini Semantic Extraction](#6-free-ast-extraction--optional-gemini-semantic-extraction)
7. [Web UI Dashboard (`/ui`)](#7-web-ui-dashboard-ui)
8. [Per-User / Per-Device Auth Tokens & RBAC](#8-per-user--per-device-auth-tokens--rbac)
9. [Production VPS Deployment & Environment Reference](#9-production-vps-deployment--environment-reference)

---

## 1. Centralized Streamable HTTP MCP Server

`graphify-remote-mcp` exposes the full Graphify knowledge-graph toolset over the **MCP Streamable HTTP (`2025-03-26`)** transport built on **Starlette** and **Uvicorn**.

- **Endpoints:**
  - `/mcp` — Uses tool arguments, query string, headers, or server defaults.
  - `/mcp/r/{repo}` — Pre-scopes the connection to a specific repository.
  - `/mcp/r/{repo}/b/{branch}` — Pre-scopes the connection to a specific repository and branch.
- **Zero-buffering SSE:** Behind Caddy (`flush_interval -1`), streaming responses flush immediately with no stalling.
- **DNS-rebinding protection:** Controlled by `GRAPHIFY_DOMAIN` and `GRAPHIFY_ALLOWED_HOSTS`. Set `GRAPHIFY_ALLOWED_HOSTS=*` only behind a trusted reverse proxy that validates `Host`.

### 13 MCP Tools

**Query Core (9 tools — each accepts optional `repo` and `branch`):**

| Tool | Description | Minimum Role |
| :--- | :--- | :--- |
| `query_graph` | Query nodes, symbols, concepts, and edges using semantic/text traversal | `read` |
| `get_node` | Fetch full metadata for a single graph node | `read` |
| `get_neighbors` | Inspect incoming and outgoing relationships for a node | `read` |
| `get_community` | Retrieve the node cluster and summary for a detected community | `read` |
| `god_nodes` | Return the highest-degree hubs across the codebase | `read` |
| `graph_stats` | Return counts of nodes, edges, communities, and build metadata | `read` |
| `shortest_path` | Compute the shortest path linking two nodes | `read` |
| `affected_nodes` | Trace downstream impact from changes to a given node | `read` |
| `get_graph_report` | Return the generated `GRAPH_REPORT.md` architecture report | `read` |

**Multi-Repo & Multi-Branch (4 tools):**

| Tool | Description | Minimum Role |
| :--- | :--- | :--- |
| `list_repos` | List repositories accessible to the calling token | `read` |
| `list_branches` | List indexed branches with status (`pending`/`building`/`ready`/`error`), commit SHA, mode, and counts | `read` |
| `compare_branches` | Compare structural differences (nodes, edges, communities) between two branches | `read` |
| `sync_branch` | Trigger an immediate git fetch and graph rebuild for a branch | `write` |

### 3 MCP Resources

| URI Template | Description |
| :--- | :--- |
| `graphify://repos` | List of repositories visible to the authenticated token |
| `graphify://{repo}/{branch}/report` | Generated `GRAPH_REPORT.md` for that repo and branch |
| `graphify://{repo}/{branch}/stats` | Graph statistics and branch metadata |

---

## 2. Multi-Repo & Multi-Branch Management

Instead of duplicating full repository clones for every branch, `graphify-remote-mcp` uses a space-efficient **Bare Repo + Git Worktree** layout under `DATA_DIR` (default `/data`):

```text
/data/
├── state.db                          # SQLite (WAL) registry: branches & hashed tokens
├── bare/
│   └── <repo>.git/                   # Shared bare git clone (all refs & objects)
├── worktrees/
│   └── <repo>/<branch_slug>/         # Lightweight checkout per active branch
└── graphs/
    └── <repo>/<branch_slug>/
        └── graphify-out/
            ├── graph.json            # NetworkX-compatible knowledge graph
            └── GRAPH_REPORT.md       # Human- & agent-readable report
```

- **Deterministic, collision-free slugs:** Branch names like `feat/auth-v2` and `feat-auth-v2` never collide because slugs append a 10-character SHA-256 hash suffix (`<safe_prefix>__<10hex>`). All repo and branch names are strictly validated against path traversal and illegal git ref characters.
- **Base-branch seeding:** When a new feature branch is indexed, it can seed from the repository's default branch graph to accelerate incremental updates.
- **Thread-safe LRU graph cache:** Up to `MAX_CACHED_GRAPHS` (default `12`) loaded NetworkX graphs stay warm in memory. Every lookup checks `(st_mtime_ns, st_size)` so rebuilt or freshly uploaded graphs hot-reload seamlessly without restarting the server.
- **Concurrency & timeout control:** Builds are bounded by `MAX_CONCURRENT_BUILDS` (default `2`) and `BUILD_TIMEOUT_SECONDS` (default `300`) so a huge monorepo cannot starve the VPS.
- **Auto-pruning by TTL:** Stale feature branches inactive past `BRANCH_TTL_DAYS` (default `14`, or per-repo `ttl_days` in `repos.yaml`) are automatically pruned along with their worktree and graph output. Default branches are preserved.

---

## 3. 3-Tier Context Scoping & Safe Fallback

Every MCP tool call resolves the target `(repo, branch)` using a predictable **3-tier precedence order**:

```mermaid
flowchart TD
    T1["1. Tool Arguments<br/>(repo, branch)"] -->|"omitted"| T2["2. Connection Context<br/>(/mcp/r/{repo}/b/{branch},<br/>?repo=...&branch=...,<br/>X-Graphify-Repo / X-Graphify-Branch)"]
    T2 -->|"omitted"| T3["3. Server Defaults<br/>(DEFAULT_REPO / repos.yaml default_repo<br/>& repo default_branch)"]
    T3 --> Check{"Branch graph<br/>ready?"}
    Check -->|"Yes"| Serve["Query requested graph"]
    Check -->|"No (pending/building/missing)"| Fallback["Safe fallback to default_branch<br/>+ prepend fallback banner"]
```

- **Explicit always wins:** Passing `repo` or `branch` directly in a tool call overrides the URL, query string, or headers—great for cross-branch questions.
- **Zero-prompt IDE defaults:** Workspace configs can point at `/mcp/r/my-app/b/feat/new-ui` so agents automatically query the right branch without extra arguments.
- **Safe fallback banner:** If you connect to a brand-new branch whose graph is still indexing (or has not been pushed yet), queries safely fall back to the repository's `default_branch` and prepend a clear banner noting which branch was actually queried and the indexing status of the requested branch.

---

## 4. Automated Git Sync

Keep graphs continuously up to date with three complementary mechanisms:

1. **GitHub Webhook (`POST /webhooks/github`)**
   - Verifies HMAC-SHA256 signature via `X-Hub-Signature-256` using `WEBHOOK_SECRET`.
   - Reacts to `push` events (builds matching branches per `branch_patterns` in `repos.yaml`) and branch deletion events (cleans up worktree, graph, and DB row).
2. **GitLab Webhook (`POST /webhooks/gitlab`)**
   - Verifies shared token via `X-Gitlab-Token` using `WEBHOOK_SECRET`.
   - Reacts to push events and deleted branches (`after == 0000...`).
3. **Background Poller & On-Demand Sync**
   - Polls configured repositories every `POLL_INTERVAL_SECONDS` (default `300`; catches missed webhooks or firewall-restricted setups).
   - Manually trigger a rebuild anytime via the `sync_branch` MCP tool, `POST /api/v1/repos/{repo}/sync`, the `graphify-remote sync` CLI command, or the Web UI **Sync** button.

Branch filtering uses glob patterns configured in `repos.yaml`:

```yaml
branch_patterns:
  - main
  - develop
  - "feat/*"
  - "fix/*"
```

---

## 5. Fallback Upload API & `graphify-remote` CLI

Working on local uncommitted changes or an unpushed branch? Push your locally built `graphify-out/` directly to the central server:

- **Upload endpoint:** `POST /api/v1/graphs/{repo}/{branch}` (requires `write` or `admin` role + access to `{repo}`). Enforces `MAX_UPLOAD_MB` (default `50 MB`; Caddy allows up to `60 MB` including multipart overhead).
- **Delete endpoint:** `DELETE /api/v1/graphs/{repo}/{branch}` (requires `write` or `admin`).
- **Report endpoint:** `GET /api/v1/graphs/{repo}/{branch}/report` (requires `read`+).
- **Source tracking:** Uploaded branches are recorded with `source: "upload"` in SQLite so you can distinguish local WIP graphs from `source: "git"` server builds.

The companion **`graphify-remote`** CLI wraps uploads, syncs, status checks, token admin, and IDE config generation:

- `graphify-remote upload` — Upload local `graphify-out/` for a repo/branch
- `graphify-remote sync` — Trigger remote branch rebuild
- `graphify-remote status` — Inspect server status and indexed branches
- `graphify-remote tokens list|create|revoke` — Manage per-device tokens from your terminal
- `graphify-remote client-config --client antigravity|claude|cursor|vscode` — Print ready-to-paste MCP client JSON

See [Client Setup Guide](CLIENT_SETUP.md) for concrete command examples.

---

## 6. Free AST Extraction + Optional Gemini Semantic Extraction

- **Default (Free AST Mode):** Every repo defaults to `semantic: false`, using Tree-sitter AST extraction via `graphifyy`. No external LLM API key is required and indexing is fast, deterministic, and completely free.
- **Optional Gemini Semantic Mode:** Install the `[semantic]` extra (pre-installed in the Docker image via `graphifyy[gemini]>=0.9.57`), set `GEMINI_API_KEY` (and optionally `GRAPHIFY_GEMINI_MODEL`, e.g., `gemini-3-flash-preview`), and enable `semantic: true` per repo in `repos.yaml`. Semantic extraction enriches documentation, Markdown specs, and conceptual relationships alongside code AST nodes.
- **Exclude patterns:** Skip generated artifacts and vendored directories with `exclude` globs in `repos.yaml` (e.g., `dist/**`, `node_modules/**`, `vendor/**`, `*.min.js`).

---

## 7. Web UI Dashboard (`/ui`)

A built-in, responsive dashboard served directly from `https://<your-domain>/ui` lets admins and developers inspect and manage the server without SSH:

- **Overview:** Health status, active build concurrency, LRU cache utilization, repo/branch totals, and recent errors.
- **Repositories & Branches:** Browse every repo and branch with live status badges (`ready`, `building`, `pending`, `error`), source (`git` vs `upload`), commit SHA, node/edge/community counts, last built & queried timestamps, one-click **Sync**, and an inline **`GRAPH_REPORT.md` viewer**.
- **Auth Tokens:** Create, edit role/`allowed_repos`/expiration, rotate secrets, revoke instantly, or delete per-user/per-device tokens. Plaintext secrets are displayed **once** on create/rotate. Audit columns show `last_used_at`, `last_ip`, and `use_count`.
- **Quick Connect:** Copy-paste Streamable HTTP MCP configurations scoped to any repo/branch for Antigravity, Claude Code, Cursor, and VS Code.

Session authentication uses HTTP-only cookies via `/api/v1/auth/login`, `/api/v1/auth/logout`, and `/api/v1/auth/me` with TTL controlled by `SESSION_TTL_SECONDS` (default `43200` = 12 hours). The `Secure` cookie flag auto-enables on non-localhost domains and can be overridden with `COOKIE_SECURE`.

---

## 8. Per-User / Per-Device Auth Tokens & RBAC

Avoid sharing a single static API key across your team. Issue individual tokens per developer, laptop, or CI runner:

- **Token format:** `gmcp_<8hex>_<32random>`
- **Storage:** Only `token_prefix` (for identification) and the **SHA-256 `token_hash`** are stored in SQLite (`state.db`). The plaintext secret is returned **once** upon creation or rotation.
- **Bootstrap admin:** `GRAPHIFY_ADMIN_KEY` grants initial access to `/ui` and token management (legacy alias `GRAPHIFY_MCP_API_KEY` is also supported).

### Role-Based Access Control (RBAC)

| Capability | `read` | `write` | `admin` |
| :--- | :---: | :---: | :---: |
| Query tools (`query_graph`, `get_node`, `get_neighbors`, `get_community`, `god_nodes`, `graph_stats`, `shortest_path`, `affected_nodes`, `get_graph_report`) | Yes | Yes | Yes |
| Multi-repo read tools (`list_repos`, `list_branches`, `compare_branches`) | Yes | Yes | Yes |
| MCP resources (`graphify://repos`, `report`, `stats`) | Yes | Yes | Yes |
| `GET /api/v1/status` & `GET /api/v1/graphs/{repo}/{branch}/report` | Yes | Yes | Yes |
| `sync_branch` MCP tool & `POST /api/v1/repos/{repo}/sync` | — | Yes | Yes |
| `POST` / `DELETE /api/v1/graphs/{repo}/{branch}` | — | Yes | Yes |
| Manage tokens (`/api/v1/tokens*`) & Web UI admin | — | — | Yes |

### Additional Controls

- **Repo ACL (`allowed_repos`):** Restrict a token to specific repositories (e.g., `["my-app", "shared-lib"]`) or `["*"]` for all repositories.
- **Expiration (`expires_at`):** Set ISO-8601 expiry timestamps for contractors or temporary CI tokens.
- **Instant Revoke & Rotate:** Revoke compromised laptops immediately or rotate secrets in-place via `POST /api/v1/tokens/{id}/rotate`.
- **Usage Audit:** Debounced SQLite tracking records `last_used_at`, `last_ip`, `last_user_agent`, and `use_count` without causing write contention.

---

## 9. Production VPS Deployment & Environment Reference

The provided `Dockerfile`, `docker-compose.yml`, and `Caddyfile` follow production hardening defaults:

- Non-root container user `graphify` (`UID 1000` / `GID 1000`) owning `/app` and `/data`.
- Read-only mounts for `repos.yaml` and `./ssh` deploy keys.
- `graphify-mcp` runs strictly on the internal Docker bridge network; **Caddy 2** is the only exposed container (`80/tcp`, `443/tcp`, `443/udp` HTTP/3).
- Automatic TLS certificates via Let's Encrypt, `request_body { max_size 60MB }`, `flush_interval -1` for SSE streaming, and strict security headers (`HSTS`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`).

### REST API Endpoints Summary

| Endpoint | Methods | Purpose |
| :--- | :--- | :--- |
| `/health` | `GET` | Unauthenticated liveness check |
| `/ui` | `GET` | Web UI Dashboard |
| `/mcp`, `/mcp/r/{repo}`, `/mcp/r/{repo}/b/{branch}` | `GET`, `POST`, `DELETE` | Streamable HTTP MCP transport |
| `/webhooks/github` | `POST` | GitHub webhook receiver (`X-Hub-Signature-256`) |
| `/webhooks/gitlab` | `POST` | GitLab webhook receiver (`X-Gitlab-Token`) |
| `/api/v1/auth/login`, `/api/v1/auth/logout`, `/api/v1/auth/me` | `POST` / `GET` | Web UI session authentication |
| `/api/v1/status` | `GET` | Server, cache, and branch status summary |
| `/api/v1/repos/{repo}/sync` | `POST` | Trigger git sync & rebuild |
| `/api/v1/graphs/{repo}/{branch}` | `POST`, `DELETE` | Upload or delete a branch graph |
| `/api/v1/graphs/{repo}/{branch}/report` | `GET` | Download `GRAPH_REPORT.md` |
| `/api/v1/tokens` | `GET`, `POST` | List or create auth tokens |
| `/api/v1/tokens/{id}` | `PATCH`, `DELETE` | Update or delete a token |
| `/api/v1/tokens/{id}/rotate` | `POST` | Rotate a token's secret |
| `/api/v1/tokens/{id}/revoke` | `POST` | Immediately revoke a token |

### Environment Variables Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `GRAPHIFY_DOMAIN` | `localhost` | Public hostname served by Caddy Auto-HTTPS |
| `GRAPHIFY_ALLOWED_HOSTS` | *(derived)* | Extra comma-separated `Host` allowlist (`*` disables check behind trusted proxy) |
| `GRAPHIFY_ADMIN_KEY` | *(required)* | Bootstrap super-admin key for `/ui` and token management |
| `WEBHOOK_SECRET` | *(empty)* | Shared secret for GitHub HMAC-SHA256 & GitLab token verification |
| `GITHUB_TOKEN` | *(empty)* | GitHub PAT referenced by `auth_env: GITHUB_TOKEN` in `repos.yaml` |
| `GITLAB_TOKEN` | *(empty)* | GitLab token referenced by `auth_env: GITLAB_TOKEN` in `repos.yaml` |
| `GEMINI_API_KEY` | *(empty)* | Gemini API key for repos with `semantic: true` |
| `GRAPHIFY_GEMINI_MODEL` | *(default)* | Optional Gemini model override (e.g., `gemini-3-flash-preview`) |
| `GRAPHIFY_HOST` | `0.0.0.0` | Server bind address |
| `GRAPHIFY_PORT` | `8080` | Server listen port |
| `DATA_DIR` | `/data` (Docker) / `./data` | Persistent storage root (`state.db`, `bare/`, `worktrees/`, `graphs/`) |
| `REPOS_CONFIG` | `/config/repos.yaml` / `./repos.yaml` | Path to repository definitions YAML |
| `DEFAULT_REPO` | *(from YAML)* | Optional default repository override |
| `POLL_INTERVAL_SECONDS` | `300` | Background git polling interval in seconds |
| `BRANCH_TTL_DAYS` | `14` | Default retention days for inactive non-default branches |
| `MAX_CONCURRENT_BUILDS` | `2` | Maximum parallel graph builds |
| `BUILD_TIMEOUT_SECONDS` | `300` | Timeout per branch build in seconds |
| `MAX_CACHED_GRAPHS` | `12` | Max NetworkX graphs kept warm in LRU memory cache |
| `MAX_UPLOAD_MB` | `50` | Maximum allowed graph upload size in MB |
| `SESSION_TTL_SECONDS` | `43200` | Web UI cookie session lifetime in seconds |
| `COOKIE_SECURE` | *(auto)* | Force `Secure` cookie flag (`true`/`false`); auto-disabled on localhost |

For step-by-step installation, see **[VPS Deployment Guide](DEPLOY_VPS.md)**.
