"""Unit tests for `graphify-remote` CLI client-config generators and env aliases."""

from __future__ import annotations

import json
import tomllib

import pytest

from graphify_mcp.cli import _default_url, main

_JSON_CLIENTS = (
    "antigravity",
    "claude",
    "claude-desktop",
    "cursor",
    "vscode",
    "gemini",
    "windsurf",
    "opencode",
    "cline",
)


@pytest.mark.parametrize("client", _JSON_CLIENTS)
def test_client_config_json_clients(
    client: str, capsys: pytest.CaptureFixture[str]
) -> None:
    main(
        [
            "--url",
            "https://graphify.example.com",
            "--token",
            "gmcp_test_tok",
            "client-config",
            "--client",
            client,
            "--repo",
            "my-app",
            "--branch",
            "feat/auth",
        ]
    )
    out = capsys.readouterr().out
    data = json.loads(out)
    expected_url = "https://graphify.example.com/mcp/r/my-app/b/feat%2Fauth"

    assert expected_url in out
    assert "gmcp_test_tok" in out

    if client == "vscode":
        assert data["servers"]["graphify"]["type"] == "http"
    elif client == "opencode":
        assert data["mcp"]["graphify"]["type"] == "remote"
        assert data["mcp"]["graphify"]["enabled"] is True
    elif client == "claude-desktop":
        entry = data["mcpServers"]["graphify"]
        assert entry["command"] == "npx"
        assert "mcp-remote" in entry["args"]
    elif client in ("antigravity", "windsurf"):
        assert data["mcpServers"]["graphify"]["serverUrl"] == expected_url
    elif client == "gemini":
        assert data["mcpServers"]["graphify"]["httpUrl"] == expected_url
    elif client == "cline":
        assert data["mcpServers"]["graphify"]["type"] == "streamableHttp"
    elif client == "claude":
        assert data["mcpServers"]["graphify"]["type"] == "http"
    else:  # cursor
        assert data["mcpServers"]["graphify"]["url"] == expected_url


def test_client_config_codex_toml(capsys: pytest.CaptureFixture[str]) -> None:
    main(
        [
            "--url",
            "https://graphify.example.com",
            "--token",
            "gmcp_test_tok",
            "client-config",
            "--client",
            "codex",
            "--repo",
            "my-app",
            "--branch",
            "main",
        ]
    )
    out = capsys.readouterr().out
    parsed = tomllib.loads(out)
    entry = parsed["mcp_servers"]["graphify"]
    assert entry["url"] == "https://graphify.example.com/mcp/r/my-app/b/main"
    assert entry["bearer_token_env_var"] == "GRAPHIFY_TOKEN"


def test_default_url_env_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GRAPHIFY_SERVER_URL", raising=False)
    monkeypatch.setenv("GRAPHIFY_URL", "https://alias.example.com/")
    assert _default_url() == "https://alias.example.com"

    monkeypatch.setenv("GRAPHIFY_SERVER_URL", "https://primary.example.com/")
    assert _default_url() == "https://primary.example.com"
