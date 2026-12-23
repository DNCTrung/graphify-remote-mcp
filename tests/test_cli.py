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


def test_install_rules_idempotent_and_preserves_existing(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    # Global antigravity preserves existing CODEGRAPH block in ~/.gemini/GEMINI.md
    gemini_md = tmp_path / ".gemini" / "GEMINI.md"
    gemini_md.parent.mkdir(parents=True)
    gemini_md.write_text("<!-- CODEGRAPH_START -->\nexisting\n<!-- CODEGRAPH_END -->\n", encoding="utf-8")

    main(["install-rules", "--platform", "antigravity", "--scope", "global"])
    content1 = gemini_md.read_text(encoding="utf-8")
    assert "CODEGRAPH_START" in content1
    assert "GRAPHIFY_REMOTE_START" in content1
    assert "sync_branch" in content1

    # Running a second time is idempotent (no duplicate block)
    main(["install-rules", "--platform", "antigravity", "--scope", "global"])
    content2 = gemini_md.read_text(encoding="utf-8")
    assert content2.count("GRAPHIFY_REMOTE_START") == 1
    assert content1 == content2

    # Uninstall removes only the graphify-remote block
    main(["install-rules", "--platform", "antigravity", "--scope", "global", "--uninstall"])
    content3 = gemini_md.read_text(encoding="utf-8")
    assert "CODEGRAPH_START" in content3
    assert "GRAPHIFY_REMOTE_START" not in content3

    # Standalone Cursor rule (.mdc) create & remove
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    main(["install-rules", "--platform", "cursor", "--scope", "project", "--dir", str(proj_dir)])
    mdc = proj_dir / ".cursor" / "rules" / "graphify-remote.mdc"
    assert mdc.is_file()
    mdc_text = mdc.read_text(encoding="utf-8")
    assert "alwaysApply: true" in mdc_text
    assert "sync_branch" in mdc_text

    main(
        [
            "install-rules",
            "--platform",
            "cursor",
            "--scope",
            "project",
            "--dir",
            str(proj_dir),
            "--uninstall",
        ]
    )
    assert not mdc.exists()

    # Standalone Antigravity project rule (.agents/rules/graphify-remote.md)
    main(["install-rules", "--platform", "antigravity", "--scope", "project", "--dir", str(proj_dir)])
    agy_rule = proj_dir / ".agents" / "rules" / "graphify-remote.md"
    assert agy_rule.is_file()
    assert "trigger: always_on" in agy_rule.read_text(encoding="utf-8")

