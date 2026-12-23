"""Async git manager for bare mirrors, branch discovery, and detached worktrees."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fnmatch
import logging
import os
import re
import shutil
from collections.abc import Iterable, Sequence
from pathlib import Path

from graphify_mcp.config import RepoConfig, Settings, validate_branch_name

logger = logging.getLogger(__name__)

_BASIC_AUTH_RE = re.compile(r"(Authorization:\s*Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE)
_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")


class GitError(RuntimeError):
    """Raised when a git subprocess fails, with credentials scrubbed."""


def scrub_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Redact raw secrets and HTTP Basic Authorization headers from text."""
    result = text or ""
    for secret in secrets:
        if secret:
            result = result.replace(secret, "***")
    result = _BASIC_AUTH_RE.sub(r"\1***", result)
    return result


def _is_http_url(url: str) -> bool:
    lowered = (url or "").strip().lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


class GitManager:
    """Manages bare git clones and per-branch detached worktrees."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _build_env(self, repo_cfg: RepoConfig | None = None) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env.pop("GIT_ASKPASS", None)
        env.pop("SSH_ASKPASS", None)
        if repo_cfg and repo_cfg.ssh_key_path:
            key_path = str(Path(repo_cfg.ssh_key_path))
            env["GIT_SSH_COMMAND"] = (
                f'ssh -i "{key_path}" -o StrictHostKeyChecking=accept-new -o BatchMode=yes'
            )
        return env

    def _auth_args_and_secrets(self, repo_cfg: RepoConfig) -> tuple[list[str], list[str]]:
        token = repo_cfg.get_auth_token()
        if not token:
            return [], []
        raw_creds = f"{repo_cfg.auth_username}:{token}"
        b64_creds = base64.b64encode(raw_creds.encode("utf-8")).decode("ascii")
        secrets = [token, b64_creds]
        if not _is_http_url(repo_cfg.url):
            return [], secrets
        header = f"Authorization: Basic {b64_creds}"
        return ["-c", f"http.extraHeader={header}"], secrets

    async def _run_git(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        secrets: Iterable[str] = (),
        check: bool = True,
        timeout: float = 300.0,
    ) -> tuple[int, str, str]:
        secret_list = tuple(s for s in secrets if s)
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError as exc:
            proc.kill()
            with contextlib.suppress(ProcessLookupError):
                await proc.wait()
            cmd_preview = scrub_secrets("git " + " ".join(args), secret_list)
            raise GitError(f"git command timed out after {timeout:.0f}s: {cmd_preview}") from exc

        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")
        rc = proc.returncode if proc.returncode is not None else 1

        if check and rc != 0:
            safe_err = scrub_secrets((stderr or stdout).strip(), secret_list)
            safe_cmd = scrub_secrets("git " + " ".join(args), secret_list)
            raise GitError(f"git failed (rc={rc}): {safe_cmd}\n{safe_err}".strip())
        return rc, stdout, stderr

    async def ensure_bare_repo(self, repo_cfg: RepoConfig) -> Path:
        """Clone (if missing) and fetch all branches into the bare mirror."""
        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        bare_dir.parent.mkdir(parents=True, exist_ok=True)
        env = self._build_env(repo_cfg)
        auth_args, secrets = self._auth_args_and_secrets(repo_cfg)
        refspec = "+refs/heads/*:refs/heads/*"

        if not (bare_dir / "HEAD").is_file():
            if bare_dir.exists():
                shutil.rmtree(bare_dir, ignore_errors=True)
            await self._run_git(
                [*auth_args, "clone", "--bare", repo_cfg.url, str(bare_dir)],
                env=env,
                secrets=secrets,
            )
            await self._run_git(
                ["-C", str(bare_dir), "config", "remote.origin.fetch", refspec],
                env=env,
                secrets=secrets,
            )
        else:
            rc, current_url, _ = await self._run_git(
                ["-C", str(bare_dir), "remote", "get-url", "origin"],
                env=env,
                secrets=secrets,
                check=False,
            )
            if rc != 0:
                await self._run_git(
                    ["-C", str(bare_dir), "remote", "add", "origin", repo_cfg.url],
                    env=env,
                    secrets=secrets,
                )
            elif current_url.strip() != repo_cfg.url:
                await self._run_git(
                    ["-C", str(bare_dir), "remote", "set-url", "origin", repo_cfg.url],
                    env=env,
                    secrets=secrets,
                )
            await self._run_git(
                ["-C", str(bare_dir), "config", "remote.origin.fetch", refspec],
                env=env,
                secrets=secrets,
            )

        await self._run_git(
            [*auth_args, "-C", str(bare_dir), "fetch", "--prune", "origin", refspec],
            env=env,
            secrets=secrets,
        )
        return bare_dir

    async def list_remote_branches(self, repo_cfg: RepoConfig) -> dict[str, str]:
        """List branches in the bare mirror matching ``repo_cfg.branch_patterns``."""
        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        env = self._build_env(repo_cfg)
        _, secrets = self._auth_args_and_secrets(repo_cfg)

        _, stdout, _ = await self._run_git(
            [
                "-C",
                str(bare_dir),
                "for-each-ref",
                "--format=%(refname:short) %(objectname)",
                "refs/heads/",
            ],
            env=env,
            secrets=secrets,
        )
        branches: dict[str, str] = {}
        patterns = repo_cfg.branch_patterns
        for line in stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            parts = stripped.split(None, 1)
            if len(parts) != 2:
                continue
            name, sha = parts
            if not patterns or any(fnmatch.fnmatchcase(name, pat) for pat in patterns):
                branches[name] = sha
        return branches

    async def resolve_branch_sha(self, repo_cfg: RepoConfig, branch: str) -> str | None:
        """Resolve a branch name to its commit SHA, or ``None`` if absent."""
        validated = validate_branch_name(branch)
        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        env = self._build_env(repo_cfg)
        _, secrets = self._auth_args_and_secrets(repo_cfg)

        rc, stdout, _ = await self._run_git(
            [
                "-C",
                str(bare_dir),
                "rev-parse",
                "--verify",
                f"refs/heads/{validated}^{{commit}}",
            ],
            env=env,
            secrets=secrets,
            check=False,
        )
        if rc != 0:
            return None
        sha = stdout.strip()
        return sha or None

    async def sync_worktree(self, repo_cfg: RepoConfig, branch: str) -> tuple[Path, str]:
        """Create or update a detached worktree at the branch's current commit."""
        validated = validate_branch_name(branch)
        sha = await self.resolve_branch_sha(repo_cfg, validated)
        if not sha:
            raise GitError(f"Branch {validated!r} not found in repository {repo_cfg.name!r}.")

        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        wt = self.settings.worktree_dir(repo_cfg.name, validated)
        wt.parent.mkdir(parents=True, exist_ok=True)
        env = self._build_env(repo_cfg)
        _, secrets = self._auth_args_and_secrets(repo_cfg)

        if not (wt / ".git").exists():
            if wt.exists():
                shutil.rmtree(wt, ignore_errors=True)
            await self._run_git(
                ["-C", str(bare_dir), "worktree", "prune"],
                env=env,
                secrets=secrets,
                check=False,
            )
            await self._run_git(
                ["-C", str(bare_dir), "worktree", "add", "--detach", "--force", str(wt), sha],
                env=env,
                secrets=secrets,
            )
        else:
            await self._run_git(
                ["-C", str(wt), "checkout", "--detach", "--force", sha],
                env=env,
                secrets=secrets,
            )
            await self._run_git(
                ["-C", str(wt), "clean", "-fd"],
                env=env,
                secrets=secrets,
            )
        return wt, sha

    async def diff_files(self, repo_cfg: RepoConfig, base_sha: str, head_sha: str) -> list[str]:
        """Return changed relative POSIX paths between two commits, or ``[]`` on failure."""
        base = (base_sha or "").strip()
        head = (head_sha or "").strip()
        if not base or not head or base == head:
            return []
        if not _SHA_RE.match(base) or not _SHA_RE.match(head):
            return []

        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        env = self._build_env(repo_cfg)
        _, secrets = self._auth_args_and_secrets(repo_cfg)

        rc, stdout, _ = await self._run_git(
            ["-C", str(bare_dir), "diff", "--name-only", f"{base}..{head}"],
            env=env,
            secrets=secrets,
            check=False,
        )
        if rc != 0:
            return []
        return [
            line.strip().replace("\\", "/")
            for line in stdout.splitlines()
            if line.strip()
        ]

    async def remove_worktree(self, repo_cfg: RepoConfig, branch: str) -> None:
        """Remove a branch worktree directory and prune stale git worktree metadata."""
        validated = validate_branch_name(branch)
        bare_dir = self.settings.bare_repo_dir(repo_cfg.name)
        wt = self.settings.worktree_dir(repo_cfg.name, validated)
        env = self._build_env(repo_cfg)
        _, secrets = self._auth_args_and_secrets(repo_cfg)

        if (bare_dir / "HEAD").is_file():
            await self._run_git(
                ["-C", str(bare_dir), "worktree", "remove", "--force", str(wt)],
                env=env,
                secrets=secrets,
                check=False,
            )
        shutil.rmtree(wt, ignore_errors=True)
        if (bare_dir / "HEAD").is_file():
            await self._run_git(
                ["-C", str(bare_dir), "worktree", "prune"],
                env=env,
                secrets=secrets,
                check=False,
            )
