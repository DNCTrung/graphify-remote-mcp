# Hướng dẫn tính năng chi tiết

**Ngôn ngữ / Language:** [English](FEATURES.en.md) | **Tiếng Việt** · [Quay lại README](../README.vi.md)

Tài liệu này mô tả chi tiết từng tính năng của **`graphify-remote-mcp`**.

---

## Mục lục

1. [Streamable HTTP MCP Server tập trung](#1-streamable-http-mcp-server-tập-trung)
2. [Quản lý đa Repo & đa Branch](#2-quản-lý-đa-repo--đa-branch)
3. [Phân giải ngữ cảnh 3 tầng & Fallback an toàn](#3-phân-giải-ngữ-cảnh-3-tầng--fallback-an-toàn)
4. [Đồng bộ Git tự động](#4-đồng-bộ-git-tự-động)
5. [Upload API dự phòng & CLI `graphify-remote`](#5-upload-api-dự-phòng--cli-graphify-remote)
6. [AST miễn phí + tùy chọn Gemini Semantic](#6-ast-miễn-phí--tùy-chọn-gemini-semantic)
7. [Web UI Dashboard (`/ui`)](#7-web-ui-dashboard-ui)
8. [Auth Token & RBAC theo từng người/thiết bị](#8-auth-token--rbac-theo-từng-ngườithiết-bị)
9. [Triển khai VPS Production & Bảng biến môi trường](#9-triển-khai-vps-production--bảng-biến-môi-trường)

---

## 1. Streamable HTTP MCP Server tập trung

`graphify-remote-mcp` cung cấp toàn bộ bộ công cụ Graphify thông qua giao thức **MCP Streamable HTTP (`2025-03-26`)**, xây dựng trên **Starlette** và **Uvicorn**.

- **Các endpoint MCP:**
  - `/mcp` — Xác định ngữ cảnh qua tham số tool, query string, header hoặc mặc định của server.
  - `/mcp/r/{repo}` — Gắn sẵn kết nối vào một repository cụ thể.
  - `/mcp/r/{repo}/b/{branch}` — Gắn sẵn kết nối vào một repository và branch cụ thể.
- **SSE không buffer:** Cấu hình Caddy `flush_interval -1` đảm bảo luồng phản hồi Streamable HTTP được đẩy về client ngay lập tức.
- **Chống DNS-rebinding:** Kiểm soát bằng `GRAPHIFY_DOMAIN` và `GRAPHIFY_ALLOWED_HOSTS`. Chỉ đặt `GRAPHIFY_ALLOWED_HOSTS=*` khi đứng sau reverse proxy đáng tin cậy.

### 13 MCP Tools

**Nhóm truy vấn cốt lõi (9 tools — đều chấp nhận tham số tùy chọn `repo` và `branch`):**

| Tool | Mô tả | Quyền tối thiểu |
| :--- | :--- | :--- |
| `query_graph` | Truy vấn node, symbol, khái niệm và liên kết trong graph | `read` |
| `get_node` | Lấy thông tin chi tiết của một node | `read` |
| `get_neighbors` | Xem các node liên kết vào/ra xung quanh một node | `read` |
| `get_community` | Lấy danh sách thành viên và tóm tắt của một community | `read` |
| `god_nodes` | Trả về các node trung tâm có bậc kết nối cao nhất | `read` |
| `graph_stats` | Thống kê số lượng node, edge, community và thông tin build | `read` |
| `shortest_path` | Tìm đường đi ngắn nhất giữa hai node | `read` |
| `affected_nodes` | Phân tích tầm ảnh hưởng khi thay đổi một node | `read` |
| `get_graph_report` | Trả về báo cáo kiến trúc `GRAPH_REPORT.md` | `read` |

**Nhóm đa Repo & đa Branch (4 tools):**

| Tool | Mô tả | Quyền tối thiểu |
| :--- | :--- | :--- |
| `list_repos` | Liệt kê các repo token được phép truy cập | `read` |
| `list_branches` | Liệt kê các branch đã index kèm trạng thái (`pending`/`building`/`ready`/`error`), commit SHA, mode và số liệu | `read` |
| `compare_branches` | So sánh khác biệt cấu trúc (node, edge, community) giữa hai branch | `read` |
| `sync_branch` | Kích hoạt fetch git & rebuild graph ngay lập tức cho một branch | `write` |

### 3 MCP Resources

| Mẫu URI | Mô tả |
| :--- | :--- |
| `graphify://repos` | Danh sách repository mà token hiện tại được phép xem |
| `graphify://{repo}/{branch}/report` | Nội dung `GRAPH_REPORT.md` của repo và branch đó |
| `graphify://{repo}/{branch}/stats` | Thống kê graph và metadata của branch |

---

## 2. Quản lý đa Repo & đa Branch

Thay vì clone toàn bộ repository lặp lại cho từng branch, `graphify-remote-mcp` dùng mô hình **Bare Repo + Git Worktree** tiết kiệm dung lượng dưới `DATA_DIR` (mặc định `/data`):

```text
/data/
├── state.db                          # SQLite (WAL): trạng thái branch & token đã băm
├── bare/
│   └── <repo>.git/                   # Bare git clone dùng chung (mọi refs & objects)
├── worktrees/
│   └── <repo>/<branch_slug>/         # Checkout nhẹ cho từng branch đang hoạt động
└── graphs/
    └── <repo>/<branch_slug>/
        └── graphify-out/
            ├── graph.json            # Knowledge graph tương thích NetworkX
            └── GRAPH_REPORT.md       # Báo cáo cho người & AI agent
```

- **Slug tất định, không đụng độ:** Các tên nhánh như `feat/auth-v2` và `feat-auth-v2` không bao giờ ghi đè nhau nhờ hậu tố 10 ký tự SHA-256 (`<safe_prefix>__<10hex>`). Mọi tên repo và branch đều được kiểm tra nghiêm ngặt chống path traversal và ký tự git ref không hợp lệ.
- **Kế thừa nhánh gốc (Base-Branch Seeding):** Khi index nhánh tính năng mới, hệ thống có thể seed từ graph của nhánh mặc định để tăng tốc xử lý gia tăng.
- **LRU Cache an toàn đa luồng:** Giữ tối đa `MAX_CACHED_GRAPHS` (mặc định `12`) graph NetworkX trên RAM. Mỗi lần đọc sẽ kiểm tra `(st_mtime_ns, st_size)` để tự động hot-reload khi có graph mới build hoặc mới upload mà không cần restart server.
- **Giới hạn tài nguyên build:** Điều tiết bởi `MAX_CONCURRENT_BUILDS` (mặc định `2`) và `BUILD_TIMEOUT_SECONDS` (mặc định `300`) để tránh một monorepo lớn làm nghẽn VPS.
- **Tự động dọn dẹp theo TTL:** Các nhánh phụ không hoạt động quá `BRANCH_TTL_DAYS` (mặc định `14`, hoặc `ttl_days` riêng từng repo trong `repos.yaml`) sẽ tự động bị xóa worktree và graph. Nhánh mặc định luôn được giữ lại.

---

## 3. Phân giải ngữ cảnh 3 tầng & Fallback an toàn

Mỗi lời gọi MCP tool xác định cặp `(repo, branch)` theo thứ tự ưu tiên **3 tầng** rõ ràng:

```mermaid
flowchart TD
    T1["1. Tham số Tool<br/>(repo, branch)"] -->|"không truyền"| T2["2. Ngữ cảnh kết nối<br/>(/mcp/r/{repo}/b/{branch},<br/>?repo=...&branch=...,<br/>X-Graphify-Repo / X-Graphify-Branch)"]
    T2 -->|"không truyền"| T3["3. Mặc định server<br/>(DEFAULT_REPO / default_repo trong YAML<br/>& default_branch của repo)"]
    T3 --> Check{"Graph của branch<br/>đã sẵn sàng?"}
    Check -->|"Có"| Serve["Truy vấn graph yêu cầu"]
    Check -->|"Chưa (pending/building/thiếu)"| Fallback["Fallback an toàn về default_branch<br/>+ chèn banner cảnh báo"]
```

- **Tường minh luôn thắng:** Truyền `repo`/`branch` trực tiếp trong tool sẽ ghi đè URL, query string hoặc header — rất tiện khi cần đối chiếu chéo giữa hai nhánh.
- **Cấu hình workspace gọn nhẹ:** Mỗi workspace có thể trỏ thẳng tới `/mcp/r/my-app/b/feat/new-ui` để AI agent luôn hỏi đúng branch mà không phải lặp lại tham số.
- **Banner fallback an toàn:** Nếu bạn kết nối tới một branch mới tạo đang được index (hoặc chưa từng push), server sẽ tự động fallback về `default_branch` của repo và kèm một banner ghi rõ nhánh thực tế được truy vấn cùng trạng thái của nhánh yêu cầu.

---

## 4. Đồng bộ Git tự động

Giữ graph luôn khớp với mã nguồn qua 3 cơ chế bổ trợ:

1. **GitHub Webhook (`POST /webhooks/github`)**
   - Xác thực chữ ký HMAC-SHA256 trong header `X-Hub-Signature-256` bằng `WEBHOOK_SECRET`.
   - Xử lý sự kiện `push` (build các nhánh khớp `branch_patterns` trong `repos.yaml`) và sự kiện xóa nhánh (dọn worktree, graph và bản ghi DB).
2. **GitLab Webhook (`POST /webhooks/gitlab`)**
   - Xác thực token trong header `X-Gitlab-Token` bằng `WEBHOOK_SECRET`.
   - Xử lý sự kiện push và xóa nhánh (`after == 0000...`).
3. **Background Poller & Đồng bộ thủ công**
   - Tự động quét lại repository định kỳ mỗi `POLL_INTERVAL_SECONDS` (mặc định `300` giây) để bù khi webhook bị lỡ hoặc repo nằm sau firewall.
   - Kích hoạt build lại bất cứ lúc nào qua tool `sync_branch`, API `POST /api/v1/repos/{repo}/sync`, CLI `graphify-remote sync`, hoặc nút **Sync** trong Web UI.

Mẫu lọc branch trong `repos.yaml`:

```yaml
branch_patterns:
  - main
  - develop
  - "feat/*"
  - "fix/*"
```

---

## 5. Upload API dự phòng & CLI `graphify-remote`

Khi bạn đang làm việc với code local chưa commit hoặc nhánh chưa push? Hãy đẩy trực tiếp thư mục `graphify-out/` từ máy cá nhân lên server:

- **API upload:** `POST /api/v1/graphs/{repo}/{branch}` (yêu cầu quyền `write` hoặc `admin` + có quyền trên `{repo}`). Giới hạn mặc định `MAX_UPLOAD_MB=50` (Caddy cho phép `60MB` tính cả overhead multipart).
- **API xóa:** `DELETE /api/v1/graphs/{repo}/{branch}` (yêu cầu quyền `write` hoặc `admin`).
- **API đọc báo cáo:** `GET /api/v1/graphs/{repo}/{branch}/report` (yêu cầu quyền `read`+).
- **Phân biệt nguồn:** Nhánh upload được đánh dấu `source: "upload"` trong SQLite để dễ phân biệt với nhánh `source: "git"` do server tự build.

CLI đi kèm **`graphify-remote`** hỗ trợ trọn bộ thao tác từ terminal:

- `graphify-remote upload` — Upload `graphify-out/` local cho repo/branch
- `graphify-remote sync` — Kích hoạt server đồng bộ lại branch từ Git
- `graphify-remote status` — Xem trạng thái server và danh sách branch
- `graphify-remote tokens list|create|revoke` — Quản lý token thiết bị từ CLI
- `graphify-remote client-config --client antigravity|claude|cursor|vscode` — Xuất JSON cấu hình sẵn cho IDE

Xem ví dụ cụ thể tại [Hướng dẫn cài đặt Client](CLIENT_SETUP.md).

---

## 6. AST miễn phí + tùy chọn Gemini Semantic

- **Mặc định (Chế độ AST miễn phí):** Mọi repo mặc định `semantic: false`, dùng Tree-sitter AST qua `graphifyy`. Không cần API key LLM, tốc độ nhanh, tất định và hoàn toàn miễn phí.
- **Tùy chọn Gemini Semantic:** Extra `[semantic]` (`graphifyy[gemini]>=0.9.57`) đã được cài sẵn trong Docker image. Chỉ cần điền `GEMINI_API_KEY` (và tùy chọn `GRAPHIFY_GEMINI_MODEL`, ví dụ `gemini-3-flash-preview`), sau đó đặt `semantic: true` cho repo muốn trích xuất thêm quan hệ ngữ nghĩa từ tài liệu/markdown.
- **Loại trừ thư mục rác:** Dùng `exclude` trong `repos.yaml` để bỏ qua mã sinh tự động hoặc thư viện (ví dụ: `dist/**`, `node_modules/**`, `vendor/**`, `*.min.js`).

---

## 7. Web UI Dashboard (`/ui`)

Giao diện quản trị tích hợp tại `https://<ten-mien-cua-ban>/ui` giúp vận hành toàn bộ hệ thống mà không cần SSH:

- **Overview (Tổng quan):** Tình trạng server, số luồng build đang chạy, mức sử dụng LRU cache, tổng số repo/branch và lỗi gần nhất.
- **Repositories & Branches:** Xem mọi repo/branch với badge trạng thái (`ready`, `building`, `pending`, `error`), nguồn (`git` / `upload`), commit SHA, số node/edge/community, thời điểm build & truy vấn gần nhất, nút **Sync** một chạm và trình xem **`GRAPH_REPORT.md`** trực tiếp.
- **Auth Tokens:** Tạo token mới, chỉnh quyền/`allowed_repos`/hạn dùng, rotate secret, thu hồi tức thì (revoke) hoặc xóa hẳn. Token gốc chỉ hiển thị **đúng một lần** khi tạo hoặc rotate. Bảng audit hiển thị `last_used_at`, `last_ip` và `use_count`.
- **Quick Connect:** Copy nhanh JSON cấu hình Streamable HTTP MCP đã gắn sẵn repo/branch cho Antigravity, Claude Code, Cursor và VS Code.

Phiên đăng nhập Web UI dùng HTTP-only cookie qua `/api/v1/auth/login`, `/api/v1/auth/logout`, `/api/v1/auth/me` với thời hạn `SESSION_TTL_SECONDS` (mặc định `43200` giây = 12 giờ). Cờ `Secure` tự bật trên domain thật và có thể ép qua `COOKIE_SECURE`.

---

## 8. Auth Token & RBAC theo từng người/thiết bị

Không cần dùng chung một API key duy nhất cho cả nhóm. Hãy cấp token riêng cho từng thành viên, máy tính hoặc CI runner:

- **Định dạng token:** `gmcp_<8hex>_<32random>`
- **Lưu trữ bảo mật:** SQLite (`state.db`) chỉ lưu `token_prefix` (để nhận diện) và **bản băm SHA-256 (`token_hash`)**. Chuỗi secret gốc chỉ trả về **một lần duy nhất** lúc tạo hoặc rotate.
- **Khóa admin khởi tạo:** `GRAPHIFY_ADMIN_KEY` dùng để đăng nhập `/ui` lần đầu và quản lý token (hỗ trợ alias cũ `GRAPHIFY_MCP_API_KEY`).

### Ma trận phân quyền RBAC

| Quyền hạn / Thao tác | `read` | `write` | `admin` |
| :--- | :---: | :---: | :---: |
| Các tool truy vấn (`query_graph`, `get_node`, `get_neighbors`, `get_community`, `god_nodes`, `graph_stats`, `shortest_path`, `affected_nodes`, `get_graph_report`) | Có | Có | Có |
| Tool đọc đa repo (`list_repos`, `list_branches`, `compare_branches`) | Có | Có | Có |
| MCP resources (`graphify://repos`, `report`, `stats`) | Có | Có | Có |
| `GET /api/v1/status` & `GET /api/v1/graphs/{repo}/{branch}/report` | Có | Có | Có |
| Tool `sync_branch` & `POST /api/v1/repos/{repo}/sync` | — | Có | Có |
| `POST` / `DELETE /api/v1/graphs/{repo}/{branch}` | — | Có | Có |
| Quản lý token (`/api/v1/tokens*`) & quyền admin Web UI | — | — | Có |

### Kiểm soát bổ sung

- **Repo ACL (`allowed_repos`):** Giới hạn token chỉ được đọc/ghi các repo chỉ định (ví dụ `["my-app", "shared-lib"]`) hoặc `["*"]` cho tất cả.
- **Hạn sử dụng (`expires_at`):** Gắn mốc hết hạn ISO-8601 cho token tạm thời hoặc CI.
- **Thu hồi & Xoay khóa tức thì:** Thu hồi ngay khi mất thiết bị hoặc gọi `POST /api/v1/tokens/{id}/rotate` để đổi secret mà giữ nguyên metadata/ACL.
- **Audit sử dụng:** Ghi nhận `last_used_at`, `last_ip`, `last_user_agent` và `use_count` có debounce để không gây nghẽn ghi SQLite.

---

## 9. Triển khai VPS Production & Bảng biến môi trường

Bộ `Dockerfile`, `docker-compose.yml` và `Caddyfile` được thiết lập sẵn theo chuẩn bảo mật production:

- Container chạy bằng user non-root `graphify` (`UID 1000` / `GID 1000`), sở hữu `/app` và `/data`.
- Mount chỉ đọc (`:ro`) cho `repos.yaml` và thư mục SSH deploy key `./ssh`.
- `graphify-mcp` chỉ nằm trong mạng Docker nội bộ; chỉ **Caddy 2** mở cổng ra Internet (`80/tcp`, `443/tcp`, `443/udp` cho HTTP/3).
- Tự động cấp/gia hạn SSL Let's Encrypt, giới hạn upload `60MB`, `flush_interval -1` cho SSE và đầy đủ header bảo mật (`HSTS`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`).

### Tổng hợp các Endpoint REST API

| Endpoint | Phương thức | Mục đích |
| :--- | :--- | :--- |
| `/health` | `GET` | Kiểm tra sống (healthcheck, không cần auth) |
| `/ui` | `GET` | Giao diện Web UI Dashboard |
| `/mcp`, `/mcp/r/{repo}`, `/mcp/r/{repo}/b/{branch}` | `GET`, `POST`, `DELETE` | Streamable HTTP MCP |
| `/webhooks/github` | `POST` | Nhận webhook GitHub (`X-Hub-Signature-256`) |
| `/webhooks/gitlab` | `POST` | Nhận webhook GitLab (`X-Gitlab-Token`) |
| `/api/v1/auth/login`, `/api/v1/auth/logout`, `/api/v1/auth/me` | `POST` / `GET` | Xác thực phiên đăng nhập Web UI |
| `/api/v1/status` | `GET` | Tổng quan server, cache và branch |
| `/api/v1/repos/{repo}/sync` | `POST` | Kích hoạt đồng bộ & rebuild repo |
| `/api/v1/graphs/{repo}/{branch}` | `POST`, `DELETE` | Upload hoặc xóa graph của một branch |
| `/api/v1/graphs/{repo}/{branch}/report` | `GET` | Tải `GRAPH_REPORT.md` |
| `/api/v1/tokens` | `GET`, `POST` | Liệt kê hoặc tạo auth token |
| `/api/v1/tokens/{id}` | `PATCH`, `DELETE` | Cập nhật hoặc xóa token |
| `/api/v1/tokens/{id}/rotate` | `POST` | Xoay vòng secret của token |
| `/api/v1/tokens/{id}/revoke` | `POST` | Thu hồi token ngay lập tức |

### Bảng biến môi trường

| Biến | Mặc định | Mô tả |
| :--- | :--- | :--- |
| `GRAPHIFY_DOMAIN` | `localhost` | Tên miền công khai để Caddy cấp Auto-HTTPS |
| `GRAPHIFY_ALLOWED_HOSTS` | *(tự sinh)* | Danh sách `Host` bổ sung cách nhau dấu phẩy (`*` tắt kiểm tra khi sau proxy tin cậy) |
| `GRAPHIFY_ADMIN_KEY` | *(bắt buộc)* | Khóa super-admin khởi tạo cho `/ui` và quản lý token |
| `WEBHOOK_SECRET` | *(trống)* | Secret dùng xác thực webhook GitHub & GitLab |
| `GITHUB_TOKEN` | *(trống)* | GitHub PAT tham chiếu bởi `auth_env: GITHUB_TOKEN` trong `repos.yaml` |
| `GITLAB_TOKEN` | *(trống)* | GitLab token tham chiếu bởi `auth_env: GITLAB_TOKEN` trong `repos.yaml` |
| `GEMINI_API_KEY` | *(trống)* | API key Gemini cho repo bật `semantic: true` |
| `GRAPHIFY_GEMINI_MODEL` | *(mặc định)* | Tùy chọn model Gemini (ví dụ: `gemini-3-flash-preview`) |
| `GRAPHIFY_HOST` | `0.0.0.0` | Địa chỉ lắng nghe của server |
| `GRAPHIFY_PORT` | `8080` | Cổng lắng nghe của server |
| `DATA_DIR` | `/data` (Docker) / `./data` | Thư mục lưu dữ liệu bền vững (`state.db`, `bare/`, `worktrees/`, `graphs/`) |
| `REPOS_CONFIG` | `/config/repos.yaml` / `./repos.yaml` | Đường dẫn file YAML cấu hình repository |
| `DEFAULT_REPO` | *(từ YAML)* | Ghi đè repository mặc định |
| `POLL_INTERVAL_SECONDS` | `300` | Chu kỳ poller git nền (giây) |
| `BRANCH_TTL_DAYS` | `14` | Số ngày giữ nhánh phụ không hoạt động |
| `MAX_CONCURRENT_BUILDS` | `2` | Số lượng build chạy song song tối đa |
| `BUILD_TIMEOUT_SECONDS` | `300` | Thời gian chờ tối đa mỗi lần build (giây) |
| `MAX_CACHED_GRAPHS` | `12` | Số graph NetworkX giữ tối đa trong LRU cache RAM |
| `MAX_UPLOAD_MB` | `50` | Dung lượng upload graph tối đa (MB) |
| `SESSION_TTL_SECONDS` | `43200` | Thời hạn cookie phiên Web UI (giây) |
| `COOKIE_SECURE` | *(tự động)* | Ép cờ `Secure` cho cookie (`true`/`false`); tự tắt trên localhost |

Xem hướng dẫn từng bước triển khai lên VPS tại **[Hướng dẫn Deploy VPS](DEPLOY_VPS.md)**.
