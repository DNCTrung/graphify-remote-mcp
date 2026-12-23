"""HTTP API, Web UI static serving, Cookie/CSRF auth, Webhooks, and Upload API tests."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx

from graphify_mcp.config import RepoConfig, Settings
from graphify_mcp.http_app import create_app
from graphify_mcp.store import StateStore
from tests.conftest import make_sample_graph


async def test_ui_auth_tokens_and_csrf(tmp_settings: Settings) -> None:
    tmp_settings.ensure_dirs()
    store = StateStore(tmp_settings.db_path)
    repos = {
        "alpha": RepoConfig(name="alpha", url="https://github.com/org/alpha.git", default_branch="main")
    }
    app = create_app(tmp_settings, store=store, repos_override=("alpha", repos))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8080") as client:
        # Public health & UI assets
        assert (await client.get("/health")).status_code == 200
        ui = await client.get("/ui")
        assert ui.status_code == 200 and "Graphify" in ui.text
        assert (await client.get("/ui/styles.css")).status_code == 200
        assert (await client.get("/ui/app.js")).status_code == 200
        # Path traversal blocked
        assert (await client.get("/ui/../http_app.py")).status_code in (403, 404)

        # Protected routes require auth
        assert (await client.get("/api/v1/status")).status_code == 401
        assert (await client.post("/mcp", json={})).status_code == 401

        # Login with bootstrap admin key sets HttpOnly cookie
        login = await client.post("/api/v1/auth/login", json={"token": tmp_settings.effective_admin_key})
        assert login.status_code == 200
        assert "gmcp_session" in client.cookies

        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200 and me.json()["role"] == "admin"

        # Cookie-authenticated mutation WITHOUT X-Requested-With / Origin -> CSRF 403
        csrf_fail = await client.post("/api/v1/tokens", json={"name": "Blocked"})
        assert csrf_fail.status_code == 403

        # With X-Requested-With header -> 201 Created
        created = await client.post(
            "/api/v1/tokens",
            headers={"X-Requested-With": "fetch"},
            json={
                "name": "iPad Travel",
                "owner": "Trung",
                "device": "ipad-pro",
                "role": "read",
                "allowed_repos": ["alpha"],
                "expires_in_days": 30,
            },
        )
        assert created.status_code == 201
        payload = created.json()
        device_token = payload["token"]
        token_id = payload["record"]["id"]
        assert device_token.startswith("gmcp_")
        assert "token_hash" not in payload["record"]

        # Read-only device token cannot manage tokens (403)
        forbidden = await client.get(
            "/api/v1/tokens",
            headers={"Authorization": f"Bearer {device_token}"},
        )
        assert forbidden.status_code == 403

        # Admin lists, updates, rotates, revokes, deletes
        lst = await client.get("/api/v1/tokens")
        assert lst.status_code == 200 and len(lst.json()["tokens"]) == 1

        patched = await client.patch(
            f"/api/v1/tokens/{token_id}",
            headers={"X-Requested-With": "fetch"},
            json={"name": "iPad Pro M4", "role": "write"},
        )
        assert patched.status_code == 200 and patched.json()["record"]["role"] == "write"

        rotated = await client.post(
            f"/api/v1/tokens/{token_id}/rotate",
            headers={"X-Requested-With": "fetch"},
        )
        assert rotated.status_code == 200
        assert rotated.json()["token"] != device_token

        revoked = await client.post(
            f"/api/v1/tokens/{token_id}/revoke",
            headers={"X-Requested-With": "fetch"},
        )
        assert revoked.status_code == 200 and revoked.json()["record"]["status"] == "revoked"

        deleted = await client.delete(
            f"/api/v1/tokens/{token_id}",
            headers={"X-Requested-With": "fetch"},
        )
        assert deleted.status_code == 200

        # Logout clears cookie
        await client.post("/api/v1/auth/logout")
        assert (await client.get("/api/v1/auth/me")).status_code == 401

    store.close()


async def test_webhooks_and_upload_api(tmp_settings: Settings) -> None:
    tmp_settings.ensure_dirs()
    store = StateStore(tmp_settings.db_path)
    repos = {
        "alpha": RepoConfig(
            name="alpha",
            url="https://github.com/org/alpha.git",
            default_branch="main",
        )
    }
    app = create_app(tmp_settings, store=store, repos_override=("alpha", repos))
    auth_hdr = {"Authorization": f"Bearer {tmp_settings.effective_admin_key}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8080") as client:
        # Invalid GitHub webhook signature -> 401
        bad = await client.post(
            "/webhooks/github",
            headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": "sha256=deadbeef"},
            content=b"{}",
        )
        assert bad.status_code == 401

        # Valid GitHub webhook ping -> 200 pong
        ping_body = b'{"zen":"keep it simple"}'
        ping_sig = "sha256=" + hmac.new(
            tmp_settings.webhook_secret.encode(), ping_body, hashlib.sha256
        ).hexdigest()
        ping = await client.post(
            "/webhooks/github",
            headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": ping_sig},
            content=ping_body,
        )
        assert ping.status_code == 200 and ping.json()["status"] == "pong"

        # Invalid GitLab webhook -> 401
        gl_bad = await client.post(
            "/webhooks/gitlab",
            headers={"X-Gitlab-Event": "Push Hook", "X-Gitlab-Token": "wrong"},
            json={},
        )
        assert gl_bad.status_code == 401

        # Upload invalid JSON graph -> 400
        bad_up = await client.post(
            "/api/v1/graphs/alpha/local-wip",
            headers=auth_hdr,
            json={"not_a_graph": True},
        )
        assert bad_up.status_code == 400

        # Upload valid graph envelope with report -> 200
        up = await client.post(
            "/api/v1/graphs/alpha/feat/local-wip",
            headers=auth_hdr,
            json={
                "graph": make_sample_graph(),
                "report": "# Local WIP Report\nUploaded from laptop.",
                "commit_sha": "abc1234",
            },
        )
        assert up.status_code in (200, 201)
        assert tmp_settings.graph_json_path("alpha", "feat/local-wip").is_file()

        # Fetch report
        rep = await client.get("/api/v1/graphs/alpha/feat/local-wip/report", headers=auth_hdr)
        assert rep.status_code == 200 and "Uploaded from laptop" in rep.text

        # Status lists the uploaded branch
        st = await client.get("/api/v1/status", headers=auth_hdr)
        assert st.status_code == 200
        alpha_info = next(r for r in st.json()["repos"] if r["name"] == "alpha")
        branch_names = {b["branch"] for b in alpha_info["branches"]}
        assert "feat/local-wip" in branch_names

        # GitHub delete webhook removes branch
        del_body = json.dumps(
            {
                "ref": "refs/heads/feat/local-wip",
                "deleted": True,
                "repository": {"clone_url": "https://github.com/org/alpha.git", "full_name": "org/alpha"},
            }
        ).encode()
        del_sig = "sha256=" + hmac.new(
            tmp_settings.webhook_secret.encode(), del_body, hashlib.sha256
        ).hexdigest()
        wh_del = await client.post(
            "/webhooks/github",
            headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": del_sig},
            content=del_body,
        )
        assert wh_del.status_code == 202 and wh_del.json()["status"] == "deleted"
        assert not tmp_settings.graph_json_path("alpha", "feat/local-wip").exists()

    store.close()
