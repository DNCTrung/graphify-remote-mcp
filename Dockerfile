FROM python:3.12-slim

# System dependencies: git (bare repo + worktrees), SSH deploy keys, TLS certs, healthcheck curl
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        openssh-client \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast, deterministic Python packaging
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy package metadata and source code, then install with optional Gemini semantic extra
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN uv pip install --system --no-cache ".[semantic]"

# Create non-root runtime user (UID/GID 1000) owning /app, /data, and ~/.ssh mount target
RUN groupadd --gid 1000 graphify \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin graphify \
    && mkdir -p /data /config /home/graphify/.ssh \
    && chmod 700 /home/graphify/.ssh \
    && chown -R graphify:graphify /app /data /config /home/graphify

ENV DATA_DIR=/data \
    REPOS_CONFIG=/config/repos.yaml \
    GRAPHIFY_HOST=0.0.0.0 \
    GRAPHIFY_PORT=8080 \
    PYTHONUNBUFFERED=1

USER graphify

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health || exit 1

CMD ["graphify-mcp-server"]
