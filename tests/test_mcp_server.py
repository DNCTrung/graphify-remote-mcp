"""End-to-end Streamable HTTP MCP tests (all 13 tools, scoping, ACL, RBAC, fallback)."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from typing import Any

import httpx
import pytest
import uvicorn

from graphify_mcp.auth import generate_token
from graphify_mcp.config import RepoConfig, Settings
from graphify_mcp.http_app import create_app
from graphify_mcp.store import StateStore
from tests.conftest import make_sample_graph, write_graph_files


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_mcp_body(resp: httpx.Response) -> dict[str, Any]:
    """Parse either JSON or SSE response returned by Streamable HTTP MCP."""
    ct = resp.headers.get("content-type", "")
    if "text/event-stream" in ct:
        last_data = None
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    last_data = payload
        assert last_data is not None, f"No SSE data payload in: {resp.text!r}"
        return json.loads(last_data)
    return resp.json()


class _MCPClient:
    def __init__(self, base_url: str, token: str, path: str = "/mcp", extra_headers: dict[str, str] | None = None) -> None:
        self.url = f"{base_url}{path}"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if extra_headers:
            self.headers.update(extra_headers)
        self.session_id: str | None = None
        self._next_id = 1

    async def initialize(self, client: httpx.AsyncClient) -> dict[str, Any]:
        resp = await client.post(
            self.url,
            headers=self.headers,
            json={
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-client", "version": "1.0"},
                },
            },
        )
        self._next_id += 1
        assert resp.status_code == 200, f"init failed {resp.status_code}: {resp.text}"
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
            self.headers["Mcp-Session-Id"] = sid
        # Send initialized notification
        await client.post(
            self.url,
            headers=self.headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        return _parse_mcp_body(resp)

    async def rpc(self, client: httpx.AsyncClient, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            body["params"] = params
        self._next_id += 1
        resp = await client.post(self.url, headers=self.headers, json=body)
        assert resp.status_code == 200, f"{method} failed {resp.status_code}: {resp.text}"
        return _parse_mcp_body(resp)

    async def call_tool(self, client: httpx.AsyncClient, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        data = await self.rpc(client, "tools/call", {"name": name, "arguments": arguments or {}})
        return data["result"]


@pytest.fixture
def live_mcp_server(tmp_settings: Settings):
    """Run the full ASGI app on an ephemeral localhost port with seeded graphs."""
    tmp_settings.ensure_dirs()
    store = StateStore(tmp_settings.db_path)

    # Seed repo-a main + feat/payments, and repo-b main
    main_graph = make_sample_graph()
    feat_graph = make_sample_graph(
        extra_nodes=[
            {
                "id": "payment_gw",
                "label": "PaymentGateway",
                "source_file": "src/payments.py",
                "source_location": "L1",
                "file_type": "code",
                "community": 3,
                "community_name": "Payments",
            }
        ],
        extra_links=[
            {
                "source": "api_handler",
                "target": "payment_gw",
                "relation": "calls",
                "confidence": "EXTRACTED",
                "source_file": "src/api.py",
                "source_location": "L30",
            }
        ],
    )
    write_graph_files(tmp_settings, "repo-a", "main", main_graph)
    store.upsert_branch(
        "repo-a", "main", source="upload", status="ready", commit_sha="1111111aaaa",
        mode="ast", node_count=4, edge_count=3, community_count=3,
    )
    write_graph_files(tmp_settings, "repo-a", "feat/payments", feat_graph)
    store.upsert_branch(
        "repo-a", "feat/payments", source="upload", status="ready", commit_sha="2222222bbbb",
        mode="ast", node_count=5, edge_count=4, community_count=4,
    )
    write_graph_files(tmp_settings, "repo-b", "main", main_graph)
    store.upsert_branch(
        "repo-b", "main", source="upload", status="ready", commit_sha="3333333cccc",
        mode="ast", node_count=4, edge_count=3, community_count=3,
    )

    # Create read-only repo-a-scoped token
    ro_plain, ro_prefix, ro_hash = generate_token()
    store.create_token(
        name="Travel Laptop",
        owner="Trung",
        device="macbook",
        token_prefix=ro_prefix,
        token_hash=ro_hash,
        role="read",
        allowed_repos=["repo-a"],
    )

    repos = {
        "repo-a": RepoConfig(name="repo-a", url="https://example.com/org/repo-a.git", default_branch="main"),
        "repo-b": RepoConfig(name="repo-b", url="https://example.com/org/repo-b.git", default_branch="main"),
    }
    port = _free_port()
    tmp_settings.allowed_hosts = f"127.0.0.1:{port}"
    app = create_app(tmp_settings, store=store, repos_override=("repo-a", repos))
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10.0
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
                break
        except Exception:
            time.sleep(0.05)

    try:
        yield {
            "base_url": base_url,
            "admin_key": tmp_settings.effective_admin_key,
            "ro_token": ro_plain,
        }
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        store.close()


async def test_mcp_all_13_tools_and_resources(live_mcp_server: dict[str, str]) -> None:
    base_url = live_mcp_server["base_url"]
    admin_key = live_mcp_server["admin_key"]
    mcp = _MCPClient(base_url, admin_key)

    async with httpx.AsyncClient(timeout=20.0) as client:
        init_resp = await mcp.initialize(client)
        instructions = init_resp.get("result", {}).get("instructions", "")
        assert "sync_branch" in instructions
        assert "graphify update" in instructions

        tools_resp = await mcp.rpc(client, "tools/list")
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        expected = {
            "query_graph",
            "get_node",
            "get_neighbors",
            "get_community",
            "god_nodes",
            "graph_stats",
            "shortest_path",
            "affected_nodes",
            "get_graph_report",
            "list_repos",
            "list_branches",
            "sync_branch",
            "compare_branches",
        }
        assert expected == tool_names

        # Core queries
        r = await mcp.call_tool(client, "list_repos")
        assert "repo-a" in r["content"][0]["text"]
        assert "repo-b" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "list_branches", {"repo": "repo-a"})
        assert "feat/payments" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "query_graph", {"question": "AuthService", "repo": "repo-a", "branch": "main"})
        assert "AuthService" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "get_node", {"label": "AuthService", "repo": "repo-a"})
        assert "src/auth.py" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "get_neighbors", {"label": "AuthService", "repo": "repo-a"})
        assert "verify_token" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "get_community", {"community_id": 0, "repo": "repo-a"})
        assert "AuthService" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "god_nodes", {"top_n": 3, "repo": "repo-a"})
        assert "AuthService" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "graph_stats", {"repo": "repo-a", "branch": "main"})
        assert "Nodes: 4" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "shortest_path", {"source": "login_handler", "target": "verify_token", "repo": "repo-a"})
        assert "AuthService" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "affected_nodes", {"query": "verify_token", "repo": "repo-a"})
        assert "verify_token" in r["content"][0]["text"]

        r = await mcp.call_tool(client, "get_graph_report", {"repo": "repo-a"})
        assert "Sample Graph Report" in r["content"][0]["text"]

        r = await mcp.call_tool(
            client,
            "compare_branches",
            {"repo": "repo-a", "base_branch": "main", "head_branch": "feat/payments"},
        )
        txt = r["content"][0]["text"]
        assert "PaymentGateway" in txt
        assert "+1" in txt

        # Resources
        res_list = await mcp.rpc(client, "resources/list")
        uris = {x["uri"] for x in res_list["result"]["resources"]}
        assert "graphify://repos" in uris

        res_read = await mcp.rpc(client, "resources/read", {"uri": "graphify://repo-a/main/report"})
        assert "Sample Graph Report" in res_read["result"]["contents"][0]["text"]


async def test_mcp_scoping_fallback_and_acl(live_mcp_server: dict[str, str]) -> None:
    base_url = live_mcp_server["base_url"]
    ro_token = live_mcp_server["ro_token"]

    async with httpx.AsyncClient(timeout=20.0) as client:
        # URL-scoped to feat/payments
        scoped_url = _MCPClient(base_url, ro_token, path="/mcp/r/repo-a/b/feat/payments")
        await scoped_url.initialize(client)
        r = await scoped_url.call_tool(client, "graph_stats")
        assert "repo-a@feat/payments" in r["content"][0]["text"]
        assert "Nodes: 5" in r["content"][0]["text"]

        # Header-scoped to feat/payments
        scoped_hdr = _MCPClient(
            base_url,
            ro_token,
            extra_headers={"X-Graphify-Repo": "repo-a", "X-Graphify-Branch": "feat/payments"},
        )
        await scoped_hdr.initialize(client)
        r = await scoped_hdr.call_tool(client, "get_node", {"label": "PaymentGateway"})
        assert "repo-a@feat/payments" in r["content"][0]["text"]
        assert "src/payments.py" in r["content"][0]["text"]

        # Repo ACL hides repo-b and blocks direct queries
        r = await scoped_hdr.call_tool(client, "list_repos")
        assert "repo-a" in r["content"][0]["text"]
        assert "repo-b" not in r["content"][0]["text"]

        r = await scoped_hdr.call_tool(client, "graph_stats", {"repo": "repo-b"})
        assert r.get("isError") is True

        # Read-only token cannot call sync_branch
        r = await scoped_hdr.call_tool(client, "sync_branch", {"repo": "repo-a", "branch": "main"})
        assert r.get("isError") is True

        # Fallback banner when branch is missing
        r = await scoped_hdr.call_tool(client, "graph_stats", {"repo": "repo-a", "branch": "feat/not-yet-built"})
        assert "FALLBACK" in r["content"][0]["text"]
        assert "main" in r["content"][0]["text"]
        await asyncio.sleep(0.05)
