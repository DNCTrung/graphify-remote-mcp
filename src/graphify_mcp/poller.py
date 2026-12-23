"""Periodic git repository poller with branch discovery and TTL auto-pruning."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from graphify_mcp.builder import BuildManager
from graphify_mcp.config import RepoConfig, Settings
from graphify_mcp.git_manager import GitManager, scrub_secrets
from graphify_mcp.store import StateStore, utc_now_iso

logger = logging.getLogger(__name__)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


def _latest_timestamp(*values: str | None) -> datetime | None:
    parsed = [dt for v in values if (dt := _parse_iso(v)) is not None]
    return max(parsed) if parsed else None


class RepoPoller:
    """Background loop that fetches repos, queues changed branches, and prunes stale ones."""

    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        git_manager: GitManager,
        build_manager: BuildManager,
        repos_provider: Callable[[], dict[str, RepoConfig]],
    ) -> None:
        self.settings = settings
        self.store = store
        self.git_manager = git_manager
        self.build_manager = build_manager
        self.repos_provider = repos_provider

        self.last_poll_at: str | None = None
        self.next_poll_at: str | None = None
        self.last_error: str | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start the background polling task if enabled and not already running."""
        if self.settings.poll_interval_seconds <= 0 or self.is_running:
            return
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._loop(), name="repo-poller")

    async def stop(self) -> None:
        """Stop the background polling task cleanly."""
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _loop(self) -> None:
        interval = max(1, int(self.settings.poll_interval_seconds))
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = scrub_secrets(str(exc), ())[:1000]
                logger.warning("Poller iteration failed: %s", self.last_error)

            next_dt = datetime.now(UTC) + timedelta(seconds=interval)
            self.next_poll_at = next_dt.isoformat()
            await asyncio.sleep(interval)

    async def poll_once(self) -> dict[str, Any]:
        """Poll all configured repositories once and enqueue needed builds/prunes."""
        now = datetime.now(UTC)
        repos_polled = 0
        builds_enqueued = 0
        branches_pruned = 0
        errors: list[str] = []

        for repo_cfg in list(self.repos_provider().values()):
            repos_polled += 1
            secrets: list[str] = []
            token = repo_cfg.get_auth_token()
            if token:
                secrets.append(token)
                raw = f"{repo_cfg.auth_username}:{token}"
                secrets.append(base64.b64encode(raw.encode("utf-8")).decode("ascii"))
            try:
                await self.git_manager.ensure_bare_repo(repo_cfg)
                remote_branches = await self.git_manager.list_remote_branches(repo_cfg)
                existing = {r.branch: r for r in self.store.list_branches(repo_cfg.name)}

                for branch, sha in remote_branches.items():
                    rec = existing.get(branch)
                    if rec is None or rec.commit_sha != sha or rec.status == "error":
                        self.build_manager.enqueue(repo_cfg.name, branch, fetch=False)
                        builds_enqueued += 1

                ttl_days = (
                    repo_cfg.ttl_days
                    if repo_cfg.ttl_days is not None
                    else self.settings.branch_ttl_days
                )
                for branch, rec in existing.items():
                    if rec.source != "git" or branch == repo_cfg.default_branch:
                        continue
                    if branch not in remote_branches:
                        await self.build_manager.delete_branch(repo_cfg.name, branch)
                        branches_pruned += 1
                        continue
                    if ttl_days > 0:
                        last_ts = _latest_timestamp(
                            rec.last_queried_at, rec.built_at, rec.updated_at
                        )
                        if last_ts is not None and (now - last_ts) > timedelta(days=ttl_days):
                            await self.build_manager.delete_branch(repo_cfg.name, branch)
                            branches_pruned += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                msg = scrub_secrets(f"{repo_cfg.name}: {exc}", secrets)[:1000]
                logger.warning("Failed to poll repo %s: %s", repo_cfg.name, msg)
                errors.append(msg)

        self.last_poll_at = utc_now_iso()
        self.last_error = "; ".join(errors) if errors else None
        return {
            "repos_polled": repos_polled,
            "builds_enqueued": builds_enqueued,
            "branches_pruned": branches_pruned,
            "errors": errors,
        }

    def stats(self) -> dict[str, Any]:
        """Return poller status and scheduling metadata."""
        return {
            "enabled": self.settings.poll_interval_seconds > 0,
            "interval_seconds": self.settings.poll_interval_seconds,
            "last_poll_at": self.last_poll_at,
            "next_poll_at": self.next_poll_at,
            "last_error": self.last_error,
        }
