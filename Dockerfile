# ==============================================================================
# Stage 1: Builder (compiles native extensions like tree-sitter-* on AMD64/ARM64)
# ==============================================================================
FROM python:3.12-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# Multi-arch uv binary for fast, deterministic Python packaging
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --no-cache ".[semantic]"

# ==============================================================================
# Stage 2: Minimal runtime image (non-root, multi-arch AMD64 + ARM64)
# ==============================================================================
FROM python:3.12-slim AS runtime

ARG APP_VERSION=0.1.0
ARG VCS_REF=unknown

LABEL org.opencontainers.image.title="graphify-remote-mcp" \
      org.opencontainers.image.description="Centralized multi-repo, multi-branch Graphify MCP Server over Streamable HTTP" \
      org.opencontainers.image.source="https://github.com/DNCTrung/graphify-remote-mcp" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="MIT"

# Runtime system dependencies: git (bare repo + worktrees), SSH deploy keys, TLS certs, healthcheck curl
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        openssh-client \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv

# Non-root runtime user (UID/GID 1000) owning /data, /config, and ~/.ssh mount target
RUN groupadd --gid 1000 graphify \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin graphify \
    && mkdir -p /data /config /home/graphify/.ssh \
    && chmod 700 /home/graphify/.ssh \
    && chown -R graphify:graphify /data /config /home/graphify

ENV PATH="/opt/venv/bin:$PATH" \
    DATA_DIR=/data \
    REPOS_CONFIG=/config/repos.yaml \
    GRAPHIFY_HOST=0.0.0.0 \
    GRAPHIFY_PORT=8080 \
    PYTHONUNBUFFERED=1

USER graphify
WORKDIR /data

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health || exit 1

CMD ["graphify-mcp-server"]
