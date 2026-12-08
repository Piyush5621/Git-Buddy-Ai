"""Structural RAG context retrieval using AST symbols, CodeDependency edges, and BFS."""
import os
import time

from ..models import CodeSymbol, Repository, RepositoryFile, RepositoryIndexVersion
from .dependencies import bfs_related_files
from .file_filter import evaluate_file_path

DEFAULT_MAX_BFS_DEPTH = int(os.getenv("RAG_MAX_BFS_DEPTH", "2"))
DEFAULT_MAX_SNIPPETS = int(os.getenv("RAG_MAX_SNIPPETS", "10"))
DEFAULT_MAX_LINES_PER_SNIPPET = int(os.getenv("RAG_MAX_LINES_PER_SNIPPET", "100"))
DEFAULT_MAX_TOTAL_CHARS = int(os.getenv("RAG_MAX_TOTAL_CHARS", "15000"))
BOUNDED_FILE_CONTEXT_LINES = 40


def _extract_lines(content: str, start_line: int, end_line: int, max_lines: int) -> tuple[str, int, int, bool]:
    all_lines = (content or "").splitlines()
    if not all_lines:
        return "", 0, 0, False
    start = max(1, start_line)
    end = min(len(all_lines), max(start, end_line))
    truncated = False
    if end - start + 1 > max_lines:
        end = start + max_lines - 1
        truncated = True
    snippet = "\n".join(all_lines[start - 1 : end])
    return snippet, start, end, truncated


def _normalize_changed_files(changed_files) -> list[dict]:
    normalized = []
    for item in changed_files or []:
        if isinstance(item, str):
            normalized.append({"path": item.strip(), "change_type": "modified", "lines": []})
        elif isinstance(item, dict) and item.get("path"):
            lines = list(item.get("lines") or [])
            if not lines and item.get("start_line"):
                s = int(item["start_line"])
                e = int(item.get("end_line") or s)
                lines = list(range(s, min(e, s + 500) + 1))
            normalized.append(
                {
                    "path": str(item["path"]).strip(),
                    "change_type": str(item.get("change_type") or "modified").lower(),
                    "lines": lines,
                }
            )
    return normalized


def _resolve_index_for_commit(repository: Repository, target_commit: str | None):
    active = repository.active_index
    if target_commit:
        matched = (
            RepositoryIndexVersion.objects.filter(
                repository=repository,
                commit_sha=target_commit,
                status__in=(RepositoryIndexVersion.STATUS_COMPLETE, RepositoryIndexVersion.STATUS_PARTIAL),
            )
            .order_by("-created_at")
            .first()
        )
        if matched:
            return matched, None
        if active:
            return None, {
                "status": "index_mismatch",
                "expected_commit": target_commit,
                "indexed_commit": active.commit_sha,
            }
        return None, {"status": "context_unavailable", "expected_commit": target_commit, "indexed_commit": ""}

    if active and active.status in (RepositoryIndexVersion.STATUS_COMPLETE, RepositoryIndexVersion.STATUS_PARTIAL):
        return active, None
    return None, {"status": "context_unavailable", "expected_commit": "", "indexed_commit": ""}


def _overlapping_symbols(symbols: list[CodeSymbol], lines: list[int]) -> list[CodeSymbol]:
    if not lines:
        return [s for s in symbols if s.parent_id is None][:3]
    min_l, max_l = min(lines), max(lines)
    hits = [s for s in symbols if s.start_line <= max_l and s.end_line >= min_l]
    # Prefer enclosing functions/classes without duplicating nested children already inside a selected parent.
    hits.sort(key=lambda s: (s.start_line, -(s.end_line - s.start_line)))
    selected = []
    for sym in hits:
        if any(p.start_line <= sym.start_line and sym.end_line <= p.end_line for p in selected):
            continue
        selected.append(sym)
    return selected


def retrieve_repository_context(
    repository: Repository,
    changed_files: list,
    target_commit: str | None = None,
    max_bfs_depth: int = DEFAULT_MAX_BFS_DEPTH,
    max_snippets: int = DEFAULT_MAX_SNIPPETS,
    max_lines_per_snippet: int = DEFAULT_MAX_LINES_PER_SNIPPET,
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS,
) -> dict:
    """Retrieve prioritized, budget-bounded repository context for changed files."""
    t0 = time.monotonic()
    normalized_changes = _normalize_changed_files(changed_files)
    index_version, err_info = _resolve_index_for_commit(repository, target_commit)

    if index_version is None:
        return {
            "repository": repository.full_name,
            "commit_sha": err_info.get("indexed_commit", ""),
            "expected_commit": err_info.get("expected_commit", ""),
            "status": err_info["status"],
            "changed_files": [c["path"] for c in normalized_changes],
            "context": [],
            "statistics": {
                "selected_files": 0,
                "selected_snippets": 0,
                "total_lines": 0,
                "total_chars": 0,
                "truncated_snippets": 0,
                "omitted_snippets": 0,
                "duration_ms": round((time.monotonic() - t0) * 1000, 2),
            },
        }

    depth_limit = min(max(int(max_bfs_depth), 1), 2)
    files_by_path = {
        f.path: f
        for f in RepositoryFile.objects.filter(index_version=index_version).prefetch_related("symbols")
    }
    files_by_id = {f.id: f for f in files_by_path.values()}

    candidates = []  # (priority, file_obj, symbol_name, start_line, end_line, reason)
    changed_file_objs = []

    for change in normalized_changes:
        path = change["path"]
        if change["change_type"] == "deleted":
            continue
        if not evaluate_file_path(path)["eligible"]:
            continue
        repo_file = files_by_path.get(path)
        if not repo_file or not repo_file.content:
            continue
        changed_file_objs.append((repo_file, change["lines"]))

        symbols = list(repo_file.symbols.all())
        if repo_file.parse_status == RepositoryFile.PARSE_PARSED and symbols:
            matched_syms = _overlapping_symbols(symbols, change["lines"])
            if matched_syms:
                for sym in matched_syms:
                    candidates.append(
                        (1, repo_file, sym.qualified_name, sym.start_line, sym.end_line, "Changed symbol")
                    )
                continue

        # Fallback for non-Python files or module-level changes without matching symbols
        lines = change["lines"]
        if lines:
            s_line = max(1, min(lines) - 5)
            e_line = min(repo_file.line_count or 1, max(lines) + 10)
        else:
            s_line = 1
            e_line = min(repo_file.line_count or BOUNDED_FILE_CONTEXT_LINES, BOUNDED_FILE_CONTEXT_LINES)
        reason = "Changed non-Python source" if repo_file.language != "python" else "Changed module-level code"
        candidates.append((1, repo_file, "", s_line, e_line, reason))

    changed_ids = {rf.id for rf, _ in changed_file_objs}
    matched_changed_symbols = {c[2] for c in candidates if c[0] == 1 and c[2]}

    # Traverse dependency graph via existing BFS helper for each changed file
    for repo_file, _ in changed_file_objs:
        graph = bfs_related_files(index_version, repo_file.id, max_depth=depth_limit)
        direct_out_with_syms = set()

        for dep in graph["dependencies"]:
            tgt = files_by_id.get(dep["file_id"])
            if not tgt or not tgt.content or tgt.id in changed_ids:
                continue
            tgt_syms = {
                s.name: s
                for s in tgt.symbols.all()
                if s.symbol_type in (
                    CodeSymbol.TYPE_FUNCTION,
                    CodeSymbol.TYPE_ASYNC_FUNCTION,
                    CodeSymbol.TYPE_CLASS,
                )
            }
            refs = dep.get("symbol_references") or []
            emitted_ref = False
            for ref in refs:
                if matched_changed_symbols and ref.get("caller") not in matched_changed_symbols:
                    continue
                sym_obj = tgt_syms.get(ref.get("target_symbol"))
                if sym_obj:
                    candidates.append(
                        (
                            2,
                            tgt,
                            sym_obj.qualified_name,
                            sym_obj.start_line,
                            sym_obj.end_line,
                            f"Direct function reference from {ref.get('caller') or repo_file.path}",
                        )
                    )
                    direct_out_with_syms.add(tgt.id)
                    emitted_ref = True

            if not emitted_ref and tgt.id not in direct_out_with_syms:
                candidates.append(
                    (
                        3,
                        tgt,
                        "",
                        1,
                        min(tgt.line_count or BOUNDED_FILE_CONTEXT_LINES, BOUNDED_FILE_CONTEXT_LINES),
                        f"Direct dependency imported by {repo_file.path}",
                    )
                )

        for dep in graph["used_by"]:
            src = files_by_id.get(dep["file_id"])
            if not src or not src.content or src.id in changed_ids:
                continue
            refs = dep.get("symbol_references") or []
            emitted_caller = False
            if refs:
                src_syms = {s.qualified_name: s for s in src.symbols.all()}
                for ref in refs:
                    caller_sym = src_syms.get(ref.get("caller"))
                    if caller_sym:
                        candidates.append(
                            (
                                4,
                                src,
                                caller_sym.qualified_name,
                                caller_sym.start_line,
                                caller_sym.end_line,
                                f"Calls changed file {repo_file.path}",
                            )
                        )
                        emitted_caller = True
            if not emitted_caller:
                candidates.append(
                    (
                        4,
                        src,
                        "",
                        1,
                        min(src.line_count or BOUNDED_FILE_CONTEXT_LINES, BOUNDED_FILE_CONTEXT_LINES),
                        f"Imports changed file {repo_file.path}",
                    )
                )

        for rel in graph["related_files"]:
            if rel["depth"] < 2:
                continue
            rel_file = files_by_id.get(rel["file_id"])
            if not rel_file or not rel_file.content or rel_file.id in changed_ids:
                continue
            candidates.append(
                (
                    5,
                    rel_file,
                    "",
                    1,
                    min(rel_file.line_count or BOUNDED_FILE_CONTEXT_LINES, BOUNDED_FILE_CONTEXT_LINES),
                    f"Indirect dependency (BFS depth {rel['depth']})",
                )
            )

    # Deterministic priority sorting + deduplication + budget enforcement
    candidates.sort(key=lambda item: (item[0], item[1].path, item[3], item[4]))

    selected = []
    seen_ranges: dict[str, list[tuple[int, int]]] = {}
    total_chars = 0
    total_lines = 0
    truncated_count = 0
    omitted_count = 0

    for priority, repo_file, symbol_name, s_line, e_line, reason in candidates:
        existing_ranges = seen_ranges.get(repo_file.path, [])
        if any(es <= s_line and e_line <= ee for es, ee in existing_ranges):
            continue

        if len(selected) >= max_snippets:
            omitted_count += 1
            continue

        snippet, actual_start, actual_end, was_truncated = _extract_lines(
            repo_file.content, s_line, e_line, max_lines_per_snippet
        )
        if not snippet:
            continue

        if total_chars + len(snippet) > max_total_chars:
            remaining = max_total_chars - total_chars
            if priority <= 2 and remaining >= 200:
                snippet = snippet[:remaining]
                actual_end = actual_start + len(snippet.splitlines()) - 1
                was_truncated = True
            else:
                omitted_count += 1
                continue

        if was_truncated:
            truncated_count += 1

        seen_ranges.setdefault(repo_file.path, []).append((actual_start, actual_end))
        total_chars += len(snippet)
        total_lines += len(snippet.splitlines())
        selected.append(
            {
                "file": repo_file.path,
                "symbol": symbol_name,
                "start_line": actual_start,
                "end_line": actual_end,
                "priority": priority,
                "reason": reason,
                "commit_sha": index_version.commit_sha,
                "source": snippet,
                "truncated": was_truncated,
            }
        )

    status = "ready" if selected else "empty"
    if index_version.status == RepositoryIndexVersion.STATUS_PARTIAL and selected:
        status = "partial"

    return {
        "repository": repository.full_name,
        "commit_sha": index_version.commit_sha,
        "status": status,
        "changed_files": [c["path"] for c in normalized_changes],
        "context": selected,
        "statistics": {
            "selected_files": len({s["file"] for s in selected}),
            "selected_snippets": len(selected),
            "total_lines": total_lines,
            "total_chars": total_chars,
            "truncated_snippets": truncated_count,
            "omitted_snippets": omitted_count,
            "duration_ms": round((time.monotonic() - t0) * 1000, 2),
        },
    }
