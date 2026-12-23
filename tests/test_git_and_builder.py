"""Integration tests for GitManager, BuildManager, subprocess build_worker, and RepoPoller."""

from __future__ import annotations

from pathlib import Path

from graphify_mcp.builder import BuildManager
from graphify_mcp.config import RepoConfig, Settings
from graphify_mcp.git_manager import GitManager, scrub_secrets
from graphify_mcp.poller import RepoPoller
from graphify_mcp.store import GraphCacheManager, StateStore
from tests.conftest import git_run


def test_scrub_secrets() -> None:
    msg = "fatal: failed https://x-access-token:ghp_SECRET123@github.com Authorization: Basic YWJjZA=="
    cleaned = scrub_secrets(msg, ["ghp_SECRET123"])
    assert "ghp_SECRET123" not in cleaned
    assert "YWJjZA==" not in cleaned


async def test_git_worktree_multibranch_build_and_cleanup(
    tmp_settings: Settings, local_git_repo: tuple[Path, RepoConfig]
) -> None:
    repo_dir, repo_cfg = local_git_repo
    tmp_settings.ensure_dirs()
    store = StateStore(tmp_settings.db_path)
    cache = GraphCacheManager(max_contexts=4)
    gm = GitManager(tmp_settings)
    repos = {repo_cfg.name: repo_cfg}
    bm = BuildManager(tmp_settings, store, gm, cache, lambda: repos)

    try:
        # Bare clone + branch pattern discovery
        bare = await gm.ensure_bare_repo(repo_cfg)
        assert bare.is_dir()
        branches = await gm.list_remote_branches(repo_cfg)
        assert "main" in branches
        assert "feat/payments" in branches

        # Build main branch via isolated subprocess worker
        main_res = await bm.enqueue(repo_cfg.name, "main", fetch=False)
        assert main_res.status == "ready", f"Unexpected error: {main_res.error}"
        assert main_res.node_count > 0
        assert main_res.mode == "ast"
        assert tmp_settings.graph_json_path(repo_cfg.name, "main").is_file()

        # Build feature branch (auto-seeded from main)
        feat_res = await bm.enqueue(repo_cfg.name, "feat/payments", fetch=False)
        assert feat_res.status == "ready", f"Unexpected error: {feat_res.error}"
        assert feat_res.node_count > main_res.node_count

        # Verify graph cache loads both branches independently
        G_main, _ = cache.get(tmp_settings.graph_json_path(repo_cfg.name, "main"))
        G_feat, _ = cache.get(tmp_settings.graph_json_path(repo_cfg.name, "feat/payments"))
        main_labels = {d.get("label") for _, d in G_main.nodes(data=True)}
        feat_labels = {d.get("label") for _, d in G_feat.nodes(data=True)}
        assert "PaymentGateway" not in main_labels
        assert "PaymentGateway" in feat_labels

        # Commit a new class to feat/payments and let RepoPoller detect + rebuild it
        git_run(["checkout", "feat/payments"], repo_dir)
        (repo_dir / "refunds.py").write_text(
            "class RefundProcessor:\n    def refund(self, tx_id: str) -> bool:\n        return bool(tx_id)\n",
            encoding="utf-8",
        )
        git_run(["add", "."], repo_dir)
        git_run(["commit", "-m", "add refunds"], repo_dir)
        git_run(["checkout", "main"], repo_dir)

        poller = RepoPoller(tmp_settings, store, gm, bm, lambda: repos)
        summary = await poller.poll_once()
        assert summary["builds_enqueued"] >= 1
        # Wait for queued background rebuild to finish
        for pending in list(bm._pending.values()):
            await pending
        for task in list(bm._tasks):
            await task

        G_feat2, _ = cache.get(tmp_settings.graph_json_path(repo_cfg.name, "feat/payments"))
        feat_labels2 = {d.get("label") for _, d in G_feat2.nodes(data=True)}
        assert "RefundProcessor" in feat_labels2

        # Delete branch cleans worktree, graph dir, and store record
        deleted = await bm.delete_branch(repo_cfg.name, "feat/payments")
        assert deleted is True
        assert not tmp_settings.graph_json_path(repo_cfg.name, "feat/payments").exists()
        assert not tmp_settings.worktree_dir(repo_cfg.name, "feat/payments").exists()
        assert store.get_branch(repo_cfg.name, "feat/payments") is None
    finally:
        await bm.shutdown()
        store.close()
