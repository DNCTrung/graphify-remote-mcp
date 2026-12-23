"""Configuration, validation, and storage path helpers."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SLUG_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def validate_repo_name(name: str) -> str:
    """Validate repository identifier to prevent path traversal."""
    cleaned = (name or "").strip()
    if not cleaned or ".." in cleaned or not _REPO_NAME_RE.match(cleaned):
        raise ValueError(
            f"Invalid repo name {name!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ without '..'."
        )
    return cleaned


def validate_branch_name(branch: str) -> str:
    """Validate git branch name against traversal and illegal ref characters."""
    cleaned = (branch or "").strip()
    if not cleaned:
        raise ValueError("Branch name must not be empty.")
    if len(cleaned) > 200:
        raise ValueError("Branch name is too long (max 200 characters).")
    if cleaned.startswith("-") or cleaned.startswith("/") or cleaned.endswith("/"):
        raise ValueError(f"Invalid branch name {branch!r}.")
    if cleaned.endswith(".lock") or cleaned.endswith("."):
        raise ValueError(f"Invalid branch name {branch!r}.")
    if ".." in cleaned or "//" in cleaned or "@{" in cleaned:
        raise ValueError(f"Invalid branch name {branch!r}.")
    if any(ch in cleaned for ch in ("\\", " ", "~", "^", ":", "?", "*", "[")):
        raise ValueError(f"Invalid branch name {branch!r}.")
    if _CONTROL_CHAR_RE.search(cleaned):
        raise ValueError(f"Invalid branch name {branch!r}: contains control characters.")
    if any(part.startswith(".") or part == "" for part in cleaned.split("/")):
        raise ValueError(f"Invalid branch name {branch!r}: illegal path segment.")
    return cleaned


def branch_slug(branch: str) -> str:
    """Map a validated branch name to a deterministic, collision-free directory slug."""
    validated = validate_branch_name(branch)
    digest = hashlib.sha256(validated.encode("utf-8")).hexdigest()[:10]
    safe = _SLUG_SAFE_RE.sub("-", validated).strip("-._")
    if not safe:
        safe = "branch"
    safe = safe[:48]
    return f"{safe}__{digest}"


class RepoConfig(BaseModel):
    """Configuration for a git-backed repository."""

    name: str
    url: str
    default_branch: str = "main"
    auth_env: str | None = None
    auth_username: str = "x-access-token"
    ssh_key_path: str | None = None
    branch_patterns: list[str] = Field(
        default_factory=lambda: ["main", "master", "develop", "feat/*", "fix/*"]
    )
    semantic: bool = False
    exclude: list[str] = Field(default_factory=list)
    ttl_days: int | None = None

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return validate_repo_name(v)

    @field_validator("default_branch")
    @classmethod
    def _check_default_branch(cls, v: str) -> str:
        return validate_branch_name(v)

    def get_auth_token(self) -> str | None:
        """Read the HTTPS PAT from the configured environment variable, if set."""
        if not self.auth_env:
            return None
        token = os.environ.get(self.auth_env, "").strip()
        return token or None


class Settings(BaseSettings):
    """Application settings loaded from environment variables / `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(default="0.0.0.0", alias="GRAPHIFY_HOST")
    port: int = Field(default=8080, alias="GRAPHIFY_PORT")
    data_dir: Path = Field(default=Path("./data"), alias="DATA_DIR")
    repos_config: Path = Field(default=Path("./repos.yaml"), alias="REPOS_CONFIG")

    domain: str = Field(default="localhost", alias="GRAPHIFY_DOMAIN")
    allowed_hosts: str = Field(default="", alias="GRAPHIFY_ALLOWED_HOSTS")

    admin_key: str = Field(default="", alias="GRAPHIFY_ADMIN_KEY")
    legacy_api_key: str = Field(default="", alias="GRAPHIFY_MCP_API_KEY")
    webhook_secret: str = Field(default="", alias="WEBHOOK_SECRET")

    poll_interval_seconds: int = Field(default=300, alias="POLL_INTERVAL_SECONDS")
    branch_ttl_days: int = Field(default=14, alias="BRANCH_TTL_DAYS")
    max_concurrent_builds: int = Field(default=2, alias="MAX_CONCURRENT_BUILDS")
    build_timeout_seconds: int = Field(default=300, alias="BUILD_TIMEOUT_SECONDS")
    max_cached_graphs: int = Field(default=12, alias="MAX_CACHED_GRAPHS")
    max_upload_mb: int = Field(default=50, alias="MAX_UPLOAD_MB")
    default_repo: str | None = Field(default=None, alias="DEFAULT_REPO")

    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    google_api_key: str | None = Field(default=None, alias="GOOGLE_API_KEY")
    gemini_model: str | None = Field(default=None, alias="GRAPHIFY_GEMINI_MODEL")

    session_ttl_seconds: int = Field(default=43200, alias="SESSION_TTL_SECONDS")
    cookie_secure: bool | None = Field(default=None, alias="COOKIE_SECURE")

    @property
    def effective_admin_key(self) -> str:
        """Return GRAPHIFY_ADMIN_KEY, falling back to legacy GRAPHIFY_MCP_API_KEY."""
        return (self.admin_key or self.legacy_api_key or "").strip()

    @property
    def effective_gemini_key(self) -> str | None:
        """Return configured Gemini API key (either GEMINI_API_KEY or GOOGLE_API_KEY)."""
        key = (self.gemini_api_key or self.google_api_key or "").strip()
        return key or None

    @property
    def effective_cookie_secure(self) -> bool:
        """Auto-disable Secure flag on localhost/127.0.0.1 unless explicitly overridden."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.domain.lower() not in ("localhost", "127.0.0.1", "::1")

    @property
    def effective_allowed_hosts(self) -> list[str] | None:
        """Return Host allowlist for MCP DNS-rebinding protection, or None to disable."""
        raw = self.allowed_hosts.strip()
        if raw == "*":
            return None
        hosts: set[str] = {
            "localhost",
            "127.0.0.1",
            "testserver",
            "localhost:8080",
            "127.0.0.1:8080",
        }
        domain = self.domain.strip()
        if domain:
            hosts.add(domain)
            hosts.add(f"{domain}:443")
            hosts.add(f"{domain}:80")
            hosts.add(f"{domain}:{self.port}")
        if raw:
            for item in raw.split(","):
                cleaned = item.strip()
                if cleaned:
                    hosts.add(cleaned)
        return sorted(hosts)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "state.db"

    def bare_repo_dir(self, repo: str) -> Path:
        return self.data_dir / "bare" / f"{validate_repo_name(repo)}.git"

    def worktree_dir(self, repo: str, branch: str) -> Path:
        return self.data_dir / "worktrees" / validate_repo_name(repo) / branch_slug(branch)

    def graph_root_dir(self, repo: str, branch: str) -> Path:
        return self.data_dir / "graphs" / validate_repo_name(repo) / branch_slug(branch)

    def graph_dir(self, repo: str, branch: str) -> Path:
        return self.graph_root_dir(repo, branch) / "graphify-out"

    def graph_json_path(self, repo: str, branch: str) -> Path:
        return self.graph_dir(repo, branch) / "graph.json"

    def report_path(self, repo: str, branch: str) -> Path:
        return self.graph_dir(repo, branch) / "GRAPH_REPORT.md"

    def ensure_dirs(self) -> None:
        """Create required persistent storage directories."""
        for sub in ("bare", "worktrees", "graphs"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)


def load_repos_config(path: Path) -> tuple[str | None, dict[str, RepoConfig]]:
    """Load repository definitions from YAML.

    Returns ``(default_repo, repos_dict)``. Returns ``(None, {})`` when the file
    does not exist yet so the server can still boot in upload-only mode.
    """
    if not path.is_file():
        return None, {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"repos config {path} must be a YAML mapping.")
    default_repo = raw.get("default_repo")
    if default_repo is not None:
        default_repo = validate_repo_name(str(default_repo))
    raw_repos = raw.get("repos") or {}
    if not isinstance(raw_repos, dict):
        raise ValueError(f"'repos' in {path} must be a mapping.")
    repos: dict[str, RepoConfig] = {}
    for repo_name, cfg in raw_repos.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"Repository entry {repo_name!r} must be a mapping.")
        data = dict(cfg)
        data["name"] = str(repo_name)
        rc = RepoConfig.model_validate(data)
        repos[rc.name] = rc
    if default_repo is None and repos:
        default_repo = next(iter(repos))
    return default_repo, repos
