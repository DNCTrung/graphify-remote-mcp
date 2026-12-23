"""Shared pytest fixtures and sample graph helpers."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from graphify_mcp.config import RepoConfig, Settings


def make_sample_graph(
    *,
    extra_nodes: list[dict[str, Any]] | None = None,
    extra_links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a valid Graphify-compatible node-link graph dict."""
    nodes = [
        {
            "id": "auth_service",
            "label": "AuthService",
            "source_file": "src/auth.py",
            "source_location": "L10",
            "file_type": "code",
            "community": 0,
            "community_name": "Authentication",
        },
        {
            "id": "verify_token",
            "label": "verify_token",
            "source_file": "src/auth.py",
            "source_location": "L25",
            "file_type": "code",
            "community": 0,
            "community_name": "Authentication",
        },
        {
            "id": "user_repo",
            "label": "UserRepository",
            "source_file": "src/users.py",
            "source_location": "L5",
            "file_type": "code",
            "community": 1,
            "community_name": "Persistence",
        },
        {
            "id": "api_handler",
            "label": "login_handler",
            "source_file": "src/api.py",
            "source_location": "L12",
            "file_type": "code",
            "community": 2,
            "community_name": "API Layer",
        },
    ]
    links = [
        {
            "source": "api_handler",
            "target": "auth_service",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_file": "src/api.py",
            "source_location": "L18",
        },
        {
            "source": "auth_service",
            "target": "verify_token",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_file": "src/auth.py",
            "source_location": "L15",
        },
        {
            "source": "auth_service",
            "target": "user_repo",
            "relation": "uses",
            "confidence": "INFERRED",
            "source_file": "src/auth.py",
            "source_location": "L19",
        },
    ]
    if extra_nodes:
        nodes.extend(extra_nodes)
    if extra_links:
        links.extend(extra_links)
    return {
        "directed": True,
        "multigraph": False,
        "graph": {},
        "nodes": nodes,
        "links": links,
    }


def write_graph_files(
    settings: Settings,
    repo: str,
    branch: str,
    graph_data: dict[str, Any],
    report_text: str = "# Sample Graph Report\n\nAll systems operational.\n",
) -> Path:
    out_dir = settings.graph_dir(repo, branch)
    out_dir.mkdir(parents=True, exist_ok=True)
    gpath = out_dir / "graph.json"
    gpath.write_text(json.dumps(graph_data), encoding="utf-8")
    (out_dir / "GRAPH_REPORT.md").write_text(report_text, encoding="utf-8")
    return gpath


def git_run(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        repos_config=tmp_path / "repos.yaml",
        domain="localhost",
        admin_key="gmcp_admin_test_secret_key",
        webhook_secret="wh_test_secret_123",
        poll_interval_seconds=0,
        max_concurrent_builds=2,
        build_timeout_seconds=120,
        max_cached_graphs=8,
        max_upload_mb=5,
        cookie_secure=False,
    )


@pytest.fixture
def local_git_repo(tmp_path: Path) -> tuple[Path, RepoConfig]:
    """Create a local git repo with `main` and `feat/payments` branches."""
    repo_dir = tmp_path / "upstream_repo"
    repo_dir.mkdir()
    git_run(["init", "-b", "main"], repo_dir)
    git_run(["config", "user.name", "Test User"], repo_dir)
    git_run(["config", "user.email", "test@example.com"], repo_dir)

    (repo_dir / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n"
        "    return tok.startswith('ok_')\n\n"
        "class AuthService:\n"
        "    def login(self, tok: str) -> bool:\n"
        "        return verify_token(tok)\n",
        encoding="utf-8",
    )
    (repo_dir / "main.py").write_text(
        "from auth import AuthService\n\n"
        "def handle_login(tok: str) -> bool:\n"
        "    return AuthService().login(tok)\n",
        encoding="utf-8",
    )
    git_run(["add", "."], repo_dir)
    git_run(["commit", "-m", "init main"], repo_dir)

    # Create feature branch with an extra module
    git_run(["checkout", "-b", "feat/payments"], repo_dir)
    (repo_dir / "payments.py").write_text(
        "from auth import verify_token\n\n"
        "class PaymentGateway:\n"
        "    def charge(self, tok: str, amount: int) -> bool:\n"
        "        if not verify_token(tok):\n"
        "            return False\n"
        "        return amount > 0\n",
        encoding="utf-8",
    )
    git_run(["add", "."], repo_dir)
    git_run(["commit", "-m", "add payments gateway"], repo_dir)

    git_run(["checkout", "main"], repo_dir)

    cfg = RepoConfig(
        name="demo-repo",
        url=str(repo_dir),
        default_branch="main",
        branch_patterns=["main", "feat/*", "fix/*"],
        semantic=False,
    )
    return repo_dir, cfg
