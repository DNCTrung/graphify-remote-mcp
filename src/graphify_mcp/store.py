"""SQLite state registry (branches & auth tokens) and thread-safe LRU graph cache."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import networkx as nx

from graphify_mcp.config import branch_slug, validate_branch_name, validate_repo_name

Role = Literal["read", "write", "admin"]
BranchSource = Literal["git", "upload"]
BranchStatus = Literal["pending", "building", "ready", "error"]


def utc_now_iso() -> str:
    """Return current UTC timestamp as ISO-8601 string."""
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class BranchRecord:
    repo: str
    branch: str
    branch_slug: str
    source: str
    commit_sha: str | None
    status: str
    mode: str | None
    node_count: int
    edge_count: int
    community_count: int
    built_at: str | None
    last_queried_at: str | None
    updated_at: str
    last_error: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "branch": self.branch,
            "branch_slug": self.branch_slug,
            "source": self.source,
            "commit_sha": self.commit_sha,
            "status": self.status,
            "mode": self.mode,
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "community_count": self.community_count,
            "built_at": self.built_at,
            "last_queried_at": self.last_queried_at,
            "updated_at": self.updated_at,
            "last_error": self.last_error,
        }


@dataclass(slots=True)
class TokenRecord:
    id: str
    name: str
    owner: str
    device: str
    token_prefix: str
    token_hash: str
    role: Role
    allowed_repos: list[str] | None
    expires_at: str | None
    revoked_at: str | None
    created_at: str
    last_used_at: str | None
    last_ip: str | None
    last_user_agent: str | None
    use_count: int

    @property
    def is_revoked(self) -> bool:
        return bool(self.revoked_at)

    @property
    def is_expired(self) -> bool:
        if not self.expires_at:
            return False
        try:
            exp = datetime.fromisoformat(self.expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            return datetime.now(UTC) >= exp
        except ValueError:
            return True

    @property
    def status(self) -> str:
        if self.is_revoked:
            return "revoked"
        if self.is_expired:
            return "expired"
        return "active"

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize token record WITHOUT exposing token_hash."""
        return {
            "id": self.id,
            "name": self.name,
            "owner": self.owner,
            "device": self.device,
            "token_prefix": self.token_prefix,
            "role": self.role,
            "allowed_repos": self.allowed_repos if self.allowed_repos is not None else ["*"],
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "last_ip": self.last_ip,
            "last_user_agent": self.last_user_agent,
            "use_count": self.use_count,
            "status": self.status,
        }


def _row_to_branch(row: sqlite3.Row) -> BranchRecord:
    return BranchRecord(
        repo=row["repo"],
        branch=row["branch"],
        branch_slug=row["branch_slug"],
        source=row["source"],
        commit_sha=row["commit_sha"],
        status=row["status"],
        mode=row["mode"],
        node_count=int(row["node_count"] or 0),
        edge_count=int(row["edge_count"] or 0),
        community_count=int(row["community_count"] or 0),
        built_at=row["built_at"],
        last_queried_at=row["last_queried_at"],
        updated_at=row["updated_at"],
        last_error=row["last_error"],
    )


def _row_to_token(row: sqlite3.Row) -> TokenRecord:
    raw_repos = row["allowed_repos"]
    allowed: list[str] | None = None
    if raw_repos is not None:
        parsed = json.loads(raw_repos)
        if isinstance(parsed, list):
            allowed = [str(x) for x in parsed]
    return TokenRecord(
        id=row["id"],
        name=row["name"],
        owner=row["owner"],
        device=row["device"],
        token_prefix=row["token_prefix"],
        token_hash=row["token_hash"],
        role=row["role"],
        allowed_repos=allowed,
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
        created_at=row["created_at"],
        last_used_at=row["last_used_at"],
        last_ip=row["last_ip"],
        last_user_agent=row["last_user_agent"],
        use_count=int(row["use_count"] or 0),
    )


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS branches (
    repo TEXT NOT NULL,
    branch TEXT NOT NULL,
    branch_slug TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'git',
    commit_sha TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    mode TEXT,
    node_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    community_count INTEGER NOT NULL DEFAULT 0,
    built_at TEXT,
    last_queried_at TEXT,
    updated_at TEXT NOT NULL,
    last_error TEXT,
    PRIMARY KEY (repo, branch)
);

CREATE TABLE IF NOT EXISTS tokens (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT '',
    token_prefix TEXT NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL DEFAULT 'read',
    allowed_repos TEXT,
    expires_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    last_ip TEXT,
    last_user_agent TEXT,
    use_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tokens_hash ON tokens(token_hash);
"""

_UNSET: Any = object()


class StateStore:
    """Thread-safe SQLite registry for branch metadata and per-device auth tokens."""

    def __init__(self, db_path: Path, *, usage_debounce_seconds: float = 60.0) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._usage_debounce_seconds = usage_debounce_seconds
        self._last_usage_flush: dict[str, float] = {}
        self._pending_usage_counts: dict[str, int] = {}
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=30.0,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._flush_pending_usage_locked()
            self._conn.close()

    # ------------------------------------------------------------------
    # Branch registry operations
    # ------------------------------------------------------------------

    def upsert_branch(
        self,
        repo: str,
        branch: str,
        *,
        source: str = "git",
        status: str = "pending",
        commit_sha: str | None = None,
        mode: str | None = None,
        node_count: int = 0,
        edge_count: int = 0,
        community_count: int = 0,
        built_at: str | None = None,
        last_error: str | None = None,
    ) -> BranchRecord:
        repo = validate_repo_name(repo)
        branch = validate_branch_name(branch)
        slug = branch_slug(branch)
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO branches (
                    repo, branch, branch_slug, source, commit_sha, status, mode,
                    node_count, edge_count, community_count, built_at, updated_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo, branch) DO UPDATE SET
                    branch_slug = excluded.branch_slug,
                    source = excluded.source,
                    commit_sha = COALESCE(excluded.commit_sha, branches.commit_sha),
                    status = excluded.status,
                    mode = COALESCE(excluded.mode, branches.mode),
                    node_count = excluded.node_count,
                    edge_count = excluded.edge_count,
                    community_count = excluded.community_count,
                    built_at = COALESCE(excluded.built_at, branches.built_at),
                    updated_at = excluded.updated_at,
                    last_error = excluded.last_error
                """,
                (
                    repo,
                    branch,
                    slug,
                    source,
                    commit_sha,
                    status,
                    mode,
                    node_count,
                    edge_count,
                    community_count,
                    built_at,
                    now,
                    last_error,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM branches WHERE repo = ? AND branch = ?",
                (repo, branch),
            ).fetchone()
            assert row is not None
            return _row_to_branch(row)

    def update_branch_status(
        self,
        repo: str,
        branch: str,
        status: str,
        *,
        source: str = "git",
        commit_sha: str | None = None,
        last_error: str | None = None,
    ) -> BranchRecord:
        repo = validate_repo_name(repo)
        branch = validate_branch_name(branch)
        slug = branch_slug(branch)
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO branches (
                    repo, branch, branch_slug, source, commit_sha, status, updated_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo, branch) DO UPDATE SET
                    status = excluded.status,
                    commit_sha = COALESCE(excluded.commit_sha, branches.commit_sha),
                    updated_at = excluded.updated_at,
                    last_error = excluded.last_error
                """,
                (repo, branch, slug, source, commit_sha, status, now, last_error),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM branches WHERE repo = ? AND branch = ?",
                (repo, branch),
            ).fetchone()
            assert row is not None
            return _row_to_branch(row)

    def get_branch(self, repo: str, branch: str) -> BranchRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM branches WHERE repo = ? AND branch = ?",
                (repo, branch),
            ).fetchone()
            return _row_to_branch(row) if row else None

    def list_branches(self, repo: str | None = None) -> list[BranchRecord]:
        with self._lock:
            if repo is not None:
                rows = self._conn.execute(
                    "SELECT * FROM branches WHERE repo = ? ORDER BY branch ASC",
                    (repo,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM branches ORDER BY repo ASC, branch ASC"
                ).fetchall()
            return [_row_to_branch(r) for r in rows]

    def list_known_repos(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT repo FROM branches ORDER BY repo ASC"
            ).fetchall()
            return [str(r["repo"]) for r in rows]

    def delete_branch(self, repo: str, branch: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM branches WHERE repo = ? AND branch = ?",
                (repo, branch),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def touch_branch_queried(self, repo: str, branch: str) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE branches SET last_queried_at = ? WHERE repo = ? AND branch = ?",
                (now, repo, branch),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Auth token operations
    # ------------------------------------------------------------------

    def create_token(
        self,
        *,
        name: str,
        owner: str = "",
        device: str = "",
        token_prefix: str,
        token_hash: str,
        role: Role = "read",
        allowed_repos: list[str] | None = None,
        expires_at: str | None = None,
    ) -> TokenRecord:
        if role not in ("read", "write", "admin"):
            raise ValueError(f"Invalid role: {role!r}")
        token_id = str(uuid.uuid4())
        now = utc_now_iso()
        repos_json = (
            json.dumps(allowed_repos)
            if allowed_repos is not None and allowed_repos != ["*"]
            else None
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tokens (
                    id, name, owner, device, token_prefix, token_hash,
                    role, allowed_repos, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_id,
                    name.strip(),
                    owner.strip(),
                    device.strip(),
                    token_prefix,
                    token_hash,
                    role,
                    repos_json,
                    expires_at,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
            assert row is not None
            return _row_to_token(row)

    def get_token_by_hash(self, token_hash: str) -> TokenRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tokens WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            return _row_to_token(row) if row else None

    def get_token_by_id(self, token_id: str) -> TokenRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
            return _row_to_token(row) if row else None

    def list_tokens(self) -> list[TokenRecord]:
        with self._lock:
            self._flush_pending_usage_locked()
            rows = self._conn.execute(
                "SELECT * FROM tokens ORDER BY created_at DESC"
            ).fetchall()
            return [_row_to_token(r) for r in rows]

    def update_token(
        self,
        token_id: str,
        *,
        name: Any = _UNSET,
        owner: Any = _UNSET,
        device: Any = _UNSET,
        role: Any = _UNSET,
        allowed_repos: Any = _UNSET,
        expires_at: Any = _UNSET,
    ) -> TokenRecord | None:
        updates: list[str] = []
        params: list[Any] = []
        if name is not _UNSET:
            updates.append("name = ?")
            params.append(str(name).strip())
        if owner is not _UNSET:
            updates.append("owner = ?")
            params.append(str(owner).strip())
        if device is not _UNSET:
            updates.append("device = ?")
            params.append(str(device).strip())
        if role is not _UNSET:
            if role not in ("read", "write", "admin"):
                raise ValueError(f"Invalid role: {role!r}")
            updates.append("role = ?")
            params.append(role)
        if allowed_repos is not _UNSET:
            repos_json = (
                json.dumps(allowed_repos)
                if allowed_repos is not None and allowed_repos != ["*"]
                else None
            )
            updates.append("allowed_repos = ?")
            params.append(repos_json)
        if expires_at is not _UNSET:
            updates.append("expires_at = ?")
            params.append(expires_at)
        if not updates:
            return self.get_token_by_id(token_id)
        params.append(token_id)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE tokens SET {', '.join(updates)} WHERE id = ?",
                tuple(params),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_token_by_id(token_id)

    def rotate_token(self, token_id: str, new_prefix: str, new_hash: str) -> TokenRecord | None:
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE tokens
                SET token_prefix = ?, token_hash = ?, revoked_at = NULL
                WHERE id = ?
                """,
                (new_prefix, new_hash, token_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_token_by_id(token_id)

    def revoke_token(self, token_id: str) -> TokenRecord | None:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE tokens SET revoked_at = ? WHERE id = ?",
                (now, token_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_token_by_id(token_id)

    def delete_token(self, token_id: str) -> bool:
        with self._lock:
            self._last_usage_flush.pop(token_id, None)
            self._pending_usage_counts.pop(token_id, None)
            cur = self._conn.execute("DELETE FROM tokens WHERE id = ?", (token_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def record_token_usage(
        self, token_id: str, ip: str | None = None, user_agent: str | None = None
    ) -> None:
        """Record token usage, debouncing SQLite writes to at most once per window."""
        now_mono = time.monotonic()
        with self._lock:
            self._pending_usage_counts[token_id] = self._pending_usage_counts.get(token_id, 0) + 1
            last_flush = self._last_usage_flush.get(token_id, 0.0)
            if last_flush != 0.0 and (now_mono - last_flush) < self._usage_debounce_seconds:
                return
            delta = self._pending_usage_counts.pop(token_id, 0)
            self._last_usage_flush[token_id] = now_mono
            self._conn.execute(
                """
                UPDATE tokens
                SET last_used_at = ?, last_ip = ?, last_user_agent = ?, use_count = use_count + ?
                WHERE id = ?
                """,
                (utc_now_iso(), ip or "", (user_agent or "")[:200], delta, token_id),
            )
            self._conn.commit()

    def _flush_pending_usage_locked(self) -> None:
        if not self._pending_usage_counts:
            return
        now_iso = utc_now_iso()
        for tid, delta in list(self._pending_usage_counts.items()):
            if delta > 0:
                self._conn.execute(
                    "UPDATE tokens SET last_used_at = ?, use_count = use_count + ? WHERE id = ?",
                    (now_iso, delta, tid),
                )
        self._pending_usage_counts.clear()
        self._conn.commit()


class GraphCacheManager:
    """Thread-safe LRU cache of loaded NetworkX graphs with mtime+size hot-reload."""

    def __init__(self, max_contexts: int = 12) -> None:
        self._max_contexts = max(1, int(max_contexts))
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[int, int, nx.Graph, dict[int, list[str]]]] = (
            OrderedDict()
        )

    def get(self, graph_path: Path) -> tuple[nx.Graph, dict[int, list[str]]]:
        """Load or return cached ``(G, communities)`` for ``graph_path``.

        Automatically reloads if the file's ``st_mtime_ns`` or ``st_size`` changes.
        Returns local references so concurrent requests never clobber each other.
        """
        from graphify.serve import _communities_from_graph, _get_trigram_index, _load_graph

        resolved = str(Path(graph_path).resolve())
        with self._lock:
            try:
                st = Path(resolved).stat()
            except FileNotFoundError as exc:
                self._entries.pop(resolved, None)
                raise FileNotFoundError(f"graph.json not found: {resolved}") from exc

            cached = self._entries.get(resolved)
            if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                self._entries.move_to_end(resolved)
                return cached[2], cached[3]

            try:
                G = _load_graph(resolved)
            except SystemExit as exc:
                raise RuntimeError(f"Failed to load graph.json at {resolved}") from exc

            _get_trigram_index(G)
            communities = _communities_from_graph(G)
            self._entries[resolved] = (st.st_mtime_ns, st.st_size, G, communities)
            self._entries.move_to_end(resolved)
            while len(self._entries) > self._max_contexts:
                self._entries.popitem(last=False)
            return G, communities

    def invalidate(self, graph_path: Path) -> None:
        resolved = str(Path(graph_path).resolve())
        with self._lock:
            self._entries.pop(resolved, None)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "cached_count": len(self._entries),
                "max_contexts": self._max_contexts,
                "keys": list(self._entries.keys()),
            }
