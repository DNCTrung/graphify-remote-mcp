"""Isolated subprocess CLI worker that builds a knowledge graph for one worktree."""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import json
import os
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _log(msg: str) -> None:
    print(f"[build_worker] {msg}", file=sys.stderr, flush=True)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _matches_exclude(rel_posix: str, patterns: list[str]) -> bool:
    if not patterns:
        return False
    basename = rel_posix.rsplit("/", 1)[-1]
    for raw in patterns:
        pat = raw.strip().replace("\\", "/")
        if not pat:
            continue
        if fnmatch.fnmatchcase(rel_posix, pat) or fnmatch.fnmatchcase(basename, pat):
            return True
        if pat.startswith("**/") and fnmatch.fnmatchcase(rel_posix, pat[3:]):
            return True
        if pat.endswith("/**") and rel_posix.startswith(pat[:-2]):
            return True
    return False


def _resolve_file(entry: str, worktree: Path) -> Path:
    p = Path(entry)
    return p if p.is_absolute() else (worktree / p)


def _to_rel_posix(path: Path, worktree: Path) -> str:
    try:
        return path.resolve().relative_to(worktree.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _filter_paths(
    entries: list[str], worktree: Path, excludes: list[str]
) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for entry in entries:
        full = _resolve_file(entry, worktree)
        if not full.is_file():
            continue
        rel = _to_rel_posix(full, worktree)
        if rel in seen or _matches_exclude(rel, excludes):
            continue
        seen.add(rel)
        result.append(full)
    return result


def _seed_if_needed(seed_dir: Path | None, out_dir: Path) -> None:
    if seed_dir is None:
        return
    src_graph = seed_dir / "graph.json"
    dst_graph = out_dir / "graph.json"
    if src_graph.is_file() and not dst_graph.is_file():
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_graph, dst_graph)
        src_manifest = seed_dir / "manifest.json"
        if src_manifest.is_file():
            shutil.copy2(src_manifest, out_dir / "manifest.json")
        _log(f"Seeded graph output from {seed_dir}")


def _write_empty_artifacts(
    out_dir: Path,
    *,
    commit_sha: str | None,
    mode: str,
    label: str,
) -> dict[str, Any]:
    empty_graph = {
        "directed": False,
        "multigraph": False,
        "graph": {},
        "nodes": [],
        "links": [],
    }
    _atomic_write_text(out_dir / "graph.json", json.dumps(empty_graph, indent=2))
    report = (
        f"# Graph Report: {label}\n\n"
        f"- Commit: `{commit_sha or 'unknown'}`\n"
        f"- Mode: `{mode}`\n"
        "- Nodes: 0\n"
        "- Edges: 0\n"
        "- Communities: 0\n\n"
        "No extractable nodes were found in this repository snapshot.\n"
    )
    _atomic_write_text(out_dir / "GRAPH_REPORT.md", report)
    meta = {
        "commit_sha": commit_sha,
        "mode": mode,
        "built_at": _utc_now_iso(),
        "node_count": 0,
        "edge_count": 0,
        "community_count": 0,
    }
    _atomic_write_text(out_dir / "meta.json", json.dumps(meta, indent=2))
    return {"nodes": 0, "edges": 0, "communities": 0, "mode": mode}


def _merge_extractions(
    ast_res: dict[str, Any],
    sem_nodes: list[dict[str, Any]],
    sem_edges: list[dict[str, Any]],
    sem_hyperedges: list[dict[str, Any]],
) -> dict[str, Any]:
    merged_nodes: list[dict[str, Any]] = []
    seen_ids: set[Any] = set()
    for node in list(ast_res.get("nodes") or []) + sem_nodes:
        if not isinstance(node, dict):
            continue
        nid = node.get("id")
        if nid is not None:
            if nid in seen_ids:
                continue
            seen_ids.add(nid)
        merged_nodes.append(node)

    merged_edges: list[dict[str, Any]] = []
    for edge in list(ast_res.get("edges") or []) + sem_edges:
        if isinstance(edge, dict):
            merged_edges.append(edge)

    merged_hyperedges = list(ast_res.get("hyperedges") or []) + sem_hyperedges
    return {
        "nodes": merged_nodes,
        "edges": merged_edges,
        "hyperedges": merged_hyperedges,
    }


def _run_semantic_extraction(
    doc_files: list[Path],
    worktree: Path,
    cache_root: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, int], bool]:
    """Run optional Gemini semantic extraction on document/paper files."""
    if not doc_files:
        return [], [], [], {"input": 0, "output": 0}, True

    from graphify.cache import check_semantic_cache, save_semantic_cache
    from graphify.llm import extract_corpus_parallel

    doc_strs = [str(p) for p in doc_files]
    cached_nodes, cached_edges, cached_hyperedges, uncached = check_semantic_cache(
        doc_strs,
        root=worktree,
        cache_root=cache_root,
    )
    all_nodes = list(cached_nodes or [])
    all_edges = list(cached_edges or [])
    all_hyper = list(cached_hyperedges or [])
    token_cost = {"input": 0, "output": 0}

    if uncached:
        uncached_paths = [_resolve_file(entry, worktree) for entry in uncached]
        model = (os.environ.get("GRAPHIFY_GEMINI_MODEL") or "").strip() or None
        _log(f"Running Gemini semantic extraction on {len(uncached_paths)} uncached file(s)")
        llm_res = extract_corpus_parallel(
            uncached_paths,
            backend="gemini",
            model=model,
            root=worktree,
            cache_root=cache_root,
        )
        fresh_nodes = list(llm_res.get("nodes") or [])
        fresh_edges = list(llm_res.get("edges") or [])
        fresh_hyper = list(llm_res.get("hyperedges") or [])
        save_semantic_cache(
            fresh_nodes,
            fresh_edges,
            hyperedges=fresh_hyper,
            root=worktree,
            cache_root=cache_root,
        )
        all_nodes.extend(fresh_nodes)
        all_edges.extend(fresh_edges)
        all_hyper.extend(fresh_hyper)
        token_cost["input"] = int(llm_res.get("input_tokens") or 0)
        token_cost["output"] = int(llm_res.get("output_tokens") or 0)

    return all_nodes, all_edges, all_hyper, token_cost, True


def _build(args: argparse.Namespace) -> dict[str, Any]:
    worktree = Path(args.worktree).resolve()
    out_dir = Path(args.out_dir).resolve()
    seed_dir = Path(args.seed_dir).resolve() if args.seed_dir else None
    excludes: list[str] = list(args.exclude or [])
    commit_sha: str | None = args.commit_sha or None
    label: str = args.label or worktree.name
    cache_root = out_dir / ".cache"

    out_dir.mkdir(parents=True, exist_ok=True)
    cache_root.mkdir(parents=True, exist_ok=True)
    _seed_if_needed(seed_dir, out_dir)

    if args.changed_files_json:
        try:
            changed_list = json.loads(args.changed_files_json)
            if isinstance(changed_list, list):
                _log(f"Changed files hint count: {len(changed_list)}")
        except json.JSONDecodeError:
            _log("Ignoring invalid --changed-files-json argument")

    from graphify.analyze import god_nodes, suggest_questions, surprising_connections
    from graphify.build import build_from_json
    from graphify.cluster import cluster, score_all
    from graphify.detect import detect
    from graphify.export import to_json
    from graphify.extract import collect_files, extract
    from graphify.report import generate

    with contextlib.redirect_stdout(sys.stderr):
        detection = detect(
            worktree,
            extra_excludes=excludes or None,
            cache_root=cache_root,
        )
        detected_files: dict[str, list[str]] = detection.get("files") or {}
        code_entries = list(detected_files.get("code") or [])
        code_files = _filter_paths(code_entries, worktree, excludes)
        if not code_files:
            # Fallback to collect_files in case detect categorized code differently.
            fallback_code = [
                p
                for p in collect_files(worktree, root=worktree)
                if p.is_file() and not _matches_exclude(_to_rel_posix(p, worktree), excludes)
            ]
            code_files = fallback_code

        ast_res: dict[str, Any] = {"nodes": [], "edges": [], "hyperedges": []}
        if code_files:
            _log(f"Extracting AST from {len(code_files)} code file(s)")
            ast_res = extract(code_files, cache_root=cache_root, root=worktree)

        mode = "ast"
        sem_nodes: list[dict[str, Any]] = []
        sem_edges: list[dict[str, Any]] = []
        sem_hyper: list[dict[str, Any]] = []
        token_cost = {"input": 0, "output": 0}

        has_gemini_key = bool(
            (os.environ.get("GEMINI_API_KEY") or "").strip()
            or (os.environ.get("GOOGLE_API_KEY") or "").strip()
        )
        if args.semantic and has_gemini_key:
            doc_entries = list(detected_files.get("document") or []) + list(
                detected_files.get("paper") or []
            )
            doc_files = _filter_paths(doc_entries, worktree, excludes)
            try:
                (
                    sem_nodes,
                    sem_edges,
                    sem_hyper,
                    token_cost,
                    ok,
                ) = _run_semantic_extraction(doc_files, worktree, cache_root)
                if ok:
                    mode = "ast+semantic"
            except Exception as exc:
                _log(f"WARNING: Semantic extraction failed, continuing in AST mode: {exc}")
                sem_nodes, sem_edges, sem_hyper = [], [], []
                mode = "ast"
        elif args.semantic and not has_gemini_key:
            _log("WARNING: --semantic requested but GEMINI_API_KEY/GOOGLE_API_KEY is unset; using AST mode")

        merged = _merge_extractions(ast_res, sem_nodes, sem_edges, sem_hyper)
        if not merged["nodes"]:
            return _write_empty_artifacts(out_dir, commit_sha=commit_sha, mode=mode, label=label)

        G = build_from_json(merged, directed=False, root=str(worktree))
        if G.number_of_nodes() == 0:
            return _write_empty_artifacts(out_dir, commit_sha=commit_sha, mode=mode, label=label)

        communities = cluster(G)
        cohesion = score_all(G, communities)
        gods = god_nodes(G)
        surprises = surprising_connections(G, communities)
        labels = {cid: f"Community {cid}" for cid in communities}
        questions = suggest_questions(G, communities, labels)

        # Atomic write of graph.json via temp file + os.replace
        fd, tmp_name = tempfile.mkstemp(dir=str(out_dir), prefix=".graph.json.", suffix=".tmp")
        os.close(fd)
        tmp_graph = Path(tmp_name)
        try:
            to_json(
                G,
                communities,
                str(tmp_graph),
                force=True,
                built_at_commit=commit_sha,
                community_labels=labels,
            )
            os.replace(tmp_graph, out_dir / "graph.json")
        except BaseException:
            tmp_graph.unlink(missing_ok=True)
            raise

        report_md = generate(
            G,
            communities,
            cohesion,
            labels,
            gods,
            surprises,
            detection,
            token_cost,
            label,
            suggested_questions=questions,
            built_at_commit=commit_sha,
        )
        _atomic_write_text(out_dir / "GRAPH_REPORT.md", report_md)

        node_count = G.number_of_nodes()
        edge_count = G.number_of_edges()
        community_count = len(communities)
        meta = {
            "commit_sha": commit_sha,
            "mode": mode,
            "built_at": _utc_now_iso(),
            "node_count": node_count,
            "edge_count": edge_count,
            "community_count": community_count,
        }
        _atomic_write_text(out_dir / "meta.json", json.dumps(meta, indent=2))

    return {
        "nodes": node_count,
        "edges": edge_count,
        "communities": community_count,
        "mode": mode,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build graphify knowledge graph for a worktree.")
    parser.add_argument("--worktree", required=True, help="Path to checked-out git worktree.")
    parser.add_argument("--out-dir", required=True, help="Output graphify-out directory.")
    parser.add_argument("--seed-dir", default=None, help="Optional seed graphify-out directory.")
    parser.add_argument(
        "--changed-files-json",
        default=None,
        help="Optional JSON array of changed relative paths.",
    )
    parser.add_argument(
        "--semantic",
        action="store_true",
        help="Enable optional Gemini semantic extraction for docs/papers.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Glob pattern to exclude (may be repeated).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force full rebuild.",
    )
    parser.add_argument("--commit-sha", default=None, help="Commit SHA being built.")
    parser.add_argument("--label", default=None, help="Display label (e.g. repo@branch).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = _build(args)
    print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
