# graphify-remote-mcp

**Ngôn ngữ / Language:** [English](README.md) | **Tiếng Việt**

[![CI](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/ci.yml)
[![Docker Multi-Arch](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/DNCTrung/graphify-remote-mcp/actions/workflows/docker-publish.yml)
[![Platforms](https://img.shields.io/badge/Docker-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white)](https://github.com/DNCTrung/graphify-remote-mcp/pkgs/container/graphify-remote-mcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP Streamable HTTP](https://img.shields.io/badge/MCP-2025--03--26%20Streamable%20HTTP-6E56CF)](https://modelcontextprotocol.io/)
[![Docker + Caddy 2](https://img.shields.io/badge/Deploy-Docker%20%2B%20Caddy%20Auto--HTTPS-00ADD8?logo=docker&logoColor=white)](docs/DEPLOY_VPS.md)

Máy chủ **[Graphify](https://github.com/safishamsi/graphify) MCP tập trung, hỗ trợ đa repository và đa branch** qua giao thức **Streamable HTTP (`2025-03-26`)**. Triển khai đồ thị tri thức mã nguồn (knowledge graph) một lần trên VPS với Caddy Auto-HTTPS, tự động đồng bộ mọi nhánh qua Git webhook và `git worktree`, rồi kết nối **Antigravity, Claude Code, Cursor, VS Code** hoặc bất kỳ MCP client nào bằng token riêng theo từng thiết bị.

> Không cần tự build `graphify-out/` trên từng máy dev hay chạy các tiến trình stdio nặng nề. Một server duy nhất cho mọi repo, mọi branch, tích hợp sẵn RBAC và Web UI.

---

## Tính năng nổi bật

- **Streamable HTTP MCP Server tập trung** — 13 MCP tools + 3 MCP resources phục vụ qua `/mcp`, `/mcp/r/{repo}` và `/mcp/r/{repo}/b/{branch}` hỗ trợ SSE streaming.
- **Quản lý đa Repo & đa Branch** — Dùng bare git clone, `git worktree` nhẹ, kế thừa (seed) graph từ nhánh gốc, slug không đụng độ, LRU cache tự hot-reload và tự động dọn dẹp (auto-prune) theo TTL.
- **Phân giải ngữ cảnh 3 tầng & Fallback an toàn** — Tự xác định `repo`/`branch` từ tham số tool, URL/query/header hoặc cấu hình mặc định; hiển thị banner fallback rõ ràng khi nhánh mới tạo đang được index.
- **Đồng bộ Git tự động** — Xác thực chữ ký webhook GitHub (`X-Hub-Signature-256`) và GitLab (`X-Gitlab-Token`), bộ poller chạy nền (`POLL_INTERVAL_SECONDS`), và tool/API `sync_branch` theo yêu cầu.
- **Upload API & CLI dự phòng** — Đẩy trực tiếp graph của code local chưa push lên server bằng `graphify-remote upload` hoặc `POST /api/v1/graphs/{repo}/{branch}`.
- **AST miễn phí + tùy chọn Gemini Semantic** — Mặc định trích xuất bằng AST (Tree-sitter) không tốn chi phí; bật theo từng repo (`semantic: true`) để làm giàu tài liệu/markdown bằng Gemini.
- **Web UI Dashboard tích hợp (`/ui`)** — Tổng quan realtime, trạng thái repo & branch, đồng bộ một chạm, xem `GRAPH_REPORT.md`, quản lý vòng đời token và copy nhanh cấu hình kết nối IDE.
- **Auth Token & RBAC theo từng người/thiết bị** — Token dạng `gmcp_<8hex>_<32random>` băm SHA-256 trong SQLite (WAL), phân quyền `read` / `write` / `admin`, ACL theo repo (`allowed_repos`), hạn sử dụng, thu hồi tức thì, rotate và audit lượt dùng.
- **Sẵn sàng cho Production VPS** — Docker container chạy non-root, mạng nội bộ tách biệt, Caddy 2 Auto-HTTPS (HTTP/3, `flush_interval -1`, giới hạn upload 60 MB, security headers).

> Tài liệu chi tiết: **[Hướng dẫn tính năng (VI)](docs/FEATURES.vi.md)** | **[Features Guide (EN)](docs/FEATURES.en.md)**

---

## Kiến trúc tổng quan

```mermaid
flowchart LR
    subgraph Clients["Máy Dev & Hệ thống CI"]
        IDE["IDE / AI Agents<br/>(Antigravity, Claude Code, Cursor, VS Code)"]
        CLI["graphify-remote CLI<br/>(upload code chưa push)"]
        Browser["Trình duyệt Web<br/>(/ui Dashboard)"]
        Git["GitHub / GitLab<br/>(webhook push & delete)"]
    end

    subgraph VPS["Production VPS (Docker Compose)"]
        Caddy["Caddy 2 Reverse Proxy<br/>Auto-HTTPS (80/443/UDP)<br/>flush_interval -1"]

        subgraph App["Container graphify-mcp (Python 3.12, non-root)"]
            Auth["Auth & RBAC Middleware<br/>Token SHA-256 + Session Cookie"]
            MCP["Streamable HTTP MCP<br/>13 Tools + 3 Resources"]
            API["REST API & Web UI<br/>/api/v1/* & /ui"]
            WH["Webhook & Poller Engine<br/>HMAC-SHA256 / GitLab Token"]
            Builder["Graph Builder<br/>AST + Tùy chọn Gemini"]
            Cache["LRU Cache an toàn đa luồng<br/>Hot-Reload theo mtime+size"]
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

## Khởi chạy nhanh (Docker Compose)

```bash
git clone https://github.com/DNCTrung/graphify-remote-mcp.git
cd graphify-remote-mcp

# 1. Tạo file cấu hình môi trường & repository
cp .env.example .env
cp repos.example.yaml repos.yaml
mkdir -p data ssh && chmod 700 ssh
chown -R 1000:1000 data ssh

# 2. Sinh secret mạnh cho file .env
python3 -c "import secrets; print('GRAPHIFY_ADMIN_KEY=gmcp_admin_' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('WEBHOOK_SECRET=' + secrets.token_hex(32))"

# 3. Chỉnh sửa .env (điền GRAPHIFY_DOMAIN, GRAPHIFY_ADMIN_KEY, WEBHOOK_SECRET, GITHUB_TOKEN/GITLAB_TOKEN)
#    và chỉnh sửa repos.yaml với danh sách repository của bạn

# 4. Khởi động dịch vụ
docker compose up -d --build
```

Kiểm tra trạng thái hoạt động:

```bash
curl -fsS https://graphify.example.com/health
```

Mở `https://graphify.example.com/ui`, đăng nhập bằng `GRAPHIFY_ADMIN_KEY`, và tạo token đầu tiên cho thiết bị của bạn!

---

## Kết nối MCP Client

Hầu hết IDE hỗ trợ kết nối trực tiếp tới Streamable HTTP MCP bằng Bearer token. Bạn có thể giới hạn repo và branch ngay trên URL:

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

Hoặc sinh nhanh đoạn cấu hình bằng CLI:

```bash
graphify-remote client-config --client cursor
graphify-remote client-config --client claude
graphify-remote client-config --client antigravity
graphify-remote client-config --client vscode
```

Xem chi tiết tại **[Hướng dẫn cài đặt Client](docs/CLIENT_SETUP.md)**.

---

## Danh sách 13 MCP Tools & 3 Resources

| Nhóm | Tool / Resource | Quyền tối thiểu | Chức năng |
| :--- | :--- | :--- | :--- |
| **Truy vấn cốt lõi** | `query_graph` | `read` | Tìm kiếm/duyệt node và quan hệ trong graph (tùy chọn `repo`, `branch`) |
| | `get_node` | `read` | Xem thông tin chi tiết của một node cụ thể |
| | `get_neighbors` | `read` | Liệt kê các node liên kết vào/ra quanh một node |
| | `get_community` | `read` | Kiểm tra thành viên và tóm tắt của một community |
| | `god_nodes` | `read` | Trả về các node trung tâm có bậc kết nối cao nhất |
| | `graph_stats` | `read` | Thống kê số lượng node, edge, community và metadata |
| | `shortest_path` | `read` | Tìm đường đi ngắn nhất giữa hai node |
| | `affected_nodes` | `read` | Phân tích ảnh hưởng: các node bị tác động khi thay đổi |
| | `get_graph_report` | `read` | Đọc báo cáo `GRAPH_REPORT.md` của branch |
| **Đa Repo / Branch** | `list_repos` | `read` | Liệt kê các repo token được phép truy cập |
| | `list_branches` | `read` | Liệt kê các branch đã index, trạng thái, commit SHA và số lượng node/edge |
| | `compare_branches` | `read` | So sánh khác biệt giữa hai branch |
| | `sync_branch` | `write` | Kích hoạt fetch git & rebuild graph ngay cho một branch |
| **MCP Resources** | `graphify://repos` | `read` | Danh mục repository dạng JSON |
| | `graphify://{repo}/{branch}/report` | `read` | Toàn bộ nội dung `GRAPH_REPORT.md` |
| | `graphify://{repo}/{branch}/stats` | `read` | Thống kê graph của branch |

---

## Docker Image đa kiến trúc (`amd64` + `arm64`) dựng sẵn

Mỗi khi push lên `main` hoặc gắn SemVer tag (`vX.Y.Z`), GitHub Actions tự động build **native** cả `linux/amd64` và `linux/arm64` (tương thích VPS x86_64, Oracle Cloud Ampere, AWS Graviton, Hetzner CAX, Raspberry Pi 4/5, Apple Silicon):

```bash
# Bản mới nhất
docker pull ghcr.io/dnctrung/graphify-remote-mcp:latest

# Cố định theo version
docker pull ghcr.io/dnctrung/graphify-remote-mcp:0.1.0
```

Để phát hành version mới lên GHCR (và tùy chọn Docker Hub / Custom Registry nếu đã cấu hình secrets), tạo và đẩy SemVer tag:

```bash
git tag -a v0.2.0 -m "Release v0.2.0"
git push origin v0.2.0
```

Xem **[Hướng dẫn triển khai VPS](docs/DEPLOY_VPS.md)** để biết cách cấu hình Docker Hub & Custom Registry secrets.

---

## Tài liệu

| Tài liệu | Mô tả |
| :--- | :--- |
| **[README.md](README.md)** | Tổng quan tiếng Anh (English landing page) |
| **[docs/FEATURES.vi.md](docs/FEATURES.vi.md)** | Hướng dẫn chi tiết từng tính năng (Tiếng Việt) |
| **[docs/FEATURES.en.md](docs/FEATURES.en.md)** | Hướng dẫn chi tiết từng tính năng (English) |
| **[docs/DEPLOY_VPS.md](docs/DEPLOY_VPS.md)** | Triển khai VPS Ubuntu/Debian: DNS, Docker, firewall, SSH keys, webhook, backup & nâng cấp |
| **[docs/CLIENT_SETUP.vi.md](docs/CLIENT_SETUP.vi.md)** | Hướng dẫn kết nối 13 công cụ & nền tảng (Antigravity, Cursor, VS Code, Claude Code/Desktop, Codex, Gemini CLI, Windsurf, OpenCode, Cline/Roo/Kilo, Zed, JetBrains, CI/CD) + CLI |
| **[docs/CLIENT_SETUP.md](docs/CLIENT_SETUP.md)** | Hướng dẫn kết nối đa công cụ (English) |

---

## Công nghệ sử dụng

- **Runtime:** Python 3.12 (gói tương thích `>=3.11`)
- **Graph Engine:** [`graphifyy[mcp]>=0.9.57`](https://pypi.org/project/graphifyy/) + tùy chọn `graphifyy[gemini]>=0.9.57` (extra `[semantic]`)
- **Web & Transport:** Starlette, Uvicorn, Streamable HTTP MCP (`2025-03-26`)
- **State & Storage:** SQLite (chế độ WAL), bare Git repo, `git worktree`
- **Triển khai:** Docker, Docker Compose, Caddy 2 (Auto-HTTPS & HTTP/3)

---

## Phát triển cục bộ

```bash
uv sync --extra semantic --extra dev
uv run graphify-mcp-server
```

Chạy kiểm tra:

```bash
uv run pytest
uv run ruff check src tests
```

---

## Giấy phép

Phát hành theo [Giấy phép MIT](LICENSE).
