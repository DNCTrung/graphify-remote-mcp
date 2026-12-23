"""Authentication, per-device token management, RBAC, and ASGI scope middleware."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from contextvars import ContextVar
from dataclasses import dataclass
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from graphify_mcp.config import Settings
from graphify_mcp.store import Role, StateStore

ROLE_LEVEL: dict[str, int] = {
    "read": 1,
    "write": 2,
    "admin": 3,
}

SESSION_COOKIE_NAME = "gmcp_session"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_EPHEMERAL_SESSION_KEY = secrets.token_bytes(32)


@dataclass(slots=True)
class AuthPrincipal:
    """Authenticated caller identity attached to the current request context."""

    token_id: str | None
    name: str
    owner: str
    device: str
    role: Role
    allowed_repos: list[str] | None
    is_bootstrap_admin: bool = False

    def can_access_repo(self, repo: str) -> bool:
        """Return True if this principal is permitted to access ``repo``."""
        if self.allowed_repos is None:
            return True
        if "*" in self.allowed_repos:
            return True
        return repo in self.allowed_repos

    def has_role(self, min_role: Role) -> bool:
        """Return True if this principal meets or exceeds ``min_role``."""
        return ROLE_LEVEL.get(self.role, 0) >= ROLE_LEVEL[min_role]

    def to_dict(self) -> dict[str, Any]:
        """Serialize principal for API responses (never includes secrets)."""
        return {
            "token_id": self.token_id,
            "name": self.name,
            "owner": self.owner,
            "device": self.device,
            "role": self.role,
            "allowed_repos": self.allowed_repos if self.allowed_repos is not None else ["*"],
            "is_bootstrap_admin": self.is_bootstrap_admin,
        }


current_principal: ContextVar[AuthPrincipal | None] = ContextVar(
    "current_principal", default=None
)
current_scope: ContextVar[tuple[str | None, str | None]] = ContextVar(
    "current_scope", default=(None, None)
)


def _bootstrap_admin_principal() -> AuthPrincipal:
    return AuthPrincipal(
        token_id=None,
        name="Bootstrap Admin",
        owner="admin",
        device="admin-key",
        role="admin",
        allowed_repos=None,
        is_bootstrap_admin=True,
    )


def hash_token(plaintext: str) -> str:
    """Return the SHA-256 hex digest of a plaintext token."""
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def generate_token() -> tuple[str, str, str]:
    """Generate a new API token.

    Returns ``(plaintext, prefix, sha256_hash)``. The plaintext format is
    ``gmcp_<8hex>_<32urlsafe>``.
    """
    plaintext = f"gmcp_{secrets.token_hex(4)}_{secrets.token_urlsafe(24)}"
    prefix = plaintext[:13]
    return plaintext, prefix, hash_token(plaintext)


def verify_token_string(
    token: str,
    settings: Settings,
    store: StateStore,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
) -> AuthPrincipal | None:
    """Verify a bearer/API-key token against the bootstrap admin key and SQLite store."""
    candidate = (token or "").strip()
    if not candidate:
        return None

    admin_key = settings.effective_admin_key
    if admin_key and hmac.compare_digest(
        candidate.encode("utf-8"), admin_key.encode("utf-8")
    ):
        return _bootstrap_admin_principal()

    rec = store.get_token_by_hash(hash_token(candidate))
    if rec is None or rec.is_revoked or rec.is_expired:
        return None

    store.record_token_usage(rec.id, ip=ip, user_agent=user_agent)
    return AuthPrincipal(
        token_id=rec.id,
        name=rec.name,
        owner=rec.owner,
        device=rec.device,
        role=rec.role,
        allowed_repos=rec.allowed_repos,
        is_bootstrap_admin=False,
    )


def _session_signing_key(settings: Settings) -> bytes:
    """Derive an HMAC-SHA256 signing key from the configured admin key.

    Falls back to a process-ephemeral random key when ``effective_admin_key`` is
    empty so cookies are never signed with a predictable blank secret.
    """
    admin_key = settings.effective_admin_key
    if admin_key:
        return hashlib.sha256(f"gmcp-session-v1:{admin_key}".encode()).digest()
    return _EPHEMERAL_SESSION_KEY


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_session_cookie(principal: AuthPrincipal, settings: Settings) -> str:
    """Create a signed HMAC-SHA256 session cookie value for ``principal``."""
    payload = {
        "token_id": principal.token_id,
        "is_bootstrap": principal.is_bootstrap_admin,
        "name": principal.name,
        "owner": principal.owner,
        "role": principal.role,
        "exp": int(time.time()) + max(60, int(settings.session_ttl_seconds)),
    }
    raw_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded_payload = _b64url_encode(raw_payload)
    key = _session_signing_key(settings)
    sig = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded_payload}.{_b64url_encode(sig)}"


def verify_session_cookie(
    cookie_value: str, settings: Settings, store: StateStore
) -> AuthPrincipal | None:
    """Verify a signed session cookie and reload DB-backed tokens for live RBAC."""
    if not cookie_value or "." not in cookie_value:
        return None
    encoded_payload, dot, encoded_sig = cookie_value.partition(".")
    if not dot or not encoded_payload or not encoded_sig:
        return None

    key = _session_signing_key(settings)
    expected_sig = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
    try:
        provided_sig = _b64url_decode(encoded_sig)
    except Exception:
        return None
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    try:
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or time.time() >= exp:
        return None

    if payload.get("is_bootstrap"):
        # Require an active bootstrap admin key to still be configured.
        if not settings.effective_admin_key:
            return None
        return _bootstrap_admin_principal()

    token_id = payload.get("token_id")
    if not isinstance(token_id, str) or not token_id:
        return None

    rec = store.get_token_by_id(token_id)
    if rec is None or rec.is_revoked or rec.is_expired:
        return None

    return AuthPrincipal(
        token_id=rec.id,
        name=rec.name,
        owner=rec.owner,
        device=rec.device,
        role=rec.role,
        allowed_repos=rec.allowed_repos,
        is_bootstrap_admin=False,
    )


def _headers_dict(scope: dict[str, Any]) -> dict[bytes, bytes]:
    headers: dict[bytes, bytes] = {}
    for k, v in scope.get("headers") or ():
        key = k.lower()
        # Concatenate repeated Cookie headers per RFC 6265.
        if key == b"cookie" and key in headers:
            headers[key] = headers[key] + b"; " + v
        elif key not in headers:
            headers[key] = v
    return headers


def _extract_bearer_or_api_key(headers: dict[bytes, bytes]) -> str | None:
    auth_raw = headers.get(b"authorization", b"").decode("latin-1").strip()
    if auth_raw:
        scheme, _, token = auth_raw.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    api_key = headers.get(b"x-api-key", b"").decode("latin-1").strip()
    if api_key:
        return api_key
    return None


def _extract_cookie(headers: dict[bytes, bytes], name: str) -> str | None:
    raw_cookie = headers.get(b"cookie", b"").decode("latin-1")
    if not raw_cookie:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw_cookie)
    except Exception:
        # Fall back to manual parsing if another cookie contains unusual chars.
        for part in raw_cookie.split(";"):
            k, sep, v = part.partition("=")
            if sep and k.strip() == name:
                return v.strip()
        return None
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


def _is_bypass_path(path: str) -> bool:
    if path in (
        "/",
        "/health",
        "/webhooks/github",
        "/webhooks/gitlab",
        "/ui",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
    ):
        return True
    return path.startswith("/ui/")


def _is_protected_path(path: str) -> bool:
    return (
        path == "/mcp"
        or path.startswith("/mcp/")
        or path == "/api/v1"
        or path.startswith("/api/v1/")
    )


def _csrf_ok(headers: dict[bytes, bytes], settings: Settings) -> bool:
    if headers.get(b"x-requested-with", b"").strip():
        return True
    origin = headers.get(b"origin", b"").decode("latin-1").strip()
    if not origin:
        return False
    parsed = urlparse(origin)
    origin_host = (parsed.hostname or "").lower()
    origin_netloc = (parsed.netloc or "").lower()
    if not origin_host:
        return False
    req_host = headers.get(b"host", b"").decode("latin-1").strip().lower()
    if req_host and (origin_netloc == req_host or origin_host == req_host.partition(":")[0]):
        return True
    domain = settings.domain.strip().lower()
    return bool(domain and origin_host == domain)


async def _send_json_error(send: Any, status: int, message: str) -> None:
    body = json.dumps({"error": message}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class AuthMiddleware:
    """Pure-ASGI authentication & CSRF middleware (never buffers SSE streams)."""

    def __init__(self, app: Any, settings: Settings, store: StateStore) -> None:
        self.app = app
        self.settings = settings
        self.store = store

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if _is_bypass_path(path) or not _is_protected_path(path):
            await self.app(scope, receive, send)
            return

        headers = _headers_dict(scope)
        client = scope.get("client")
        ip = client[0] if client else None
        forwarded = headers.get(b"x-forwarded-for", b"").decode("latin-1").strip()
        if forwarded:
            ip = forwarded.split(",", 1)[0].strip()
        user_agent = headers.get(b"user-agent", b"").decode("latin-1").strip() or None

        principal: AuthPrincipal | None = None
        used_cookie = False

        token = _extract_bearer_or_api_key(headers)
        if token is not None:
            principal = verify_token_string(
                token, self.settings, self.store, ip=ip, user_agent=user_agent
            )
        elif path.startswith("/api/v1/"):
            cookie_val = _extract_cookie(headers, SESSION_COOKIE_NAME)
            if cookie_val:
                principal = verify_session_cookie(cookie_val, self.settings, self.store)
                used_cookie = principal is not None

        if principal is None:
            await _send_json_error(send, 401, "unauthorized")
            return

        method = str(scope.get("method", "GET")).upper()
        if used_cookie and method in _MUTATING_METHODS and not _csrf_ok(headers, self.settings):
            await _send_json_error(send, 403, "csrf_validation_failed")
            return

        tok = current_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(tok)


def _extract_path_scope(scope: dict[str, Any]) -> tuple[str | None, str | None, bool]:
    """Parse ``/mcp/r/{repo}/b/{branch}`` or ``/mcp/r/{repo}`` from scope."""
    raw_path_bytes = scope.get("raw_path")
    if isinstance(raw_path_bytes, (bytes, bytearray)) and raw_path_bytes:
        raw_path = raw_path_bytes.decode("latin-1")
    else:
        raw_path = str(scope.get("path", ""))

    if not raw_path.startswith("/mcp/r/"):
        return None, None, False

    rest = raw_path[len("/mcp/r/") :]
    if not rest:
        return None, None, False

    if "/b/" in rest:
        repo_part, _, branch_part = rest.partition("/b/")
        branch_part = branch_part.rstrip("/")
        repo = unquote(repo_part) if repo_part else None
        branch = unquote(branch_part) if branch_part else None
        return repo, branch, True

    repo_part = rest.rstrip("/")
    repo = unquote(repo_part) if repo_part else None
    return repo, None, True


class ScopeContextMiddleware:
    """Pure-ASGI middleware extracting ``(repo, branch)`` scope for ``/mcp*`` requests."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if path != "/mcp" and not path.startswith("/mcp/"):
            await self.app(scope, receive, send)
            return

        repo, branch, matched_path = _extract_path_scope(scope)
        next_scope = scope
        if matched_path:
            next_scope = dict(scope)
            next_scope["path"] = "/mcp"
            next_scope["raw_path"] = b"/mcp"

        # Query string fallback (only when not already provided by path).
        query_bytes = scope.get("query_string", b"")
        if query_bytes and (repo is None or branch is None):
            params = parse_qs(query_bytes.decode("latin-1"), keep_blank_values=False)
            if repo is None and params.get("repo"):
                repo = params["repo"][0].strip() or None
            if branch is None and params.get("branch"):
                branch = params["branch"][0].strip() or None

        # Header fallback (only when not already provided by path or query).
        if repo is None or branch is None:
            headers = _headers_dict(scope)
            if repo is None:
                raw_repo = headers.get(b"x-graphify-repo", b"").decode("utf-8", errors="ignore").strip()
                if raw_repo:
                    repo = raw_repo
            if branch is None:
                raw_branch = (
                    headers.get(b"x-graphify-branch", b"").decode("utf-8", errors="ignore").strip()
                )
                if raw_branch:
                    branch = raw_branch

        tok = current_scope.set((repo, branch))
        try:
            await self.app(next_scope, receive, send)
        finally:
            current_scope.reset(tok)
