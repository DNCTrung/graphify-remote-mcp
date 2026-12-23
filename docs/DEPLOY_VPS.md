# VPS Deployment Guide (Ubuntu / Debian)

[Back to README](../README.md) · [Features (EN)](FEATURES.en.md) · [Features (VI)](FEATURES.vi.md)

This guide walks through deploying **`graphify-remote-mcp`** on a fresh Ubuntu 22.04/24.04 or Debian 12 VPS using **Docker Compose** and **Caddy 2 Auto-HTTPS**.

---

## Prerequisites

- A VPS with at least **2 vCPU, 2–4 GB RAM, 20+ GB disk** (adjust upward for large monorepos or higher `MAX_CACHED_GRAPHS`).
- A domain or subdomain (e.g., `graphify.example.com`) that you control.
- SSH access as a sudo-capable user.

---

## 1. Point DNS to Your VPS

Create an **A record** (and optional **AAAA record** for IPv6) at your DNS provider:

| Type | Name | Value | TTL |
| :--- | :--- | :--- | :--- |
| `A` | `graphify` | `<YOUR_VPS_PUBLIC_IP>` | `300` |

Verify DNS propagation before starting Caddy so Let's Encrypt issuance succeeds on the first try:

```bash
dig +short graphify.example.com
```

---

## 2. Configure Firewall (UFW)

Allow only SSH (`22`), HTTP (`80`), and HTTPS (`443` TCP + UDP for HTTP/3). Port `8080` stays private inside Docker.

```bash
sudo apt-get update
sudo apt-get install -y ufw git curl

sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
sudo ufw status
```

---

## 3. Install Docker Engine & Compose Plugin

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

docker --version
docker compose version
```

---

## 4. Clone the Repository & Prepare Volumes

```bash
sudo mkdir -p /opt/graphify-remote-mcp
sudo chown "$USER:$USER" /opt/graphify-remote-mcp
git clone https://github.com/DNCTrung/graphify-remote-mcp.git /opt/graphify-remote-mcp
cd /opt/graphify-remote-mcp

# Copy templates
cp .env.example .env
cp repos.example.yaml repos.yaml

# Create persistent directories and match container UID/GID 1000 (`graphify`)
mkdir -p data ssh
chmod 700 ssh
sudo chown -R 1000:1000 data ssh
```

> **Important:** Make sure `repos.yaml` exists as a **file** before running `docker compose up`, otherwise Docker creates an empty directory at `/config/repos.yaml`.

---

## 5. Generate Secrets & Edit `.env`

Generate strong random keys for `GRAPHIFY_ADMIN_KEY` and `WEBHOOK_SECRET`:

```bash
python3 -c "import secrets; print('GRAPHIFY_ADMIN_KEY=gmcp_admin_' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('WEBHOOK_SECRET=' + secrets.token_hex(32))"
```

Open `.env` (`nano .env`) and configure:

- `GRAPHIFY_DOMAIN=graphify.example.com`
- `GRAPHIFY_ADMIN_KEY=<generated admin key>`
- `WEBHOOK_SECRET=<generated webhook secret>`
- `GITHUB_TOKEN=<PAT with repo read access>` (and/or `GITLAB_TOKEN`) if using HTTPS cloning
- `GEMINI_API_KEY=<key>` (optional, only if any repo enables `semantic: true`)
- Optional tuning: `POLL_INTERVAL_SECONDS`, `BRANCH_TTL_DAYS`, `MAX_CONCURRENT_BUILDS`, `BUILD_TIMEOUT_SECONDS`, `MAX_CACHED_GRAPHS`, `MAX_UPLOAD_MB`, `SESSION_TTL_SECONDS`.

Lock down permissions on `.env`:

```bash
chmod 600 .env
```

---

## 6. Configure Repositories (`repos.yaml`)

Edit `repos.yaml` to declare your repositories. **Never put tokens or private keys directly in `repos.yaml`** — reference env var names via `auth_env` or deploy keys via `ssh_key_path`.

```yaml
default_repo: my-app

repos:
  my-app:
    url: https://github.com/your-org/my-app.git
    default_branch: main
    auth_env: GITHUB_TOKEN
    auth_username: x-access-token
    branch_patterns:
      - main
      - develop
      - "feat/*"
      - "fix/*"
    semantic: false
    exclude:
      - "dist/**"
      - "node_modules/**"
      - "vendor/**"
    ttl_days: 14

  internal-api:
    url: git@gitlab.com:your-org/internal-api.git
    default_branch: main
    ssh_key_path: /home/graphify/.ssh/id_ed25519
    branch_patterns:
      - main
      - "release/*"
      - "feat/*"
    semantic: true
    ttl_days: 21
```

### Optional: SSH Deploy Keys (Read-Only)

If you clone private repos over SSH instead of HTTPS PATs:

```bash
# Generate a dedicated ed25519 deploy key
ssh-keygen -t ed25519 -N "" -C "graphify-mcp-vps" -f ./ssh/id_ed25519

# Pre-populate known_hosts so non-interactive git never prompts
ssh-keyscan -t ed25519 github.com gitlab.com >> ./ssh/known_hosts

# Set strict permissions matching container UID/GID 1000
chmod 600 ./ssh/id_ed25519
chmod 644 ./ssh/id_ed25519.pub ./ssh/known_hosts
sudo chown -R 1000:1000 ./ssh
```

Add the contents of `./ssh/id_ed25519.pub` as a **read-only Deploy Key** in your GitHub or GitLab repository settings.

---

## 7. Build & Launch

```bash
docker compose up -d --build
```

Check container status, logs, and health:

```bash
docker compose ps
docker compose logs -f --tail=50
curl -fsS https://graphify.example.com/health
```

Once healthy:
1. Open `https://graphify.example.com/ui`.
2. Sign in using `GRAPHIFY_ADMIN_KEY`.
3. Create per-user / per-device tokens under **Auth Tokens**.

---

## 8. Configure Git Webhooks

### GitHub

In your repository: **Settings → Webhooks → Add webhook**

- **Payload URL:** `https://graphify.example.com/webhooks/github`
- **Content type:** `application/json`
- **Secret:** exact value of `WEBHOOK_SECRET` from `.env`
- **Events:** select **Just the push event** (covers branch pushes and deletions)
- **Active:** checked

### GitLab

In your repository: **Settings → Webhooks → Add new webhook**

- **URL:** `https://graphify.example.com/webhooks/gitlab`
- **Secret token:** exact value of `WEBHOOK_SECRET` from `.env`
- **Trigger:** **Push events**
- **SSL verification:** enabled

Test by pushing a commit to a matching branch, then check the Web UI **Repositories & Branches** tab or `docker compose logs -f graphify-mcp`.

---

## 9. Backups

All persistent state lives in `./data`:
- `data/state.db` — SQLite WAL registry (branches & SHA-256 hashed tokens)
- `data/graphs/` — Generated/uploaded `graph.json` and `GRAPH_REPORT.md`
- `data/bare/` & `data/worktrees/` — Can be re-cloned from Git anytime

Recommended backup command (uses SQLite online backup to avoid partial WAL reads):

```bash
mkdir -p ~/backups
docker exec graphify-mcp python -c "
import sqlite3
src = sqlite3.connect('/data/state.db')
dst = sqlite3.connect('/data/state.db.bak')
src.backup(dst)
dst.close()
src.close()
"
tar -czf ~/backups/graphify-$(date +%F).tar.gz \
  .env repos.yaml data/state.db.bak data/graphs
rm -f data/state.db.bak
```

> Store backups encrypted off-server because `.env` contains `GRAPHIFY_ADMIN_KEY`, `WEBHOOK_SECRET`, and Git tokens.

---

## 10. Updating & Prebuilt Multi-Arch Images (`amd64` + `arm64`)

### Option A: Pull Prebuilt Multi-Arch Image (Recommended — x86_64 & ARM64)

Published images support both **`linux/amd64`** (standard x86_64 VPS) and **`linux/arm64`** (Oracle Cloud Ampere, AWS Graviton, Hetzner CAX, Raspberry Pi 4/5, Apple Silicon):

In `docker-compose.yml`, replace `build: .` with:

```yaml
image: ghcr.io/dnctrung/graphify-remote-mcp:latest
# Or pin a SemVer release:
# image: ghcr.io/dnctrung/graphify-remote-mcp:0.1.0
```

Then update with:

```bash
cd /opt/graphify-remote-mcp
docker compose pull
docker compose up -d
docker image prune -f
```

### Option B: Build Locally from Source

```bash
cd /opt/graphify-remote-mcp
git pull --ff-only
docker compose build --pull
docker compose up -d
docker image prune -f
```

Verify everything came back cleanly:

```bash
docker compose ps
curl -fsS https://graphify.example.com/health
```

---

## 11. Publishing Versioned Images to Docker Registries (GitHub Actions)

`.github/workflows/docker-publish.yml` builds native `linux/amd64` and `linux/arm64` images, smoke-tests each container, and merges them into a single multi-arch OCI manifest.

- **Tagging rules:**
  - `v1.2.3` → `1.2.3`, `1.2`, `1`, `v1.2.3`, `latest`, `sha-<7>`
  - `v1.2.3-rc.1` (pre-release) → `1.2.3-rc.1`, `v1.2.3-rc.1`, `sha-<7>` (does **not** move `latest`)
  - Push to `main` → `main`, `latest`, `sha-<7>`
  - Manual **Run workflow** (`workflow_dispatch`) → optional custom `version` + `tag_latest` toggle
- **Registries (auto-enabled when configured; GHCR is always enabled via `GITHUB_TOKEN`):**

| Registry | Type | Name | Required | Example |
| :--- | :--- | :--- | :--- | :--- |
| **GHCR** | Automatic | `GITHUB_TOKEN` (`packages: write`) | Built-in | `ghcr.io/dnctrung/graphify-remote-mcp:0.1.0` |
| **Docker Hub** | Secret | `DOCKERHUB_USERNAME` | Optional | `youruser` |
| | Secret | `DOCKERHUB_TOKEN` | Optional | Read/Write PAT |
| | Variable | `DOCKERHUB_REPO` | Optional | `graphify-remote-mcp` |
| **Custom Registry** | Variable | `CUSTOM_REGISTRY` | Optional | `registry.example.com` |
| | Variable | `CUSTOM_REGISTRY_IMAGE` | Optional | `team/graphify-remote-mcp` |
| | Secret | `CUSTOM_REGISTRY_USERNAME` | Optional | `ci-bot` |
| | Secret | `CUSTOM_REGISTRY_PASSWORD` | Optional | Registry token/password |

---

## Troubleshooting

- **Caddy fails to obtain TLS certificate:** Confirm DNS `A` record points to the VPS, ports `80/443` are open in both UFW and your cloud provider's security group, and inspect `docker compose logs caddy`.
- **Permission denied writing `/data`:** Run `sudo chown -R 1000:1000 ./data ./ssh` and `docker compose restart graphify-mcp`.
- **`repos.yaml` mounted as a directory:** Stop the stack, `rm -rf repos.yaml`, copy `repos.example.yaml` to `repos.yaml`, and start again.
- **SSE / MCP connection hangs:** Verify Caddy uses `flush_interval -1` in `Caddyfile` (no extra proxy buffering in front of Caddy).
- **403 / Invalid Host header:** Ensure `GRAPHIFY_DOMAIN` matches the hostname your clients call, or add extra hostnames to `GRAPHIFY_ALLOWED_HOSTS`.
