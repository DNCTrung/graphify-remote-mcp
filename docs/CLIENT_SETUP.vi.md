# Hướng dẫn kết nối đa công cụ (13 Công cụ & Nền tảng)

[English](CLIENT_SETUP.md) | **Tiếng Việt** · [Quay lại README](../README.vi.md) · [Tính năng (VI)](FEATURES.vi.md) · [Triển khai VPS](DEPLOY_VPS.md)

Kết nối mọi AI IDE, agent dòng lệnh, ứng dụng desktop hoặc pipeline CI/CD hỗ trợ **Streamable HTTP MCP (`2025-03-26`)** vào server **`graphify-remote-mcp`** tập trung của bạn.

---

## Bảng ma trận tương thích

| Nhóm | Công cụ / Nền tảng | Giao thức / Key cấu hình | Đường dẫn cấu hình mặc định | Cờ `client-config` |
| :--- | :--- | :--- | :--- | :--- |
| **AI IDEs & Editors** | **Google Antigravity** | Native HTTP (`serverUrl`) | `~/.gemini/antigravity/mcp_config.json` | `--client antigravity` |
| | **Cursor** | Native HTTP (`url`) | `~/.cursor/mcp.json` hoặc `.cursor/mcp.json` | `--client cursor` |
| | **VS Code (Copilot Chat)** | Native HTTP (`type: "http"`) | `.vscode/mcp.json` / User MCP config | `--client vscode` |
| | **Windsurf (Codeium)** | Native HTTP (`serverUrl`) | `~/.codeium/windsurf/mcp_config.json` | `--client windsurf` |
| | **Zed Editor** | `context_servers` (`mcp-remote`) | `~/.config/zed/settings.json` | — (snippet bên dưới) |
| | **JetBrains IDEs** (IntelliJ / WebStorm / PyCharm) | AI Assistant → MCP Streamable HTTP | Settings → Tools → AI Assistant → MCP | — (hướng dẫn bên dưới) |
| **CLI & Terminal Agents** | **Claude Code** | Native HTTP (`type: "http"`) | `claude mcp add` / `.mcp.json` | `--client claude` |
| | **OpenAI Codex CLI** | Native HTTP (TOML `url`) | `~/.codex/config.toml` | `--client codex` |
| | **Gemini CLI** | Native HTTP (`httpUrl`) | `~/.gemini/settings.json` | `--client gemini` |
| | **OpenCode** | Native HTTP (`type: "remote"`) | `opencode.json` | `--client opencode` |
| **IDE Extensions** | **Cline / Roo Code / Kilo Code** | Native HTTP (`type: "streamableHttp"`) | `cline_mcp_settings.json` / `.kilocode/mcp.json` | `--client cline` |
| **Desktop App** | **Claude Desktop** | Custom Connectors / `mcp-remote` | `claude_desktop_config.json` | `--client claude-desktop` |
| **CI / CD** | **GitHub Actions & GitLab CI** | REST API / CLI `graphify-remote` | `.github/workflows/*.yml` / `.gitlab-ci.yml` | — (YAML bên dưới) |

---

## Chuẩn bị trước khi kết nối

1. Mở `https://graphify.example.com/ui`, đăng nhập bằng `GRAPHIFY_ADMIN_KEY` và vào tab **Auth Tokens**.
2. Tạo **token riêng cho từng user / thiết bị**:
   - **`read`** cho nhu cầu hỏi đáp/tra cứu code hàng ngày.
   - **`write`** cho thiết bị hoặc CI cần gọi `sync_branch` hoặc đẩy graph local qua `graphify-remote upload`.
   - Giới hạn **`allowed_repos`** chỉ gồm các repository mà thiết bị đó cần truy cập.
3. Lưu ngay chuỗi token (`gmcp_<8hex>_<32random>`) — hệ thống **chỉ hiển thị đúng 1 lần**.

### Tùy chọn gắn ngữ cảnh theo URL (3-Tier Scoping)

| Mẫu URL | Phạm vi mặc định |
| :--- | :--- |
| `https://graphify.example.com/mcp` | Dùng mặc định của server (truyền `repo`, `branch` khi gọi tool) |
| `https://graphify.example.com/mcp/r/<repo>` | Cố định `<repo>`, dùng `default_branch` của repo đó |
| `https://graphify.example.com/mcp/r/<repo>/b/<branch>` | Cố định cả `<repo>` và `<branch>` (hỗ trợ `/` hoặc `%2F`) |

Bạn cũng có thể dùng `?repo=<repo>&branch=<branch>` hoặc header `X-Graphify-Repo` / `X-Graphify-Branch`. Tham số trực tiếp trong tool luôn có ưu tiên cao nhất.

> **Sinh cấu hình nhanh tự động:**
> - **Web UI:** Mở `/ui` → tab **Quick Connect** → chọn công cụ, repo/branch (tùy chọn) và bấm **Copy Config**.
> - **CLI:** `graphify-remote --url https://graphify.example.com client-config --client <tên> [--repo my-app] [--branch feat/auth]`

---

## AI IDEs & Editors

### 1. Google Antigravity

Đường dẫn: `~/.gemini/antigravity/mcp_config.json` (hoặc cấu hình theo workspace).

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

**Cố định theo nhánh dự án:** đổi `serverUrl` thành `https://graphify.example.com/mcp/r/my-app/b/feat/new-ui`.

---

### 2. Cursor

- **Toàn cục (Global):** `~/.cursor/mcp.json`
- **Theo dự án:** `<project>/.cursor/mcp.json` (nhớ thêm vào `.gitignore` nếu chứa token)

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

- **Theo dự án:** `<project>/.vscode/mcp.json`
- **Toàn cục:** Command Palette → **MCP: Open User Configuration**

Dùng `${input:...}` để không bao giờ commit token lên Git:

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

Đường dẫn: `~/.codeium/windsurf/mcp_config.json`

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

Đường dẫn: `~/.config/zed/settings.json` (dùng cầu nối `npx -y mcp-remote`):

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

1. Mở **Settings → Tools → AI Assistant → Model Context Protocol (MCP)**.
2. Nhấn **+** → chọn **Add HTTP / Streamable HTTP Server**.
3. Điền:
   - **Name:** `graphify`
   - **URL:** `https://graphify.example.com/mcp` (hoặc `/mcp/r/<repo>/b/<branch>`)
   - **Header:** `Authorization` = `Bearer gmcp_YOUR_TOKEN_HERE`
4. Nhấn **Apply** và kiểm tra đủ 13 MCP tools.

---

## CLI & Terminal Agents

### 7. Claude Code

**Lệnh nhanh (khuyên dùng):**

```bash
# Toàn cục (mọi repo token được phép truy cập)
claude mcp add --transport http graphify \
  https://graphify.example.com/mcp \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"

# Gắn cố định vào repo & branch (ghi file .mcp.json của dự án)
claude mcp add --transport http --scope project graphify-my-app \
  https://graphify.example.com/mcp/r/my-app/b/main \
  --header "Authorization: Bearer gmcp_YOUR_TOKEN_HERE"
```

**Hoặc sửa trực tiếp `.mcp.json`:**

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

Đường dẫn: `~/.codex/config.toml`

Đặt `export GRAPHIFY_TOKEN="gmcp_YOUR_TOKEN_HERE"` trong shell profile để không lưu token trực tiếp trong file cấu hình:

```toml
[mcp_servers.graphify]
url = "https://graphify.example.com/mcp"
bearer_token_env_var = "GRAPHIFY_TOKEN"
# Hoặc inline (nhớ bảo mật file):
# http_headers = { Authorization = "Bearer gmcp_YOUR_TOKEN_HERE" }
```

---

### 9. Gemini CLI

Đường dẫn: `~/.gemini/settings.json`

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

Đường dẫn: `opencode.json` (ở root dự án hoặc `~/.config/opencode/opencode.json`)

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

Đường dẫn:
- **Cline / Roo Code:** mở bảng MCP Servers → *Configure MCP Servers* (`cline_mcp_settings.json`)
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

## Desktop App

### 12. Claude Desktop

- **Cách A — Custom Connectors (Pro/Max/Team):** Vào Settings → **Connectors** → thêm URL `https://graphify.example.com/mcp` kèm Bearer auth.
- **Cách B — Cầu nối `mcp-remote` (mọi gói, cần cài Node.js):**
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

## Tự động hóa CI / CD

### 13. GitHub Actions & GitLab CI

Tự động yêu cầu server đồng bộ lại branch mỗi khi có push (tạo 1 token quyền `write` riêng cho CI và lưu vào secret `GRAPHIFY_TOKEN`):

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

*(Khuyên dùng Webhook HMAC gốc khi có thể — xem [DEPLOY_VPS.md](DEPLOY_VPS.md).)*

---

## Quy trình làm việc với CLI `graphify-remote`

Cài đặt trên laptop hoặc máy CI:

```bash
uv tool install "git+https://github.com/DNCTrung/graphify-remote-mcp.git"
# hoặc chạy trong thư mục repo đã clone:
uv sync
```

Đặt biến môi trường (khớp mặc định của `cli.py` — `GRAPHIFY_URL` và `GRAPHIFY_API_KEY` cũng được chấp nhận làm alias):

```bash
export GRAPHIFY_SERVER_URL="https://graphify.example.com"
export GRAPHIFY_TOKEN="gmcp_YOUR_TOKEN_HERE"
```

### Xuất cấu hình cho bất kỳ công cụ nào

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
# Cố định sẵn repo & branch:
graphify-remote client-config --client cursor --repo my-app --branch feat/auth
```

### Cài Agent Rules (Để Agent bỏ `graphify update` cũ và tự gọi `sync_branch`)

Bên cạnh `instructions` mà server MCP tự gửi ngay khi `initialize`, bạn có thể cài thêm một rule ngắn để ghi đè thói quen chạy `graphify update` local của skill mặc định:

```bash
# Cài global (giữ nguyên toàn bộ rule cũ như CodeGraph)
graphify-remote install-rules --platform antigravity --scope global
graphify-remote install-rules --platform claude --scope global
graphify-remote install-rules --platform codex --scope global
graphify-remote install-rules --platform gemini --scope global

# Cài theo dự án (Cursor, VS Code, Windsurf, OpenCode, Cline, ...)
graphify-remote install-rules --platform cursor --scope project --dir .
graphify-remote install-rules --platform vscode --scope project --dir .

# Gỡ sạch bất cứ lúc nào
graphify-remote install-rules --platform antigravity --scope global --uninstall
```

Nếu repo từng cài git hook local của `graphify`, chạy thêm `graphify hook uninstall` trong repo đó.

### Upload nhánh local chưa push

Khi đang code local hoặc offline chưa push lên remote, đẩy `graphify-out/` lên server (cần token quyền `write` hoặc `admin`):

```bash
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" upload \
  --repo my-app \
  --branch feat/wip-auth
```

### Đồng bộ & kiểm tra trạng thái

```bash
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" status
graphify-remote --url "$GRAPHIFY_SERVER_URL" --token "$GRAPHIFY_TOKEN" sync \
  --repo my-app --branch main --wait
```

### Quản lý token từ dòng lệnh (cần token `admin`)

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

## Quy trình làm việc đa nhánh hàng ngày & Prompt mẫu

- **Khám phá kiến trúc trên nhánh hiện tại:** *"Dùng `query_graph` tìm luồng authentication trên repo `my-app` nhánh `feat/auth-v2`."*
- **Kiểm tra phạm vi ảnh hưởng trước khi refactor:** *"Chạy `affected_nodes` cho `verify_token` trước khi tôi đổi chữ ký hàm."*
- **So sánh thay đổi trước khi mở PR:** *"Gọi `compare_branches` giữa `base_branch='main'` và `head_branch='feat/auth-v2'`."*
- **Di chuyển giữa nhiều máy:** Push nhánh (`git push`) → webhook tự cập nhật graph trên VPS → mở máy khác hỏi tiếp ngay mà không cần build lại.
- **Nhánh local chưa push:** Chạy `graphify-remote upload` từ laptop để các thiết bị khác dùng ngay (đánh dấu `source: "upload"` trong `/ui`).

---

## Lưu ý bảo mật

- Không commit token `gmcp_...` vào Git — ưu tiên biến môi trường (`GRAPHIFY_TOKEN`), `${input:...}` của VS Code hoặc thêm file config vào `.gitignore`.
- Cấp quyền `read` mặc định; chỉ cấp `write` cho máy hoặc CI cần upload/sync.
- Đặt tên token theo chủ sở hữu + thiết bị (`trung-macbook`, `home-pc`, `ci-actions`) để dễ theo dõi lịch sử truy cập và thu hồi ngay khi mất máy.
- Đặt `--expires-days` cho token dùng tạm hoặc cộng tác viên.
