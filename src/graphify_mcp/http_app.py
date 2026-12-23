"""Starlette HTTP application wiring MCP Streamable HTTP, webhooks, REST API, and Web UI."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from graphify_mcp import __version__
from graphify_mcp.auth import (
    SESSION_COOKIE_NAME,
    AuthMiddleware,
    AuthPrincipal,
    ScopeContextMiddleware,
    create_session_cookie,
    current_principal,
    generate_token,
    verify_token_string,
)
from graphify_mcp.builder import BuildManager
from graphify_mcp.config import (
    RepoConfig,
    Settings,
    load_repos_config,
    validate_branch_name,
    validate_repo_name,
)
from graphify_mcp.git_manager import GitManager
from graphify_mcp.mcp_server import build_mcp_server
from graphify_mcp.poller import RepoPoller
from graphify_mcp.store import GraphCacheManager, Role, StateStore, utc_now_iso

logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_ZERO_SHA = "0" * 40
_VALID_ROLES = ("read", "write", "admin")


class _MCPASGIApp:
    """Raw-ASGI wrapper forwarding ``/mcp`` traffic straight to the session manager."""

    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        self._manager = manager

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await self._manager.handle_request(scope, receive, send)


def _normalize_repo_url(url: str) -> str:
    cleaned = (url or "").strip().lower().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    # Normalize SCP-style git@host:owner/repo -> host/owner/repo
    if cleaned.startswith("git@") and ":" in cleaned:
        host_part, _, path_part = cleaned[4:].partition(":")
        return f"{host_part}/{path_part.lstrip('/')}"
    for prefix in ("https://", "http://", "ssh://", "git://"):
        if cleaned.startswith(prefix):
            rest = cleaned[len(prefix) :]
            if "@" in rest.split("/", 1)[0]:
                _, _, rest = rest.partition("@")
            return rest
    return cleaned


def _match_webhook_repo(
    repos: dict[str, RepoConfig], candidate_urls: list[str], full_name: str | None = None
) -> RepoConfig | None:
    norm_candidates = {_normalize_repo_url(u) for u in candidate_urls if u}
    norm_full = (full_name or "").strip().lower().strip("/")
    for cfg in repos.values():
        cfg_norm = _normalize_repo_url(cfg.url)
        if cfg_norm in norm_candidates:
            return cfg
        if norm_full and (cfg_norm.endswith(f"/{norm_full}") or cfg_norm == norm_full):
            return cfg
    return None


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def _compute_community_count(nodes: list[Any]) -> int:
    comms: set[Any] = set()
    for node in nodes:
        if isinstance(node, dict) and node.get("community") is not None:
            comms.add(node["community"])
    return len(comms)


def _expires_at_from_days(days: Any) -> str | None:
    if days is None or days == "":
        return None
    if isinstance(days, bool):
        raise ValueError("expires_in_days must be a positive number.")
    parsed = float(days)
    if parsed <= 0:
        raise ValueError("expires_in_days must be greater than 0.")
    return (datetime.now(UTC) + timedelta(days=parsed)).isoformat()


def _parse_allowed_repos(raw: Any) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        raise ValueError("allowed_repos must be a list of repo names or '*'.")
    if not items or "*" in items:
        return None
    return [validate_repo_name(name) for name in items]


def _client_ip_and_ua(request: Request) -> tuple[str | None, str | None]:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        ip = forwarded.split(",", 1)[0].strip()
    elif request.client is not None:
        ip = request.client.host
    else:
        ip = None
    ua = request.headers.get("user-agent")
    return ip, ua


def _require_principal() -> AuthPrincipal:
    principal = current_principal.get()
    assert principal is not None, "AuthMiddleware must bind current_principal."
    return principal


def create_app(
    settings: Settings | None = None,
    *,
    store: StateStore | None = None,
    repos_override: tuple[str | None, dict[str, RepoConfig]] | None = None,
) -> Starlette:
    """Create and configure the Graphify Remote MCP Starlette ASGI application."""
    cfg = settings or Settings()
    cfg.ensure_dirs()

    owns_store = store is None
    state_store = store if store is not None else StateStore(cfg.db_path)
    cache = GraphCacheManager(max_contexts=cfg.max_cached_graphs)
    git_manager = GitManager(cfg)

    def _repos_provider() -> dict[str, RepoConfig]:
        if repos_override is not None:
            default_name, repos_map = repos_override
            if default_name and default_name in repos_map:
                ordered: dict[str, RepoConfig] = {default_name: repos_map[default_name]}
                for k, v in repos_map.items():
                    if k != default_name:
                        ordered[k] = v
                return ordered
            return dict(repos_map)
        try:
            default_name, repos_map = load_repos_config(cfg.repos_config)
        except Exception as exc:
            logger.warning("Failed to load repos config %s: %s", cfg.repos_config, exc)
            return {}
        if default_name and default_name in repos_map:
            ordered = {default_name: repos_map[default_name]}
            for k, v in repos_map.items():
                if k != default_name:
                    ordered[k] = v
            return ordered
        return repos_map

    build_manager = BuildManager(cfg, state_store, git_manager, cache, _repos_provider)
    poller = RepoPoller(cfg, state_store, git_manager, build_manager, _repos_provider)
    mcp_server = build_mcp_server(cfg, state_store, cache, build_manager, _repos_provider)

    allowed_hosts = cfg.effective_allowed_hosts
    if allowed_hosts is None:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    else:
        security = TransportSecuritySettings(allowed_hosts=allowed_hosts)

    manager = StreamableHTTPSessionManager(
        app=mcp_server,
        json_response=False,
        stateless=False,
        security_settings=security,
        session_idle_timeout=1800,
    )

    started_at = time.monotonic()

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        async with manager.run():
            poller.start()
            try:
                yield
            finally:
                await poller.stop()
                await build_manager.shutdown()
                if owns_store:
                    state_store.close()

    # ------------------------------------------------------------------
    # Public & UI routes
    # ------------------------------------------------------------------

    async def root_redirect(_request: Request) -> Response:
        return RedirectResponse(url="/ui", status_code=302)

    async def ui_index(_request: Request) -> Response:
        index_path = _STATIC_DIR / "index.html"
        if not index_path.is_file():
            return PlainTextResponse("Web UI not built.", status_code=404)
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    async def ui_asset(request: Request) -> Response:
        rel = request.path_params.get("asset", "")
        if not rel or "\x00" in rel:
            return PlainTextResponse("Not found", status_code=404)
        static_root = _STATIC_DIR.resolve()
        candidate = (static_root / rel).resolve()
        try:
            candidate.relative_to(static_root)
        except ValueError:
            return PlainTextResponse("Forbidden", status_code=403)
        if not candidate.is_file():
            return PlainTextResponse("Not found", status_code=404)
        media_type, _ = mimetypes.guess_type(str(candidate))
        return FileResponse(candidate, media_type=media_type or "application/octet-stream")

    async def health(_request: Request) -> Response:
        return JSONResponse({"status": "ok", "version": __version__})

    # ------------------------------------------------------------------
    # Webhook routes (HMAC / shared-secret verified)
    # ------------------------------------------------------------------

    async def webhook_github(request: Request) -> Response:
        secret = (cfg.webhook_secret or "").strip()
        if not secret:
            return JSONResponse({"error": "webhook secret not configured"}, status_code=401)

        body = await request.body()
        sig_header = request.headers.get("x-hub-signature-256", "").strip()
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if not sig_header or not hmac.compare_digest(sig_header, expected):
            return JSONResponse({"error": "invalid signature"}, status_code=401)

        event = request.headers.get("x-github-event", "").strip().lower()
        if event == "ping":
            return JSONResponse({"status": "pong"}, status_code=200)
        if event != "push":
            return JSONResponse({"status": "ignored", "event": event}, status_code=202)

        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)

        ref = str(payload.get("ref") or "")
        if not ref.startswith("refs/heads/"):
            return JSONResponse({"status": "ignored", "reason": "non-branch ref"}, status_code=202)
        branch_raw = ref[len("refs/heads/") :]
        try:
            branch = validate_branch_name(branch_raw)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        repo_info = payload.get("repository") or {}
        candidates = [
            str(repo_info.get("clone_url") or ""),
            str(repo_info.get("ssh_url") or ""),
            str(repo_info.get("html_url") or ""),
            str(repo_info.get("url") or ""),
        ]
        full_name = repo_info.get("full_name")
        matched = _match_webhook_repo(_repos_provider(), candidates, full_name)
        if matched is None:
            return JSONResponse({"status": "ignored", "reason": "unknown repository"}, status_code=202)

        if bool(payload.get("deleted")):
            deleted = await build_manager.delete_branch(matched.name, branch)
            return JSONResponse(
                {"status": "deleted" if deleted else "not_found", "repo": matched.name, "branch": branch},
                status_code=202,
            )

        build_manager.enqueue(matched.name, branch)
        return JSONResponse(
            {"status": "queued", "repo": matched.name, "branch": branch},
            status_code=202,
        )

    async def webhook_gitlab(request: Request) -> Response:
        secret = (cfg.webhook_secret or "").strip()
        if not secret:
            return JSONResponse({"error": "webhook secret not configured"}, status_code=401)

        token_header = request.headers.get("x-gitlab-token", "").strip()
        if not token_header or not hmac.compare_digest(token_header, secret):
            return JSONResponse({"error": "invalid token"}, status_code=401)

        event = request.headers.get("x-gitlab-event", "").strip()
        if event != "Push Hook":
            return JSONResponse({"status": "ignored", "event": event}, status_code=202)

        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)

        ref = str(payload.get("ref") or "")
        if not ref.startswith("refs/heads/"):
            return JSONResponse({"status": "ignored", "reason": "non-branch ref"}, status_code=202)
        branch_raw = ref[len("refs/heads/") :]
        try:
            branch = validate_branch_name(branch_raw)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        proj = payload.get("project") or {}
        candidates = [
            str(proj.get("git_http_url") or ""),
            str(proj.get("git_ssh_url") or ""),
            str(proj.get("http_url") or ""),
            str(proj.get("ssh_url") or ""),
            str(proj.get("web_url") or ""),
        ]
        full_name = proj.get("path_with_namespace")
        matched = _match_webhook_repo(_repos_provider(), candidates, full_name)
        if matched is None:
            return JSONResponse({"status": "ignored", "reason": "unknown repository"}, status_code=202)

        if str(payload.get("after") or "") == _ZERO_SHA:
            deleted = await build_manager.delete_branch(matched.name, branch)
            return JSONResponse(
                {"status": "deleted" if deleted else "not_found", "repo": matched.name, "branch": branch},
                status_code=202,
            )

        build_manager.enqueue(matched.name, branch)
        return JSONResponse(
            {"status": "queued", "repo": matched.name, "branch": branch},
            status_code=202,
        )

    # ------------------------------------------------------------------
    # Auth endpoints
    # ------------------------------------------------------------------

    async def auth_login(request: Request) -> Response:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        token = str(body.get("token") or "") if isinstance(body, dict) else ""
        ip, ua = _client_ip_and_ua(request)
        principal = verify_token_string(token, cfg, state_store, ip=ip, user_agent=ua)
        if principal is None:
            return JSONResponse({"error": "invalid token"}, status_code=401)
        cookie_val = create_session_cookie(principal, cfg)
        resp = JSONResponse({"principal": principal.to_dict()})
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=cookie_val,
            httponly=True,
            samesite="strict",
            secure=cfg.effective_cookie_secure,
            max_age=int(cfg.session_ttl_seconds),
            path="/",
        )
        return resp

    async def auth_logout(_request: Request) -> Response:
        resp = JSONResponse({"status": "logged_out"})
        resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return resp

    async def auth_me(_request: Request) -> Response:
        principal = _require_principal()
        return JSONResponse(principal.to_dict())

    # ------------------------------------------------------------------
    # Status & Graph REST API
    # ------------------------------------------------------------------

    async def api_status(_request: Request) -> Response:
        principal = _require_principal()
        repos_map = _repos_provider()
        all_branches = state_store.list_branches()
        branches_by_repo: dict[str, list[dict[str, Any]]] = {}
        for b in all_branches:
            if not principal.can_access_repo(b.repo):
                continue
            branches_by_repo.setdefault(b.repo, []).append(b.to_dict())

        repo_names = sorted(set(repos_map.keys()) | set(branches_by_repo.keys()))
        repos_out: list[dict[str, Any]] = []
        total_branches = 0
        total_nodes = 0
        total_edges = 0
        for name in repo_names:
            if not principal.can_access_repo(name):
                continue
            rc = repos_map.get(name)
            b_list = branches_by_repo.get(name, [])
            total_branches += len(b_list)
            total_nodes += sum(int(b.get("node_count", 0)) for b in b_list)
            total_edges += sum(int(b.get("edge_count", 0)) for b in b_list)
            repos_out.append(
                {
                    "name": name,
                    "source": "git" if rc is not None else "upload",
                    "default_branch": rc.default_branch if rc is not None else "main",
                    "semantic": rc.semantic if rc is not None else False,
                    "url": rc.url if rc is not None else None,
                    "branches": b_list,
                }
            )

        return JSONResponse(
            {
                "status": "ok",
                "version": __version__,
                "uptime_seconds": round(time.monotonic() - started_at, 2),
                "gemini_enabled": bool(cfg.effective_gemini_key),
                "gemini_model": cfg.gemini_model,
                "cache": cache.stats(),
                "queue": build_manager.queue_stats(),
                "poller": poller.stats(),
                "totals": {
                    "repos": len(repos_out),
                    "branches": total_branches,
                    "nodes": total_nodes,
                    "edges": total_edges,
                },
                "repos": repos_out,
            }
        )

    async def api_sync_repo(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("write"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            repo = validate_repo_name(unquote(request.path_params["repo"]))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not principal.can_access_repo(repo):
            return JSONResponse({"error": "forbidden"}, status_code=403)

        repos_map = _repos_provider()
        if repo not in repos_map:
            return JSONResponse(
                {"error": f"Repository '{repo}' is not configured as a git-backed repo."},
                status_code=404,
            )

        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}

        raw_branch = body.get("branch") or repos_map[repo].default_branch
        try:
            branch = validate_branch_name(str(raw_branch))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        force = bool(body.get("force", False))
        semantic = body.get("semantic")
        semantic_bool = None if semantic is None else bool(semantic)
        wait = bool(body.get("wait", False))

        fut = build_manager.enqueue(repo, branch, force=force, semantic=semantic_bool)
        if wait:
            try:
                result = await asyncio.wait_for(asyncio.shield(fut), timeout=120.0)
            except TimeoutError:
                return JSONResponse(
                    {"status": "timeout", "repo": repo, "branch": branch},
                    status_code=504,
                )
            return JSONResponse(
                {
                    "status": result.status,
                    "repo": result.repo,
                    "branch": result.branch,
                    "commit_sha": result.commit_sha,
                    "mode": result.mode,
                    "node_count": result.node_count,
                    "edge_count": result.edge_count,
                    "community_count": result.community_count,
                    "error": result.error,
                }
            )
        return JSONResponse(
            {"status": "queued", "repo": repo, "branch": branch, "force": force},
            status_code=202,
        )

    async def api_upload_graph(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("write"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            repo = validate_repo_name(unquote(request.path_params["repo"]))
            branch = validate_branch_name(unquote(request.path_params["branch"]))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not principal.can_access_repo(repo):
            return JSONResponse({"error": "forbidden"}, status_code=403)

        max_bytes = max(1, int(cfg.max_upload_mb)) * 1024 * 1024
        cl_header = request.headers.get("content-length")
        if cl_header:
            try:
                if int(cl_header) > max_bytes:
                    return JSONResponse({"error": "payload too large"}, status_code=413)
            except ValueError:
                pass

        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                return JSONResponse({"error": "payload too large"}, status_code=413)

        try:
            payload = json.loads(buf.decode("utf-8"))
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"error": "JSON body must be an object"}, status_code=400)

        report_text: str | None = None
        commit_sha: str | None = None
        mode = "upload"
        if isinstance(payload.get("graph"), dict):
            graph_obj = payload["graph"]
            if isinstance(payload.get("report"), str):
                report_text = payload["report"]
            if isinstance(payload.get("commit_sha"), str) and payload["commit_sha"].strip():
                commit_sha = payload["commit_sha"].strip()
            if isinstance(payload.get("mode"), str) and payload["mode"].strip():
                mode = payload["mode"].strip()
        else:
            graph_obj = payload

        nodes = graph_obj.get("nodes")
        edges = graph_obj.get("links") if "links" in graph_obj else graph_obj.get("edges")
        if not isinstance(nodes, list) or not isinstance(edges, list):
            return JSONResponse(
                {"error": "graph JSON must contain list fields 'nodes' and 'links' (or 'edges')."},
                status_code=400,
            )

        graph_path = cfg.graph_json_path(repo, branch)
        graph_bytes = json.dumps(graph_obj).encode("utf-8")
        await asyncio.to_thread(_atomic_write_bytes, graph_path, graph_bytes)
        if report_text is not None:
            await asyncio.to_thread(_atomic_write_bytes, cfg.report_path(repo, branch), report_text.encode("utf-8"))

        cache.invalidate(graph_path)
        comm_count = _compute_community_count(nodes)
        rec = state_store.upsert_branch(
            repo,
            branch,
            source="upload",
            status="ready",
            commit_sha=commit_sha,
            mode=mode,
            node_count=len(nodes),
            edge_count=len(edges),
            community_count=comm_count,
            built_at=utc_now_iso(),
            last_error=None,
        )
        return JSONResponse({"status": "ready", "branch": rec.to_dict()}, status_code=200)

    async def api_delete_graph(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("write"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            repo = validate_repo_name(unquote(request.path_params["repo"]))
            branch = validate_branch_name(unquote(request.path_params["branch"]))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not principal.can_access_repo(repo):
            return JSONResponse({"error": "forbidden"}, status_code=403)

        deleted = await build_manager.delete_branch(repo, branch)
        if not deleted:
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse({"status": "deleted", "repo": repo, "branch": branch})

    async def api_get_report(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("read"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            repo = validate_repo_name(unquote(request.path_params["repo"]))
            branch = validate_branch_name(unquote(request.path_params["branch"]))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not principal.can_access_repo(repo):
            return JSONResponse({"error": "forbidden"}, status_code=403)

        report_path = cfg.report_path(repo, branch)
        if not report_path.is_file():
            return JSONResponse({"error": "report not found"}, status_code=404)
        text = await asyncio.to_thread(report_path.read_text, "utf-8")
        return PlainTextResponse(text, media_type="text/plain; charset=utf-8")

    # ------------------------------------------------------------------
    # Admin token CRUD endpoints
    # ------------------------------------------------------------------

    async def api_tokens_list(_request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        tokens = [t.to_public_dict() for t in state_store.list_tokens()]
        return JSONResponse({"tokens": tokens})

    async def api_tokens_create(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid body"}, status_code=400)

        name = str(body.get("name") or "").strip()
        if not name:
            return JSONResponse({"error": "'name' is required"}, status_code=400)
        role_raw = str(body.get("role") or "read").strip().lower()
        if role_raw not in _VALID_ROLES:
            return JSONResponse({"error": f"Invalid role: {role_raw!r}"}, status_code=400)
        role: Role = role_raw  # type: ignore[assignment]

        try:
            allowed_repos = _parse_allowed_repos(body.get("allowed_repos", ["*"]))
            expires_at = _expires_at_from_days(body.get("expires_in_days"))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        plaintext, prefix, token_hash = generate_token()
        rec = state_store.create_token(
            name=name,
            owner=str(body.get("owner") or ""),
            device=str(body.get("device") or ""),
            token_prefix=prefix,
            token_hash=token_hash,
            role=role,
            allowed_repos=allowed_repos,
            expires_at=expires_at,
        )
        return JSONResponse({"token": plaintext, "record": rec.to_public_dict()}, status_code=201)

    async def api_tokens_update(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        token_id = request.path_params["id"]
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid body"}, status_code=400)

        kwargs: dict[str, Any] = {}
        if "name" in body:
            val = str(body["name"] or "").strip()
            if not val:
                return JSONResponse({"error": "'name' cannot be empty"}, status_code=400)
            kwargs["name"] = val
        if "owner" in body:
            kwargs["owner"] = str(body["owner"] or "")
        if "device" in body:
            kwargs["device"] = str(body["device"] or "")
        if "role" in body:
            role_raw = str(body["role"] or "").strip().lower()
            if role_raw not in _VALID_ROLES:
                return JSONResponse({"error": f"Invalid role: {role_raw!r}"}, status_code=400)
            kwargs["role"] = role_raw
        if "allowed_repos" in body:
            try:
                kwargs["allowed_repos"] = _parse_allowed_repos(body["allowed_repos"])
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        if body.get("clear_expiry"):
            kwargs["expires_at"] = None
        elif "expires_in_days" in body:
            try:
                kwargs["expires_at"] = _expires_at_from_days(body["expires_in_days"])
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)

        rec = state_store.update_token(token_id, **kwargs)
        if rec is None:
            return JSONResponse({"error": "token not found"}, status_code=404)
        return JSONResponse({"record": rec.to_public_dict()})

    async def api_tokens_rotate(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        token_id = request.path_params["id"]
        plaintext, prefix, token_hash = generate_token()
        rec = state_store.rotate_token(token_id, prefix, token_hash)
        if rec is None:
            return JSONResponse({"error": "token not found"}, status_code=404)
        return JSONResponse({"token": plaintext, "record": rec.to_public_dict()})

    async def api_tokens_revoke(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        token_id = request.path_params["id"]
        rec = state_store.revoke_token(token_id)
        if rec is None:
            return JSONResponse({"error": "token not found"}, status_code=404)
        return JSONResponse({"record": rec.to_public_dict()})

    async def api_tokens_delete(request: Request) -> Response:
        principal = _require_principal()
        if not principal.has_role("admin"):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        token_id = request.path_params["id"]
        deleted = state_store.delete_token(token_id)
        if not deleted:
            return JSONResponse({"error": "token not found"}, status_code=404)
        return JSONResponse({"status": "deleted", "id": token_id})

    mcp_asgi = _MCPASGIApp(manager)

    routes = [
        Route("/", endpoint=root_redirect, methods=["GET"]),
        Route("/ui", endpoint=ui_index, methods=["GET"]),
        Route("/ui/{asset:path}", endpoint=ui_asset, methods=["GET"]),
        Route("/health", endpoint=health, methods=["GET"]),
        Route("/mcp", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE"]),
        Route("/mcp/r/{repo}", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE"]),
        Route("/mcp/r/{repo}/b/{branch:path}", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE"]),
        Route("/webhooks/github", endpoint=webhook_github, methods=["POST"]),
        Route("/webhooks/gitlab", endpoint=webhook_gitlab, methods=["POST"]),
        Route("/api/v1/auth/login", endpoint=auth_login, methods=["POST"]),
        Route("/api/v1/auth/logout", endpoint=auth_logout, methods=["POST"]),
        Route("/api/v1/auth/me", endpoint=auth_me, methods=["GET"]),
        Route("/api/v1/status", endpoint=api_status, methods=["GET"]),
        Route("/api/v1/repos/{repo}/sync", endpoint=api_sync_repo, methods=["POST"]),
        Route("/api/v1/graphs/{repo}/{branch:path}/report", endpoint=api_get_report, methods=["GET"]),
        Route("/api/v1/graphs/{repo}/{branch:path}", endpoint=api_upload_graph, methods=["POST"]),
        Route("/api/v1/graphs/{repo}/{branch:path}", endpoint=api_delete_graph, methods=["DELETE"]),
        Route("/api/v1/tokens", endpoint=api_tokens_list, methods=["GET"]),
        Route("/api/v1/tokens", endpoint=api_tokens_create, methods=["POST"]),
        Route("/api/v1/tokens/{id}", endpoint=api_tokens_update, methods=["PATCH"]),
        Route("/api/v1/tokens/{id}/rotate", endpoint=api_tokens_rotate, methods=["POST"]),
        Route("/api/v1/tokens/{id}/revoke", endpoint=api_tokens_revoke, methods=["POST"]),
        Route("/api/v1/tokens/{id}", endpoint=api_tokens_delete, methods=["DELETE"]),
    ]

    middleware = [
        Middleware(AuthMiddleware, settings=cfg, store=state_store),
        Middleware(ScopeContextMiddleware),
    ]

    return Starlette(routes=routes, middleware=middleware, lifespan=lifespan)
