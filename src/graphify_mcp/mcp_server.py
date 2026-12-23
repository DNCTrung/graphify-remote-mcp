"""Multi-repo, multi-branch low-level MCP Server (supports mcp 1.x and 2.x)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import anyio
import networkx as nx
from graphify.affected import format_affected
from graphify.analyze import god_nodes as _god_nodes
from graphify.build import edge_data
from graphify.security import sanitize_label
from graphify.serve import (
    ToolError,
    _community_header,
    _cut_lines_to_budget,
    _query_graph_text,
    _resolve_single_node,
    _shortest_path_text,
)

from graphify_mcp import __version__
from graphify_mcp.auth import AuthPrincipal, current_principal, current_scope
from graphify_mcp.builder import BuildManager, BuildResult
from graphify_mcp.config import (
    RepoConfig,
    Settings,
    validate_branch_name,
    validate_repo_name,
)
from graphify_mcp.store import BranchRecord, GraphCacheManager, StateStore

SERVER_INSTRUCTIONS = (
    "This server hosts centralized, multi-repo, multi-branch Graphify knowledge graphs. "
    "Prefer calling these MCP tools (query_graph, get_node, get_neighbors, affected_nodes, "
    "compare_branches, graph_stats, list_repos, list_branches) over running local "
    "`graphify query` or `graphify update`. "
    "Always pass the current git branch (`branch`) and `repo` unless the connection URL or "
    "headers already scope them. "
    "Never run local `graphify update` on repositories managed by this server: "
    "after `git push`, or whenever `graph_stats` shows an outdated commit SHA or a "
    "`[FALLBACK: ...]` banner appears, call `sync_branch(repo=..., branch=..., wait=True)` "
    "to refresh the remote graph. "
    "Only use the `graphify-remote upload` CLI to share unpushed local WIP changes across devices. "
    "Before refactoring or opening a PR, run `affected_nodes` and `compare_branches`."
)


@dataclass(slots=True)
class _ResolvedTarget:
    repo: str
    requested_branch: str
    active_branch: str
    graph_path: Path
    fallback_banner: str
    record: BranchRecord | None

    def header(self) -> str:
        sha = self.record.commit_sha[:7] if self.record and self.record.commit_sha else "-"
        mode = self.record.mode if self.record and self.record.mode else "-"
        prefix = f"{self.fallback_banner}\n" if self.fallback_banner else ""
        return f"{prefix}[{self.repo}@{self.active_branch} | sha={sha} | mode={mode}]\n"


def _repo_branch_props() -> dict[str, Any]:
    return {
        "repo": {
            "type": "string",
            "description": "Repository identifier (optional if scoped via URL/header or default repo).",
        },
        "branch": {
            "type": "string",
            "description": "Branch name (optional if scoped via URL/header or repo default branch).",
        },
    }


def _tool_definitions(types: Any) -> list[Any]:
    rb = _repo_branch_props()
    return [
        types.Tool(
            name="query_graph",
            description="Query the knowledge graph using BFS/DFS traversal around question terms.",
            inputSchema={
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Natural language question or keywords."},
                    "mode": {
                        "type": "string",
                        "enum": ["bfs", "dfs"],
                        "default": "bfs",
                        "description": "Traversal mode (bfs or dfs).",
                    },
                    "depth": {"type": "integer", "default": 3, "minimum": 1, "maximum": 8},
                    "token_budget": {"type": "integer", "default": 2000, "minimum": 100},
                    "context_filter": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional context/file filter terms.",
                    },
                    **rb,
                },
                "required": ["question"],
            },
        ),
        types.Tool(
            name="get_node",
            description="Look up a single node by label or node ID and show its metadata.",
            inputSchema={
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Node label or exact node ID."},
                    **rb,
                },
                "required": ["label"],
            },
        ),
        types.Tool(
            name="get_neighbors",
            description="List incoming and outgoing edges for a node.",
            inputSchema={
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Node label or exact node ID."},
                    "relation_filter": {
                        "type": "string",
                        "default": "",
                        "description": "Optional case-insensitive substring filter on edge relation.",
                    },
                    "token_budget": {"type": "integer", "default": 2000, "minimum": 100},
                    **rb,
                },
                "required": ["label"],
            },
        ),
        types.Tool(
            name="get_community",
            description="List nodes belonging to a graph community ID.",
            inputSchema={
                "type": "object",
                "properties": {
                    "community_id": {"type": "integer", "description": "Community integer ID."},
                    "token_budget": {"type": "integer", "default": 2000, "minimum": 100},
                    **rb,
                },
                "required": ["community_id"],
            },
        ),
        types.Tool(
            name="god_nodes",
            description="Return the top most-connected nodes in the graph.",
            inputSchema={
                "type": "object",
                "properties": {
                    "top_n": {"type": "integer", "default": 10, "minimum": 1},
                    "exclude_hubs_percentile": {
                        "type": "number",
                        "description": "Optional percentile threshold (0-100) to exclude ultra-hubs.",
                    },
                    **rb,
                },
            },
        ),
        types.Tool(
            name="graph_stats",
            description="Show node, edge, community, and confidence breakdown statistics.",
            inputSchema={
                "type": "object",
                "properties": {**rb},
            },
        ),
        types.Tool(
            name="shortest_path",
            description="Find the shortest path between two nodes.",
            inputSchema={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "Source node label or ID."},
                    "target": {"type": "string", "description": "Target node label or ID."},
                    "max_hops": {"type": "integer", "default": 8, "minimum": 1},
                    "undirected": {"type": "boolean", "default": False},
                    **rb,
                },
                "required": ["source", "target"],
            },
        ),
        types.Tool(
            name="affected_nodes",
            description="Compute blast radius of nodes affected by a symbol, node ID, or file path.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Symbol, node ID, or file path."},
                    "depth": {"type": "integer", "default": 2, "minimum": 1, "maximum": 6},
                    **rb,
                },
                "required": ["query"],
            },
        ),
        types.Tool(
            name="get_graph_report",
            description="Return the full GRAPH_REPORT.md for a repository branch.",
            inputSchema={
                "type": "object",
                "properties": {**rb},
            },
        ),
        types.Tool(
            name="list_repos",
            description="List repositories accessible to the current authenticated token.",
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="list_branches",
            description="List indexed branches for a repository (or all accessible repositories).",
            inputSchema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Optional repository filter."},
                },
            },
        ),
        types.Tool(
            name="sync_branch",
            description=(
                "Trigger a remote git sync/build for a repo branch (requires write role). "
                "Use this instead of local `graphify update` after `git push`, when `graph_stats` "
                "reports an outdated commit SHA, or when a `[FALLBACK: ...]` banner appears."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    **rb,
                    "wait": {"type": "boolean", "default": False},
                    "force": {"type": "boolean", "default": False},
                    "semantic": {
                        "type": "boolean",
                        "description": "Override semantic extraction setting for this build.",
                    },
                },
            },
        ),
        types.Tool(
            name="compare_branches",
            description="Compare two branch graphs of a repository (node/edge deltas, added/removed nodes, modified files, impacted communities).",
            inputSchema={
                "type": "object",
                "properties": {
                    "base_branch": {"type": "string", "description": "Base branch name (e.g. main)."},
                    "head_branch": {"type": "string", "description": "Head branch name (e.g. feat/auth)."},
                    "repo": {"type": "string", "description": "Repository name (optional if scoped)."},
                    "max_items": {"type": "integer", "default": 30, "minimum": 1, "maximum": 200},
                },
                "required": ["base_branch", "head_branch"],
            },
        ),
    ]


def _safe_int(value: Any, default: int, name: str, *, min_val: int | None = None, max_val: int | None = None) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ToolError(f"{name} must be an integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{name} must be an integer.") from exc
    if min_val is not None and parsed < min_val:
        parsed = min_val
    if max_val is not None and parsed > max_val:
        parsed = max_val
    return parsed


def _format_build_result(result: BuildResult) -> str:
    payload = {
        "repo": result.repo,
        "branch": result.branch,
        "commit_sha": result.commit_sha,
        "status": result.status,
        "mode": result.mode,
        "node_count": result.node_count,
        "edge_count": result.edge_count,
        "community_count": result.community_count,
        "error": result.error,
    }
    return json.dumps(payload, indent=2)


def _node_label_map(G: nx.Graph) -> dict[str, str]:
    return {
        str(nid): sanitize_label(str(data.get("label") or nid))
        for nid, data in G.nodes(data=True)
    }


def _file_signatures(G: nx.Graph) -> dict[str, set[tuple[str, str, str]]]:
    sigs: dict[str, set[tuple[str, str, str]]] = {}
    for nid, data in G.nodes(data=True):
        sf = str(data.get("source_file") or "").strip()
        if not sf:
            continue
        sig = (
            str(nid),
            str(data.get("label") or ""),
            str(data.get("file_type") or ""),
        )
        sigs.setdefault(sf, set()).add(sig)
    return sigs


def _compare_graphs_text(
    repo: str,
    base_branch: str,
    head_branch: str,
    G_base: nx.Graph,
    G_head: nx.Graph,
    comm_base: dict[int, list[str]],
    comm_head: dict[int, list[str]],
    max_items: int,
) -> str:
    base_nodes = set(G_base.nodes())
    head_nodes = set(G_head.nodes())
    added_ids = sorted(head_nodes - base_nodes, key=str)
    removed_ids = sorted(base_nodes - head_nodes, key=str)

    base_labels = _node_label_map(G_base)
    head_labels = _node_label_map(G_head)

    base_sigs = _file_signatures(G_base)
    head_sigs = _file_signatures(G_head)
    all_files = sorted(set(base_sigs) | set(head_sigs))
    modified_files = [f for f in all_files if base_sigs.get(f) != head_sigs.get(f)]

    impacted_communities: set[str] = set()
    for nid in removed_ids:
        data = G_base.nodes[nid]
        cname = data.get("community_name") or data.get("community")
        if cname is not None and str(cname) != "":
            impacted_communities.add(sanitize_label(str(cname)))
    for nid in added_ids:
        data = G_head.nodes[nid]
        cname = data.get("community_name") or data.get("community")
        if cname is not None and str(cname) != "":
            impacted_communities.add(sanitize_label(str(cname)))

    n_delta = G_head.number_of_nodes() - G_base.number_of_nodes()
    e_delta = G_head.number_of_edges() - G_base.number_of_edges()
    c_delta = len(comm_head) - len(comm_base)

    lines = [
        f"Branch comparison: {repo} ({base_branch} -> {head_branch})",
        f"  Nodes: {G_base.number_of_nodes()} -> {G_head.number_of_nodes()} ({n_delta:+d})",
        f"  Edges: {G_base.number_of_edges()} -> {G_head.number_of_edges()} ({e_delta:+d})",
        f"  Communities: {len(comm_base)} -> {len(comm_head)} ({c_delta:+d})",
        f"  Added nodes: {len(added_ids)}",
        f"  Removed nodes: {len(removed_ids)}",
        f"  Modified source files: {len(modified_files)}",
        f"  Impacted communities: {len(impacted_communities)}",
    ]

    if added_ids:
        lines.append("\nAdded nodes:")
        for nid in added_ids[:max_items]:
            sf = sanitize_label(str(G_head.nodes[nid].get("source_file") or ""))
            suffix = f" [{sf}]" if sf else ""
            lines.append(f"  + {head_labels[str(nid)]}{suffix}")
        if len(added_ids) > max_items:
            lines.append(f"  ... ({len(added_ids) - max_items} more)")

    if removed_ids:
        lines.append("\nRemoved nodes:")
        for nid in removed_ids[:max_items]:
            sf = sanitize_label(str(G_base.nodes[nid].get("source_file") or ""))
            suffix = f" [{sf}]" if sf else ""
            lines.append(f"  - {base_labels[str(nid)]}{suffix}")
        if len(removed_ids) > max_items:
            lines.append(f"  ... ({len(removed_ids) - max_items} more)")

    if modified_files:
        lines.append("\nModified source files:")
        for f in modified_files[:max_items]:
            lines.append(f"  ~ {sanitize_label(f)}")
        if len(modified_files) > max_items:
            lines.append(f"  ... ({len(modified_files) - max_items} more)")

    if impacted_communities:
        sorted_comms = sorted(impacted_communities)
        lines.append("\nImpacted communities:")
        for c in sorted_comms[:max_items]:
            lines.append(f"  * {c}")
        if len(sorted_comms) > max_items:
            lines.append(f"  ... ({len(sorted_comms) - max_items} more)")

    return "\n".join(lines)


def _format_graph_stats(G: nx.Graph, communities: dict[int, list[str]]) -> str:
    confs = [str(d.get("confidence", "EXTRACTED")) for _, _, d in G.edges(data=True)]
    total = len(confs) or 1
    return (
        f"Nodes: {G.number_of_nodes()}\n"
        f"Edges: {G.number_of_edges()}\n"
        f"Communities: {len(communities)}\n"
        f"EXTRACTED: {round(confs.count('EXTRACTED') / total * 100)}%\n"
        f"INFERRED: {round(confs.count('INFERRED') / total * 100)}%\n"
        f"AMBIGUOUS: {round(confs.count('AMBIGUOUS') / total * 100)}%"
    )


def _format_neighbors(G: nx.Graph, nid: str, rel_filter: str) -> list[str]:
    needle = rel_filter.lower().strip()
    lines: list[str] = []

    for nb in G.successors(nid):
        d = edge_data(G, nid, nb)
        rel = str(d.get("relation", ""))
        if needle and needle not in rel.lower():
            continue
        conf = sanitize_label(str(d.get("confidence", "EXTRACTED")))
        loc = str(d.get("source_location") or "")
        at = f" at={sanitize_label(str(d.get('source_file') or ''))}:{sanitize_label(loc)}" if loc else ""
        lines.append(f"  --> {sanitize_label(str(G.nodes[nb].get('label', nb)))} [{sanitize_label(rel)}] [{conf}]{at}")

    for nb in G.predecessors(nid):
        d = edge_data(G, nb, nid)
        rel = str(d.get("relation", ""))
        if needle and needle not in rel.lower():
            continue
        conf = sanitize_label(str(d.get("confidence", "EXTRACTED")))
        loc = str(d.get("source_location") or "")
        at = f" at={sanitize_label(str(d.get('source_file') or ''))}:{sanitize_label(loc)}" if loc else ""
        lines.append(f"  <-- {sanitize_label(str(G.nodes[nb].get('label', nb)))} [{sanitize_label(rel)}] [{conf}]{at}")

    return lines


def _format_node(G: nx.Graph, nid: str) -> str:
    d = G.nodes[nid]
    lines = [
        f"Node: {sanitize_label(str(d.get('label', nid)))}",
        f"  ID: {sanitize_label(str(nid))}",
        f"  Source: {sanitize_label(str(d.get('source_file', '')))} {sanitize_label(str(d.get('source_location', '')))}",
        f"  Type: {sanitize_label(str(d.get('file_type', '')))}",
        f"  Community: {sanitize_label(str(d.get('community_name') or d.get('community', '')))}",
        f"  Degree: {G.degree(nid)}",
    ]
    attrs = d.get("attributes")
    if isinstance(attrs, dict) and attrs:
        raw_attrs = json.dumps(attrs, sort_keys=True)
        if len(raw_attrs) > 1000:
            raw_attrs = raw_attrs[:997] + "..."
        lines.append(f"  Attributes: {sanitize_label(raw_attrs)}")
    return "\n".join(lines)


def build_mcp_server(
    settings: Settings,
    store: StateStore,
    cache: GraphCacheManager,
    build_manager: BuildManager,
    repos_provider: Callable[[], dict[str, RepoConfig]],
) -> Any:
    """Build the shared low-level MCP server compatible with mcp 1.x and 2.x."""
    from mcp import types
    from mcp.server import Server

    def _require_principal() -> AuthPrincipal:
        principal = current_principal.get()
        if principal is None:
            raise ToolError("Unauthorized: missing authentication context.")
        return principal

    def _default_repo_name(repos: dict[str, RepoConfig]) -> str | None:
        if settings.default_repo:
            return settings.default_repo
        if repos:
            return next(iter(repos))
        known = store.list_known_repos()
        return known[0] if known else None

    def _resolve_repo_name(repo_arg: str | None, principal: AuthPrincipal) -> str:
        scope_repo, _ = current_scope.get()
        repos = repos_provider()
        raw_repo = (repo_arg or scope_repo or _default_repo_name(repos) or "").strip()
        if not raw_repo:
            raise ToolError(
                "No repository specified and no default repository is configured. "
                "Pass 'repo' or call list_repos."
            )
        try:
            repo = validate_repo_name(raw_repo)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if not principal.can_access_repo(repo):
            raise ToolError(f"Access denied to repository '{repo}'.")
        return repo

    def _repo_default_branch(repo: str, repos: dict[str, RepoConfig]) -> str:
        cfg = repos.get(repo)
        if cfg is not None:
            return cfg.default_branch
        branches = store.list_branches(repo)
        if branches:
            for b in branches:
                if b.branch in ("main", "master"):
                    return b.branch
            return branches[0].branch
        return "main"

    def _resolve_target(
        repo_arg: str | None, branch_arg: str | None, *, require_graph: bool = True
    ) -> _ResolvedTarget:
        principal = _require_principal()
        repos = repos_provider()
        repo = _resolve_repo_name(repo_arg, principal)
        _, scope_branch = current_scope.get()
        default_branch = _repo_default_branch(repo, repos)
        raw_branch = (branch_arg or scope_branch or default_branch).strip()
        try:
            requested_branch = validate_branch_name(raw_branch)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        active_branch = requested_branch
        fallback_banner = ""
        graph_path = settings.graph_json_path(repo, requested_branch)

        if require_graph and not graph_path.is_file():
            if requested_branch != default_branch:
                if repo in repos:
                    with contextlib.suppress(Exception):
                        build_manager.enqueue(repo, requested_branch)
                default_path = settings.graph_json_path(repo, default_branch)
                if default_path.is_file():
                    active_branch = default_branch
                    graph_path = default_path
                    fallback_banner = (
                        f"[FALLBACK: branch '{requested_branch}' is indexing — "
                        f"showing '{default_branch}' results]"
                    )
                else:
                    raise ToolError(
                        f"No graph indexed for '{repo}@{requested_branch}' "
                        f"(and fallback '{default_branch}' is not available)."
                    )
            else:
                raise ToolError(
                    f"No graph indexed for '{repo}@{requested_branch}'. "
                    "Upload a graph or call sync_branch first."
                )

        with contextlib.suppress(Exception):
            store.touch_branch_queried(repo, active_branch)
        record = store.get_branch(repo, active_branch)
        return _ResolvedTarget(
            repo=repo,
            requested_branch=requested_branch,
            active_branch=active_branch,
            graph_path=graph_path,
            fallback_banner=fallback_banner,
            record=record,
        )

    async def _load_cached(path: Path) -> tuple[nx.Graph, dict[int, list[str]]]:
        try:
            return await anyio.to_thread.run_sync(cache.get, path)
        except (FileNotFoundError, RuntimeError) as exc:
            raise ToolError(str(exc)) from exc

    async def _handle_query_graph(args: dict[str, Any]) -> str:
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ToolError("question must be a non-empty string.")
        mode = str(args.get("mode") or "bfs").lower()
        if mode not in ("bfs", "dfs"):
            mode = "bfs"
        depth = _safe_int(args.get("depth"), 3, "depth", min_val=1, max_val=8)
        token_budget = _safe_int(args.get("token_budget"), 2000, "token_budget", min_val=100)
        raw_cf = args.get("context_filter")
        context_filter: list[str] | None = None
        if isinstance(raw_cf, list):
            context_filter = [str(x) for x in raw_cf if x is not None]
        elif isinstance(raw_cf, str) and raw_cf.strip():
            context_filter = [raw_cf.strip()]

        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)
        body = await anyio.to_thread.run_sync(
            lambda: _query_graph_text(
                G,
                question,
                mode=mode,
                depth=depth,
                token_budget=token_budget,
                context_filters=context_filter,
                graph_path=str(target.graph_path),
            )
        )
        return target.header() + body

    async def _handle_get_node(args: dict[str, Any]) -> str:
        label = str(args.get("label") or args.get("node_id") or args.get("id") or "").strip()
        if not label:
            raise ToolError("Provide a node label.")
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)

        def _run() -> str:
            nid, err = _resolve_single_node(G, label)
            if err:
                return err
            assert nid is not None
            return _format_node(G, nid)

        return target.header() + await anyio.to_thread.run_sync(_run)

    async def _handle_get_neighbors(args: dict[str, Any]) -> str:
        label = str(args.get("label") or args.get("node_id") or args.get("id") or "").strip()
        if not label:
            raise ToolError("Provide a node label.")
        rel_filter = str(args.get("relation_filter") or "")
        token_budget = _safe_int(args.get("token_budget"), 2000, "token_budget", min_val=100)
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)

        def _run() -> str:
            nid, err = _resolve_single_node(G, label)
            if err:
                return err
            assert nid is not None
            lines = [f"Neighbors of {sanitize_label(str(G.nodes[nid].get('label', nid)))}:"]
            lines.extend(_format_neighbors(G, nid, rel_filter))
            return _cut_lines_to_budget(
                lines,
                token_budget,
                "Narrow with relation_filter or use get_node for a specific symbol",
            )

        return target.header() + await anyio.to_thread.run_sync(_run)

    async def _handle_get_community(args: dict[str, Any]) -> str:
        cid = _safe_int(args.get("community_id"), -1, "community_id")
        if cid < 0:
            raise ToolError("community_id must be a non-negative integer.")
        token_budget = _safe_int(args.get("token_budget"), 2000, "token_budget", min_val=100)
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, communities = await _load_cached(target.graph_path)

        def _run() -> str:
            nodes = communities.get(cid, [])
            if not nodes:
                return f"Community {cid} not found."
            header = _community_header(cid, G.nodes[nodes[0]].get("community_name"))
            lines = [f"{header} ({len(nodes)} nodes):"]
            for n in nodes:
                d = G.nodes[n]
                lines.append(
                    f"  {sanitize_label(str(d.get('label', n)))} "
                    f"[{sanitize_label(str(d.get('source_file', '')))}]"
                )
            return _cut_lines_to_budget(
                lines,
                token_budget,
                "Raise token_budget or use get_node for specific members",
            )

        return target.header() + await anyio.to_thread.run_sync(_run)

    async def _handle_god_nodes(args: dict[str, Any]) -> str:
        top_n = _safe_int(args.get("top_n"), 10, "top_n", min_val=1)
        raw_pct = args.get("exclude_hubs_percentile")
        pct_val: float | None = None
        if raw_pct is not None:
            if isinstance(raw_pct, bool):
                raise ToolError("exclude_hubs_percentile must be a number.")
            try:
                pct_val = float(raw_pct)
            except (TypeError, ValueError) as exc:
                raise ToolError("exclude_hubs_percentile must be a number.") from exc
            if not math.isfinite(pct_val) or pct_val < 0 or pct_val > 100:
                raise ToolError("exclude_hubs_percentile must be between 0 and 100.")
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)

        def _run() -> str:
            nodes = _god_nodes(G, top_n=top_n, exclude_hubs_percentile=pct_val)
            lines = ["God nodes (most connected):"]
            for i, n in enumerate(nodes, 1):
                lines.append(f"  {i}. {sanitize_label(str(n.get('label', '')))} - {n.get('degree', 0)} edges")
            return "\n".join(lines)

        return target.header() + await anyio.to_thread.run_sync(_run)

    async def _handle_graph_stats(args: dict[str, Any]) -> str:
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, communities = await _load_cached(target.graph_path)
        body = await anyio.to_thread.run_sync(_format_graph_stats, G, communities)
        return target.header() + body

    async def _handle_shortest_path(args: dict[str, Any]) -> str:
        if not args.get("source") or not args.get("target"):
            raise ToolError("Both 'source' and 'target' are required.")
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)
        body = await anyio.to_thread.run_sync(_shortest_path_text, G, args)
        return target.header() + body

    async def _handle_affected_nodes(args: dict[str, Any]) -> str:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ToolError("Provide a non-empty 'query' (symbol, node ID, or file path).")
        depth = _safe_int(args.get("depth"), 2, "depth", min_val=1, max_val=6)
        target = _resolve_target(args.get("repo"), args.get("branch"))
        G, _ = await _load_cached(target.graph_path)
        body = await anyio.to_thread.run_sync(
            lambda: format_affected(G, query, depth=depth)
        )
        return target.header() + body

    async def _handle_get_graph_report(args: dict[str, Any]) -> str:
        target = _resolve_target(args.get("repo"), args.get("branch"), require_graph=False)
        report_path = settings.report_path(target.repo, target.active_branch)
        if not report_path.is_file():
            raise ToolError(
                f"GRAPH_REPORT.md not found for '{target.repo}@{target.active_branch}'."
            )
        text = await anyio.to_thread.run_sync(report_path.read_text, "utf-8")
        return target.header() + text

    async def _handle_list_repos(_args: dict[str, Any]) -> str:
        principal = _require_principal()
        repos = repos_provider()
        names = sorted(set(repos.keys()) | set(store.list_known_repos()))
        accessible = []
        for name in names:
            if not principal.can_access_repo(name):
                continue
            cfg = repos.get(name)
            branches = store.list_branches(name)
            accessible.append(
                {
                    "name": name,
                    "source": "git" if cfg is not None else "upload",
                    "default_branch": cfg.default_branch if cfg is not None else _repo_default_branch(name, repos),
                    "branch_count": len(branches),
                }
            )
        return json.dumps({"repos": accessible}, indent=2)

    async def _handle_list_branches(args: dict[str, Any]) -> str:
        principal = _require_principal()
        repo_filter = args.get("repo")
        if repo_filter:
            try:
                repo = validate_repo_name(str(repo_filter))
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            if not principal.can_access_repo(repo):
                raise ToolError(f"Access denied to repository '{repo}'.")
            branches = store.list_branches(repo)
        else:
            branches = [b for b in store.list_branches() if principal.can_access_repo(b.repo)]
        return json.dumps({"branches": [b.to_dict() for b in branches]}, indent=2)

    async def _handle_sync_branch(args: dict[str, Any]) -> str:
        principal = _require_principal()
        if not principal.has_role("write"):
            raise ToolError("Forbidden: sync_branch requires 'write' or 'admin' role.")
        repos = repos_provider()
        repo = _resolve_repo_name(args.get("repo"), principal)
        if repo not in repos:
            raise ToolError(f"Repository '{repo}' is not configured as a git-backed repo.")
        _, scope_branch = current_scope.get()
        raw_branch = args.get("branch") or scope_branch or repos[repo].default_branch
        try:
            branch = validate_branch_name(str(raw_branch))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        force = bool(args.get("force", False))
        semantic = args.get("semantic")
        semantic_bool = None if semantic is None else bool(semantic)
        wait = bool(args.get("wait", False))

        fut = build_manager.enqueue(repo, branch, force=force, semantic=semantic_bool)
        if wait:
            timeout = max(30, int(settings.build_timeout_seconds))
            try:
                result = await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
            except TimeoutError as exc:
                raise ToolError(f"Timed out waiting for build of {repo}@{branch}.") from exc
            return _format_build_result(result)
        return json.dumps(
            {
                "repo": repo,
                "branch": branch,
                "status": "queued",
                "force": force,
                "semantic": semantic_bool,
            },
            indent=2,
        )

    async def _handle_compare_branches(args: dict[str, Any]) -> str:
        principal = _require_principal()
        repo = _resolve_repo_name(args.get("repo"), principal)
        try:
            base_branch = validate_branch_name(str(args.get("base_branch") or ""))
            head_branch = validate_branch_name(str(args.get("head_branch") or ""))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        max_items = _safe_int(args.get("max_items"), 30, "max_items", min_val=1, max_val=200)

        base_path = settings.graph_json_path(repo, base_branch)
        head_path = settings.graph_json_path(repo, head_branch)
        if not base_path.is_file():
            raise ToolError(f"Base branch graph not found: {repo}@{base_branch}")
        if not head_path.is_file():
            raise ToolError(f"Head branch graph not found: {repo}@{head_branch}")

        G_base, comm_base = await _load_cached(base_path)
        G_head, comm_head = await _load_cached(head_path)
        return await anyio.to_thread.run_sync(
            _compare_graphs_text,
            repo,
            base_branch,
            head_branch,
            G_base,
            G_head,
            comm_base,
            comm_head,
            max_items,
        )

    handlers: dict[str, Any] = {
        "query_graph": _handle_query_graph,
        "get_node": _handle_get_node,
        "get_neighbors": _handle_get_neighbors,
        "get_community": _handle_get_community,
        "god_nodes": _handle_god_nodes,
        "graph_stats": _handle_graph_stats,
        "shortest_path": _handle_shortest_path,
        "affected_nodes": _handle_affected_nodes,
        "get_graph_report": _handle_get_graph_report,
        "list_repos": _handle_list_repos,
        "list_branches": _handle_list_branches,
        "sync_branch": _handle_sync_branch,
        "compare_branches": _handle_compare_branches,
    }

    async def list_tools() -> list[Any]:
        return _tool_definitions(types)

    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[Any]:
        handler = handlers.get(name)
        if handler is None:
            raise ToolError(f"Unknown tool: {name}")
        text = await handler(dict(arguments or {}))
        return [types.TextContent(type="text", text=text)]

    async def list_resources() -> list[Any]:
        return [
            types.Resource(
                uri="graphify://repos",
                name="Repositories",
                description="JSON list of repositories accessible to the current token.",
                mimeType="application/json",
            )
        ]

    async def list_resource_templates() -> list[Any]:
        return [
            types.ResourceTemplate(
                uriTemplate="graphify://{repo}/{branch}/report",
                name="Branch Graph Report",
                description="GRAPH_REPORT.md for a specific repository and branch.",
                mimeType="text/markdown",
            ),
            types.ResourceTemplate(
                uriTemplate="graphify://{repo}/{branch}/stats",
                name="Branch Graph Stats",
                description="Graph statistics for a specific repository and branch.",
                mimeType="text/plain",
            ),
        ]

    async def read_resource(uri: Any) -> tuple[str, str]:
        uri_str = str(uri)
        if uri_str == "graphify://repos":
            return await _handle_list_repos({}), "application/json"

        if uri_str.startswith("graphify://"):
            rest = uri_str[len("graphify://") :]
            for suffix, kind in (("/report", "report"), ("/stats", "stats")):
                if rest.endswith(suffix):
                    pair = rest[: -len(suffix)]
                    repo_raw, sep, branch_raw = pair.partition("/")
                    if not sep or not repo_raw or not branch_raw:
                        break
                    repo = unquote(repo_raw)
                    branch = unquote(branch_raw)
                    if kind == "report":
                        return await _handle_get_graph_report({"repo": repo, "branch": branch}), "text/markdown"
                    return await _handle_graph_stats({"repo": repo, "branch": branch}), "text/plain"

        raise ToolError(f"Unknown resource URI: {uri_str}")

    if hasattr(Server, "list_tools"):
        # mcp 1.x decorator-based API.
        server = Server("graphify-remote", instructions=SERVER_INSTRUCTIONS)
        server.list_tools()(list_tools)

        async def _call_tool_v1(name: str, arguments: dict[str, Any]):
            return await call_tool(name, arguments)

        server.call_tool()(_call_tool_v1)
        server.list_resources()(list_resources)
        if hasattr(Server, "list_resource_templates"):
            server.list_resource_templates()(list_resource_templates)

        async def _read_resource_v1(uri: Any) -> str:
            text, _mime = await read_resource(uri)
            return text

        server.read_resource()(_read_resource_v1)
    else:
        # mcp 2.x constructor callback API.
        async def _on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
            return types.ListToolsResult(tools=await list_tools())

        async def _on_call_tool(ctx: Any, params: Any) -> types.CallToolResult:
            try:
                content = await call_tool(params.name, dict(params.arguments or {}))
            except ToolError as exc:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=str(exc))],
                    isError=True,
                )
            except Exception as exc:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=f"Error executing {params.name}: {exc}")],
                    isError=True,
                )
            return types.CallToolResult(content=content)

        async def _on_list_resources(ctx: Any, params: Any) -> types.ListResourcesResult:
            return types.ListResourcesResult(resources=await list_resources())

        async def _on_list_resource_templates(
            ctx: Any, params: Any
        ) -> types.ListResourceTemplatesResult:
            return types.ListResourceTemplatesResult(
                resourceTemplates=await list_resource_templates()
            )

        async def _on_read_resource(ctx: Any, params: Any) -> types.ReadResourceResult:
            text, mime = await read_resource(params.uri)
            return types.ReadResourceResult(
                contents=[types.TextResourceContents(uri=str(params.uri), mimeType=mime, text=text)]
            )

        server = Server(
            "graphify-remote",
            version=__version__,
            instructions=SERVER_INSTRUCTIONS,
            on_list_tools=_on_list_tools,
            on_call_tool=_on_call_tool,
            on_list_resources=_on_list_resources,
            on_list_resource_templates=_on_list_resource_templates,
            on_read_resource=_on_read_resource,
        )

    return server
