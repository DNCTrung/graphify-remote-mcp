"""CLI entrypoint for running the Graphify Remote MCP Server."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn

from graphify_mcp import __version__
from graphify_mcp.config import Settings
from graphify_mcp.http_app import create_app

logger = logging.getLogger("graphify_mcp")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="graphify-mcp-server",
        description="Run the centralized multi-repo, multi-branch Graphify MCP Server.",
    )
    parser.add_argument("--host", default=None, help="Bind host (overrides GRAPHIFY_HOST).")
    parser.add_argument(
        "--port", type=int, default=None, help="Bind port (overrides GRAPHIFY_PORT)."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Persistent data directory (overrides DATA_DIR).",
    )
    parser.add_argument(
        "--repos-config",
        type=Path,
        default=None,
        help="Path to repos.yaml (overrides REPOS_CONFIG).",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("debug", "info", "warning", "error"),
        help="Logging level (default: info).",
    )
    return parser


def run_server(argv: list[str] | None = None) -> None:
    """Parse arguments, initialize settings, and start uvicorn."""
    args = _build_parser().parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    overrides: dict[str, object] = {}
    if args.host is not None:
        overrides["host"] = args.host
    if args.port is not None:
        overrides["port"] = args.port
    if args.data_dir is not None:
        overrides["data_dir"] = args.data_dir
    if args.repos_config is not None:
        overrides["repos_config"] = args.repos_config

    settings = Settings(**overrides)
    settings.ensure_dirs()

    logger.info("Starting Graphify Remote MCP Server v%s", __version__)
    logger.info("Listening on http://%s:%d", settings.host, settings.port)
    logger.info("Data dir: %s | Repos config: %s", settings.data_dir, settings.repos_config)
    logger.info(
        "Gemini semantic extraction: %s",
        f"enabled ({settings.gemini_model or 'default model'})"
        if settings.effective_gemini_key
        else "disabled (no GEMINI_API_KEY/GOOGLE_API_KEY set)",
    )
    if settings.effective_admin_key:
        logger.info("Bootstrap admin key: configured")
    else:
        logger.warning(
            "GRAPHIFY_ADMIN_KEY is empty! Admin bootstrap access is disabled; "
            "only tokens already stored in SQLite can authenticate."
        )
    if not settings.webhook_secret:
        logger.warning("WEBHOOK_SECRET is empty; GitHub/GitLab webhook endpoints will reject calls.")

    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    run_server()
