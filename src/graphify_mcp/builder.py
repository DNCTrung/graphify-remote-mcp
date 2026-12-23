"""Async build queue with per-branch coalescing and isolated subprocess workers."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from graphify_mcp.config import (
    RepoConfig,
    Settings,
    validate_branch_name,
    validate_repo_name,
)
from graphify_mcp.git_manager import GitManager, scrub_secrets
from graphify_mcp.store import GraphCacheManager, StateStore, utc_now_iso

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BuildResult:
    """Outcome of a queued repository/branch graph build."""

    repo: str
    branch: str
    commit_sha: str | None
    status: str
    mode: str | None
    node_count: int
    edge_count: int
    community_count: int
    error: str | None = None


def _collect_repo_secrets(repo_cfg: RepoConfig | None, settings: Settings) -> list[str]:
    secrets: list[str] = []
    if repo_cfg is not None:
        token = repo_cfg.get_auth_token()
        if token:
            secrets.append(token)
            raw = f"{repo_cfg.auth_username}:{token}"
            secrets.append(base64.b64encode(raw.encode("utf-8")).decode("ascii"))
    if settings.gemini_api_key:
        secrets.append(settings.gemini_api_key)
    if settings.google_api_key:
        secrets.append(settings.google_api_key)
    return secrets


def _parse_worker_summary(stdout_text: str) -> dict[str, Any]:
    lines = [line.strip() for line in stdout_text.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("build_worker exited with empty stdout.")
    last_line = lines[-1]
    data = json.loads(last_line)
    if not isinstance(data, dict):
        raise RuntimeError(f"build_worker returned unexpected JSON: {last_line!r}")
    return data


class BuildManager:
    """Coordinates bounded concurrent subprocess builds with per-branch coalescing."""

    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        git_manager: GitManager,
        cache: GraphCacheManager,
        repos_provider: Callable[[], dict[str, RepoConfig]],
    ) -> None:
        self.settings = settings
        self.store = store
        self.git_manager = git_manager
        self.cache = cache
        self.repos_provider = repos_provider

        self._semaphore = asyncio.Semaphore(max(1, settings.max_concurrent_builds))
        self._branch_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._pending: dict[tuple[str, str], asyncio.Future[BuildResult]] = {}
        self._active: dict[tuple[str, str], str] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def _branch_lock(self, key: tuple[str, str]) -> asyncio.Lock:
        lock = self._branch_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._branch_locks[key] = lock
        return lock

    def enqueue(
        self,
        repo: str,
        branch: str,
        *,
        force: bool = False,
        semantic: bool | None = None,
        fetch: bool = True,
    ) -> asyncio.Future[BuildResult]:
        """Enqueue a build, coalescing duplicate pending requests for the same branch."""
        repo_name = validate_repo_name(repo)
        branch_name = validate_branch_name(branch)
        if repo_name not in self.repos_provider():
            raise KeyError(f"Unknown repository: {repo_name!r}")

        key = (repo_name, branch_name)
        existing = self._pending.get(key)
        if existing is not None and not existing.done():
            return existing

        self.store.update_branch_status(repo_name, branch_name, "pending", source="git")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[BuildResult] = loop.create_future()
        self._pending[key] = future

        task = loop.create_task(
            self._run_build(
                repo_name,
                branch_name,
                future,
                force=force,
                semantic=semantic,
                fetch=fetch,
            ),
            name=f"build:{repo_name}@{branch_name}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return future

    def _build_worker_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if self.settings.gemini_api_key:
            env["GEMINI_API_KEY"] = self.settings.gemini_api_key
        if self.settings.google_api_key:
            env["GOOGLE_API_KEY"] = self.settings.google_api_key
        if self.settings.gemini_model:
            env["GRAPHIFY_GEMINI_MODEL"] = self.settings.gemini_model
        return env

    async def _run_build(
        self,
        repo: str,
        branch: str,
        future: asyncio.Future[BuildResult],
        *,
        force: bool,
        semantic: bool | None,
        fetch: bool,
    ) -> None:
        key = (repo, branch)
        lock = self._branch_lock(key)
        new_sha: str | None = None
        repo_cfg: RepoConfig | None = None

        try:
            async with self._semaphore, lock:
                # Transition from pending -> active so subsequent pushes queue a fresh build.
                if self._pending.get(key) is future:
                    self._pending.pop(key, None)
                self._active[key] = utc_now_iso()

                repo_cfg = self.repos_provider().get(repo)
                if repo_cfg is None:
                    raise KeyError(f"Unknown repository: {repo!r}")

                self.store.update_branch_status(repo, branch, "building", source="git")

                if fetch:
                    await self.git_manager.ensure_bare_repo(repo_cfg)

                worktree, new_sha = await self.git_manager.sync_worktree(repo_cfg, branch)

                prev_rec = self.store.get_branch(repo, branch)
                prev_sha = prev_rec.commit_sha if prev_rec else None

                out_dir = self.settings.graph_dir(repo, branch)
                out_dir.mkdir(parents=True, exist_ok=True)
                graph_json_path = out_dir / "graph.json"

                seed_dir: str | None = None
                diff_base: str | None = prev_sha
                if not graph_json_path.is_file() and branch != repo_cfg.default_branch:
                    default_graph = self.settings.graph_json_path(repo, repo_cfg.default_branch)
                    if default_graph.is_file():
                        seed_dir = str(
                            self.settings.graph_dir(repo, repo_cfg.default_branch)
                        )
                        default_rec = self.store.get_branch(repo, repo_cfg.default_branch)
                        if default_rec and default_rec.commit_sha:
                            diff_base = default_rec.commit_sha

                changed_files: list[str] = []
                if diff_base and diff_base != new_sha:
                    changed_files = await self.git_manager.diff_files(
                        repo_cfg, diff_base, new_sha
                    )

                use_semantic = repo_cfg.semantic if semantic is None else bool(semantic)

                cmd: list[str] = [
                    sys.executable,
                    "-m",
                    "graphify_mcp.build_worker",
                    "--worktree",
                    str(worktree),
                    "--out-dir",
                    str(out_dir),
                    "--commit-sha",
                    new_sha,
                    "--label",
                    f"{repo}@{branch}",
                ]
                if seed_dir:
                    cmd.extend(["--seed-dir", seed_dir])
                if changed_files:
                    cmd.extend(["--changed-files-json", json.dumps(changed_files)])
                if use_semantic:
                    cmd.append("--semantic")
                if force:
                    cmd.append("--force")
                for pat in repo_cfg.exclude:
                    cmd.extend(["--exclude", pat])

                secrets = _collect_repo_secrets(repo_cfg, self.settings)
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    env=self._build_worker_env(),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                timeout = max(1, int(self.settings.build_timeout_seconds))
                try:
                    stdout_b, stderr_b = await asyncio.wait_for(
                        proc.communicate(),
                        timeout=float(timeout),
                    )
                except TimeoutError as exc:
                    proc.kill()
                    with contextlib.suppress(ProcessLookupError):
                        await proc.wait()
                    raise TimeoutError(
                        f"Build timed out after {timeout}s for {repo}@{branch}."
                    ) from exc

                stdout_text = stdout_b.decode("utf-8", errors="replace")
                stderr_text = stderr_b.decode("utf-8", errors="replace")

                if proc.returncode != 0:
                    tail = scrub_secrets(stderr_text.strip(), secrets)[-1500:]
                    raise RuntimeError(
                        f"build_worker failed (rc={proc.returncode}): {tail}"
                    )

                summary = _parse_worker_summary(stdout_text)
                node_count = int(summary.get("nodes", 0))
                edge_count = int(summary.get("edges", 0))
                community_count = int(summary.get("communities", 0))
                mode = str(summary.get("mode", "ast"))

                self.store.upsert_branch(
                    repo,
                    branch,
                    source="git",
                    status="ready",
                    commit_sha=new_sha,
                    mode=mode,
                    node_count=node_count,
                    edge_count=edge_count,
                    community_count=community_count,
                    built_at=utc_now_iso(),
                    last_error=None,
                )
                self.cache.invalidate(graph_json_path)

                result = BuildResult(
                    repo=repo,
                    branch=branch,
                    commit_sha=new_sha,
                    status="ready",
                    mode=mode,
                    node_count=node_count,
                    edge_count=edge_count,
                    community_count=community_count,
                    error=None,
                )
                if not future.done():
                    future.set_result(result)
        except asyncio.CancelledError:
            if not future.done():
                future.cancel()
            raise
        except Exception as exc:
            secrets = _collect_repo_secrets(repo_cfg, self.settings)
            msg = scrub_secrets(str(exc), secrets)[:2000]
            logger.warning("Build failed for %s@%s: %s", repo, branch, msg)
            self.store.update_branch_status(
                repo,
                branch,
                "error",
                source="git",
                commit_sha=new_sha,
                last_error=msg,
            )
            result = BuildResult(
                repo=repo,
                branch=branch,
                commit_sha=new_sha,
                status="error",
                mode=None,
                node_count=0,
                edge_count=0,
                community_count=0,
                error=msg,
            )
            if not future.done():
                future.set_result(result)
        finally:
            self._active.pop(key, None)
            if self._pending.get(key) is future:
                self._pending.pop(key, None)

    async def delete_branch(self, repo: str, branch: str) -> bool:
        """Remove worktree, graph artifacts, cache entry, and registry record for a branch."""
        repo_name = validate_repo_name(repo)
        branch_name = validate_branch_name(branch)
        repo_cfg = self.repos_provider().get(repo_name)
        if repo_cfg is not None:
            await self.git_manager.remove_worktree(repo_cfg, branch_name)
        self.cache.invalidate(self.settings.graph_json_path(repo_name, branch_name))
        shutil.rmtree(self.settings.graph_root_dir(repo_name, branch_name), ignore_errors=True)
        return self.store.delete_branch(repo_name, branch_name)

    async def shutdown(self) -> None:
        """Cancel and await any active or pending background build tasks."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._active.clear()
        self._pending.clear()

    def queue_stats(self) -> dict[str, Any]:
        """Return active and pending build queue statistics."""
        return {
            "active_builds": [
                {"repo": r, "branch": b, "started_at": started}
                for (r, b), started in self._active.items()
            ],
            "pending_builds": [
                {"repo": r, "branch": b} for (r, b) in self._pending
            ],
            "max_concurrent": self.settings.max_concurrent_builds,
        }
