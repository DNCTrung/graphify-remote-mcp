"""Tests for token generation, RBAC, ACL, session cookies, and CSRF enforcement."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from graphify_mcp.auth import (
    AuthPrincipal,
    create_session_cookie,
    generate_token,
    hash_token,
    verify_session_cookie,
    verify_token_string,
)
from graphify_mcp.config import Settings, branch_slug, validate_branch_name, validate_repo_name
from graphify_mcp.store import StateStore


def test_config_validation_and_slugs() -> None:
    assert validate_repo_name("my-app_1.0") == "my-app_1.0"
    for bad_repo in ("", "../etc", "a/b", "a\\b", "-bad"):
        with pytest.raises(ValueError):
            validate_repo_name(bad_repo)

    assert validate_branch_name("feat/auth-v2") == "feat/auth-v2"
    for bad_branch in ("", "-f", "a/../b", "feat//x", "foo.lock", "a b", "x:y", "a\\b"):
        with pytest.raises(ValueError):
            validate_branch_name(bad_branch)

    # Collision resistance between feat/a-b and feat-a/b
    assert branch_slug("feat/a-b") != branch_slug("feat-a/b")
    assert "/" not in branch_slug("feat/deep/branch")


def test_token_lifecycle_and_rbac(tmp_settings: Settings) -> None:
    store = StateStore(tmp_settings.db_path, usage_debounce_seconds=0.0)
    try:
        # Bootstrap admin key
        admin = verify_token_string(tmp_settings.effective_admin_key, tmp_settings, store)
        assert admin is not None
        assert admin.is_bootstrap_admin is True
        assert admin.has_role("admin")
        assert admin.can_access_repo("any-repo")

        assert verify_token_string("wrong-key", tmp_settings, store) is None

        # Create scoped read token
        plain, prefix, thash = generate_token()
        assert plain.startswith("gmcp_")
        assert len(prefix) == 13
        assert thash == hash_token(plain)

        rec = store.create_token(
            name="Laptop",
            owner="Trung",
            device="win-laptop",
            token_prefix=prefix,
            token_hash=thash,
            role="read",
            allowed_repos=["repo-a"],
        )
        assert "token_hash" not in rec.to_public_dict()
        assert rec.status == "active"

        # Verify valid token + ACL + RBAC
        p = verify_token_string(plain, tmp_settings, store, ip="1.2.3.4", user_agent="pytest")
        assert p is not None
        assert p.token_id == rec.id
        assert p.has_role("read")
        assert not p.has_role("write")
        assert not p.has_role("admin")
        assert p.can_access_repo("repo-a")
        assert not p.can_access_repo("repo-b")

        refreshed = store.get_token_by_id(rec.id)
        assert refreshed is not None
        assert refreshed.use_count == 1
        assert refreshed.last_ip == "1.2.3.4"

        # Rotate token -> old invalid, new valid
        new_plain, new_prefix, new_hash = generate_token()
        store.rotate_token(rec.id, new_prefix, new_hash)
        assert verify_token_string(plain, tmp_settings, store) is None
        assert verify_token_string(new_plain, tmp_settings, store) is not None

        # Update expiry to the past -> rejected as expired
        past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        store.update_token(rec.id, expires_at=past)
        assert verify_token_string(new_plain, tmp_settings, store) is None
        expired_rec = store.get_token_by_id(rec.id)
        assert expired_rec is not None and expired_rec.status == "expired"

        # Clear expiry, then revoke -> rejected as revoked
        store.update_token(rec.id, expires_at=None)
        assert verify_token_string(new_plain, tmp_settings, store) is not None
        store.revoke_token(rec.id)
        assert verify_token_string(new_plain, tmp_settings, store) is None
        revoked_rec = store.get_token_by_id(rec.id)
        assert revoked_rec is not None and revoked_rec.status == "revoked"

        # Delete token
        assert store.delete_token(rec.id) is True
        assert store.get_token_by_id(rec.id) is None
    finally:
        store.close()


def test_session_cookie_signing_and_live_revocation(tmp_settings: Settings) -> None:
    store = StateStore(tmp_settings.db_path)
    try:
        # Bootstrap admin cookie
        admin = AuthPrincipal(
            token_id=None,
            name="Bootstrap Admin",
            owner="admin",
            device="admin-key",
            role="admin",
            allowed_repos=None,
            is_bootstrap_admin=True,
        )
        cookie = create_session_cookie(admin, tmp_settings)
        verified = verify_session_cookie(cookie, tmp_settings, store)
        assert verified is not None and verified.is_bootstrap_admin

        # Tampered signature rejected
        payload_b64, sig_b64 = cookie.split(".", 1)
        tampered = f"{payload_b64}.{'A' if sig_b64[0] != 'A' else 'B'}{sig_b64[1:]}"
        assert verify_session_cookie(tampered, tmp_settings, store) is None

        # Token-backed cookie reflects live revocation/role change
        plain, prefix, thash = generate_token()
        rec = store.create_token(
            name="Admin UI",
            owner="Trung",
            device="browser",
            token_prefix=prefix,
            token_hash=thash,
            role="admin",
        )
        p = verify_token_string(plain, tmp_settings, store)
        assert p is not None
        tok_cookie = create_session_cookie(p, tmp_settings)
        assert verify_session_cookie(tok_cookie, tmp_settings, store) is not None

        store.update_token(rec.id, role="read")
        demoted = verify_session_cookie(tok_cookie, tmp_settings, store)
        assert demoted is not None and demoted.role == "read"

        store.revoke_token(rec.id)
        assert verify_session_cookie(tok_cookie, tmp_settings, store) is None
    finally:
        store.close()
