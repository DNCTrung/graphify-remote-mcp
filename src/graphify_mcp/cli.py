"""Companion CLI (`graphify-remote`) for uploading graphs, syncing, and managing tokens."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx


def _default_url() -> str:
    return (
        os.environ.get("GRAPHIFY_SERVER_URL")
        or os.environ.get("GRAPHIFY_URL")
        or "http://localhost:8080"
    ).rstrip("/")


def _default_token() -> str:
    return (
        os.environ.get("GRAPHIFY_API_KEY") or os.environ.get("GRAPHIFY_TOKEN") or ""
    ).strip()


def _git_output(args: list[str]) -> str | None:
    try:
        res = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    out = res.stdout.strip()
    return out or None


def _detect_repo_name() -> str:
    origin = _git_output(["config", "--get", "remote.origin.url"])
    if origin:
        cleaned = origin.rstrip("/")
        if cleaned.endswith(".git"):
            cleaned = cleaned[:-4]
        # Handle both SCP-style git@host:org/repo and URL https://host/org/repo.
        match = re.search(r"[:/]([^/:]+)$", cleaned)
        if match:
            return match.group(1)
    return Path.cwd().name


def _detect_branch() -> str:
    branch = _git_output(["rev-parse", "--abbrev-ref", "HEAD"])
    if branch and branch != "HEAD":
        return branch
    return "main"


def _detect_sha() -> str | None:
    return _git_output(["rev-parse", "HEAD"])


def _client(url: str, token: str, timeout: float = 120.0) -> httpx.Client:
    headers: dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=timeout)


def _handle_response(resp: httpx.Response) -> Any:
    try:
        data = resp.json()
    except Exception:
        data = None
    if resp.status_code >= 400:
        detail = data if data is not None else resp.text
        print(f"Error ({resp.status_code}): {detail}", file=sys.stderr)
        raise SystemExit(1)
    return data if data is not None else resp.text


def _cmd_upload(args: argparse.Namespace) -> None:
    graph_path = Path(args.graph)
    if not graph_path.is_file():
        print(f"Error: graph file not found: {graph_path}", file=sys.stderr)
        raise SystemExit(1)

    repo = args.repo or _detect_repo_name()
    branch = args.branch or _detect_branch()
    sha = args.sha or _detect_sha()

    graph_data = json.loads(graph_path.read_text(encoding="utf-8"))
    report_text: str | None = None
    if args.report:
        report_path = Path(args.report)
        if report_path.is_file():
            report_text = report_path.read_text(encoding="utf-8")

    payload: dict[str, Any] = {
        "graph": graph_data,
        "mode": "upload",
    }
    if report_text is not None:
        payload["report"] = report_text
    if sha:
        payload["commit_sha"] = sha

    encoded_repo = quote(repo, safe="")
    encoded_branch = quote(branch, safe="/")
    with _client(args.url, args.token) as client:
        resp = client.post(f"/api/v1/graphs/{encoded_repo}/{encoded_branch}", json=payload)
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _cmd_sync(args: argparse.Namespace) -> None:
    repo = args.repo or _detect_repo_name()
    body: dict[str, Any] = {
        "force": bool(args.force),
        "wait": bool(args.wait),
    }
    if args.branch:
        body["branch"] = args.branch
    if args.semantic:
        body["semantic"] = True

    encoded_repo = quote(repo, safe="")
    with _client(args.url, args.token, timeout=180.0 if args.wait else 30.0) as client:
        resp = client.post(f"/api/v1/repos/{encoded_repo}/sync", json=body)
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _cmd_status(args: argparse.Namespace) -> None:
    with _client(args.url, args.token, timeout=30.0) as client:
        resp = client.get("/api/v1/status")
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _cmd_tokens_list(args: argparse.Namespace) -> None:
    with _client(args.url, args.token, timeout=30.0) as client:
        resp = client.get("/api/v1/tokens")
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _cmd_tokens_create(args: argparse.Namespace) -> None:
    repos = ["*"]
    if args.repos:
        repos = [r.strip() for r in args.repos.split(",") if r.strip()] or ["*"]
    body: dict[str, Any] = {
        "name": args.name,
        "owner": args.owner or "",
        "device": args.device or "",
        "role": args.role,
        "allowed_repos": repos,
        "expires_in_days": args.expires_days,
    }
    with _client(args.url, args.token, timeout=30.0) as client:
        resp = client.post("/api/v1/tokens", json=body)
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _cmd_tokens_revoke(args: argparse.Namespace) -> None:
    encoded_id = quote(args.id, safe="")
    with _client(args.url, args.token, timeout=30.0) as client:
        resp = client.post(f"/api/v1/tokens/{encoded_id}/revoke")
        result = _handle_response(resp)
    print(json.dumps(result, indent=2))


def _build_mcp_url(base_url: str, repo: str | None, branch: str | None) -> str:
    base = base_url.rstrip("/")
    if repo and branch:
        return f"{base}/mcp/r/{quote(repo, safe='')}/b/{quote(branch, safe='')}"
    if repo:
        return f"{base}/mcp/r/{quote(repo, safe='')}"
    return f"{base}/mcp"


def _cmd_client_config(args: argparse.Namespace) -> None:
    mcp_url = _build_mcp_url(args.url, args.repo, args.branch)
    token_val = args.token or "<YOUR_GRAPHIFY_TOKEN>"
    headers = {"Authorization": f"Bearer {token_val}"}

    if args.client == "codex":
        print(
            "\n".join(
                [
                    "[mcp_servers.graphify]",
                    f'url = "{mcp_url}"',
                    'bearer_token_env_var = "GRAPHIFY_TOKEN"',
                    "# Or inline (keep private):",
                    f'# http_headers = {{ Authorization = "Bearer {token_val}" }}',
                ]
            )
        )
        return

    if args.client == "vscode":
        config: dict[str, Any] = {
            "servers": {
                "graphify": {
                    "type": "http",
                    "url": mcp_url,
                    "headers": headers,
                }
            }
        }
    elif args.client in ("antigravity", "windsurf"):
        config = {
            "mcpServers": {
                "graphify": {
                    "serverUrl": mcp_url,
                    "headers": headers,
                }
            }
        }
    elif args.client == "claude":
        config = {
            "mcpServers": {
                "graphify": {
                    "type": "http",
                    "url": mcp_url,
                    "headers": headers,
                }
            }
        }
    elif args.client == "claude-desktop":
        config = {
            "mcpServers": {
                "graphify": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "mcp-remote",
                        mcp_url,
                        "--header",
                        "Authorization:${AUTH_HEADER}",
                    ],
                    "env": {
                        "AUTH_HEADER": f"Bearer {token_val}",
                    },
                }
            }
        }
    elif args.client == "gemini":
        config = {
            "mcpServers": {
                "graphify": {
                    "httpUrl": mcp_url,
                    "headers": headers,
                }
            }
        }
    elif args.client == "opencode":
        config = {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "graphify": {
                    "type": "remote",
                    "url": mcp_url,
                    "headers": headers,
                    "enabled": True,
                }
            },
        }
    elif args.client == "cline":
        config = {
            "mcpServers": {
                "graphify": {
                    "type": "streamableHttp",
                    "url": mcp_url,
                    "headers": headers,
                }
            }
        }
    else:  # cursor
        config = {
            "mcpServers": {
                "graphify": {
                    "url": mcp_url,
                    "headers": headers,
                }
            }
        }
    print(json.dumps(config, indent=2))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="graphify-remote",
        description="CLI for Graphify Remote MCP Server.",
    )
    parser.add_argument(
        "--url",
        default=_default_url(),
        help="Server base URL (env: GRAPHIFY_SERVER_URL, default: http://localhost:8080).",
    )
    parser.add_argument(
        "--token",
        default=_default_token(),
        help="API token (env: GRAPHIFY_API_KEY or GRAPHIFY_TOKEN).",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_upload = sub.add_parser("upload", help="Upload a local graph.json to the server.")
    p_upload.add_argument("--repo", default=None, help="Repository name (auto-detected if omitted).")
    p_upload.add_argument("--branch", default=None, help="Branch name (auto-detected if omitted).")
    p_upload.add_argument(
        "--graph",
        default="graphify-out/graph.json",
        help="Path to graph.json (default: graphify-out/graph.json).",
    )
    p_upload.add_argument(
        "--report",
        default="graphify-out/GRAPH_REPORT.md",
        help="Optional path to GRAPH_REPORT.md (default: graphify-out/GRAPH_REPORT.md).",
    )
    p_upload.add_argument("--sha", default=None, help="Commit SHA (auto-detected if omitted).")
    p_upload.set_defaults(func=_cmd_upload)

    p_sync = sub.add_parser("sync", help="Trigger a git sync/build for a repository branch.")
    p_sync.add_argument("--repo", default=None, help="Repository name (auto-detected if omitted).")
    p_sync.add_argument("--branch", default=None, help="Branch name (server default if omitted).")
    p_sync.add_argument("--force", action="store_true", help="Force full rebuild.")
    p_sync.add_argument("--semantic", action="store_true", help="Enable semantic extraction.")
    p_sync.add_argument("--wait", action="store_true", help="Wait for build completion.")
    p_sync.set_defaults(func=_cmd_sync)

    p_status = sub.add_parser("status", help="Show server status and accessible repos.")
    p_status.set_defaults(func=_cmd_status)

    p_tokens = sub.add_parser("tokens", help="Manage per-device API tokens (admin role).")
    tok_sub = p_tokens.add_subparsers(dest="tokens_command", required=True)

    p_tok_list = tok_sub.add_parser("list", help="List tokens.")
    p_tok_list.set_defaults(func=_cmd_tokens_list)

    p_tok_create = tok_sub.add_parser("create", help="Create a new token.")
    p_tok_create.add_argument("--name", required=True, help="Display name for the token.")
    p_tok_create.add_argument("--owner", default="", help="Owner name or email.")
    p_tok_create.add_argument("--device", default="", help="Device label.")
    p_tok_create.add_argument(
        "--role",
        default="read",
        choices=("read", "write", "admin"),
        help="RBAC role (default: read).",
    )
    p_tok_create.add_argument(
        "--repos",
        default="*",
        help="Comma-separated allowed repo names or '*' (default: *).",
    )
    p_tok_create.add_argument(
        "--expires-days",
        type=int,
        default=None,
        help="Optional expiry in days.",
    )
    p_tok_create.set_defaults(func=_cmd_tokens_create)

    p_tok_revoke = tok_sub.add_parser("revoke", help="Revoke a token by ID.")
    p_tok_revoke.add_argument("id", help="Token ID to revoke.")
    p_tok_revoke.set_defaults(func=_cmd_tokens_revoke)

    p_cfg = sub.add_parser("client-config", help="Generate MCP client config snippet (JSON/TOML).")
    p_cfg.add_argument(
        "--client",
        required=True,
        choices=(
            "antigravity",
            "claude",
            "claude-desktop",
            "cursor",
            "vscode",
            "codex",
            "gemini",
            "windsurf",
            "opencode",
            "cline",
        ),
        help="Target MCP client format.",
    )
    p_cfg.add_argument("--repo", default=None, help="Optional default repository scope.")
    p_cfg.add_argument("--branch", default=None, help="Optional default branch scope.")
    p_cfg.set_defaults(func=_cmd_client_config)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
