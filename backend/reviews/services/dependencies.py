"""Python import resolution, basic imported function matching, and BFS graph traversal."""
from collections import deque
from pathlib import PurePosixPath

from ..models import CodeDependency, CodeSymbol, RepositoryFile


def build_module_map(python_files: list[RepositoryFile]) -> dict[str, RepositoryFile]:
    """Map Python module dotted paths to indexed RepositoryFile records."""
    module_map = {}
    secondary = {}

    for repo_file in python_files:
        parts = PurePosixPath(repo_file.path).parts
        if not parts:
            continue
        if parts[-1] == "__init__.py":
            mod_parts = parts[:-1]
        elif parts[-1].endswith(".py"):
            mod_parts = (*parts[:-1], parts[-1][:-3])
        else:
            continue

        if not mod_parts:
            continue

        dotted = ".".join(mod_parts)
        module_map.setdefault(dotted, repo_file)

        # Support common src/ or backend/ layout as secondary fallback if unambiguous.
        if mod_parts[0] in ("src", "backend", "app") and len(mod_parts) > 1:
            short_dotted = ".".join(mod_parts[1:])
            secondary.setdefault(short_dotted, repo_file)

    for key, val in secondary.items():
        module_map.setdefault(key, val)

    return module_map


def _relative_base(source_path: str, level: int, module: str) -> str | None:
    pkg_parts = PurePosixPath(source_path).parts[:-1]
    if level - 1 > len(pkg_parts):
        return None
    prefix = pkg_parts[: len(pkg_parts) - (level - 1)]
    if module:
        return ".".join((*prefix, module))
    return ".".join(prefix)


def resolve_import_targets(
    source_file: RepositoryFile, imp: dict, module_map: dict[str, RepositoryFile]
) -> list[tuple[RepositoryFile, str]]:
    """Resolve one AST import entry to [(target_file, import_name), ...]."""
    results = []
    if imp.get("kind") == "import":
        mod = imp.get("module", "")
        target = module_map.get(mod)
        if not target and "." in mod:
            # e.g. import pkg.sub.attr -> check longest matching module prefix
            parts = mod.split(".")
            for end in range(len(parts) - 1, 0, -1):
                candidate = ".".join(parts[:end])
                if candidate in module_map:
                    target = module_map[candidate]
                    break
        if target and target.id != source_file.id:
            results.append((target, mod))
        return results

    if imp.get("kind") == "from":
        level = imp.get("level", 0)
        mod = imp.get("module", "")
        base = mod if level == 0 else _relative_base(source_file.path, level, mod)
        if base is None:
            return results

        seen_targets = set()
        for entry in imp.get("names", []):
            name = entry.get("name", "")
            sub_mod = f"{base}.{name}" if base and name else (base or name)
            target = module_map.get(sub_mod) or (module_map.get(base) if base else None)
            if target and target.id != source_file.id and target.id not in seen_targets:
                seen_targets.add(target.id)
                import_label = f"{'.' * level}{mod}.{name}" if mod else f"{'.' * level}{name}"
                results.append((target, import_label[:255]))
        return results

    return results


def _enclosing_symbol(line: int, symbols: list[CodeSymbol]) -> CodeSymbol | None:
    best = None
    for sym in symbols:
        if sym.start_line <= line <= sym.end_line:
            if best is None or (sym.end_line - sym.start_line) < (best.end_line - best.start_line):
                best = sym
    return best


def match_imported_references(
    source_file: RepositoryFile,
    target_file: RepositoryFile,
    imp: dict,
    source_symbols: list[CodeSymbol],
    target_symbols: list[CodeSymbol],
    target_names: set[str] | None = None,
) -> list[dict]:
    """Match unambiguous direct calls to imported functions/classes."""
    if imp.get("kind") != "from":
        return []

    if target_names is None:
        target_names = {
            s.name
            for s in target_symbols
            if s.symbol_type in (
                CodeSymbol.TYPE_FUNCTION,
                CodeSymbol.TYPE_ASYNC_FUNCTION,
                CodeSymbol.TYPE_CLASS,
            )
        }
    if not target_names:
        return []

    alias_to_target = {}
    for entry in imp.get("names", []):
        orig = entry.get("name", "")
        local = entry.get("alias") or orig
        if orig in target_names:
            alias_to_target[local] = orig

    if not alias_to_target:
        return []

    refs = []
    for call in (source_file.ast_metadata or {}).get("calls", []):
        callee = call.get("callee", "")
        if callee in alias_to_target:
            line = call.get("line", 1)
            enclosing = _enclosing_symbol(line, source_symbols)
            refs.append(
                {
                    "caller": enclosing.qualified_name if enclosing else "<module>",
                    "target_symbol": alias_to_target[callee],
                    "line": line,
                }
            )
    return refs[:50]


def resolve_index_dependencies(index_version) -> tuple[int, int]:
    """Build CodeDependency edges for all parsed Python files in index_version."""
    py_files = list(
        RepositoryFile.objects.filter(
            index_version=index_version,
            language="python",
            parse_status=RepositoryFile.PARSE_PARSED,
        ).prefetch_related("symbols")
    )
    if not py_files:
        return 0, 0

    module_map = build_module_map(py_files)
    symbols_by_file = {f.id: list(f.symbols.all()) for f in py_files}
    target_names_by_file = {
        fid: {
            s.name
            for s in syms
            if s.symbol_type in (
                CodeSymbol.TYPE_FUNCTION,
                CodeSymbol.TYPE_ASYNC_FUNCTION,
                CodeSymbol.TYPE_CLASS,
            )
        }
        for fid, syms in symbols_by_file.items()
    }

    resolved_count = 0
    unresolved_count = 0
    created_keys = set()
    to_create = []

    for src_file in py_files:
        imports = (src_file.ast_metadata or {}).get("imports", [])
        src_syms = symbols_by_file.get(src_file.id, [])
        for imp in imports:
            targets = resolve_import_targets(src_file, imp, module_map)
            if not targets:
                unresolved_count += 1
                continue
            for tgt_file, import_label in targets:
                edge_key = (src_file.id, tgt_file.id, import_label)
                if edge_key in created_keys:
                    continue
                created_keys.add(edge_key)
                tgt_syms = symbols_by_file.get(tgt_file.id, [])
                refs = match_imported_references(
                    src_file,
                    tgt_file,
                    imp,
                    src_syms,
                    tgt_syms,
                    target_names=target_names_by_file.get(tgt_file.id, set()),
                )
                to_create.append(
                    CodeDependency(
                        index_version=index_version,
                        source_file=src_file,
                        target_file=tgt_file,
                        import_name=import_label,
                        source_line=imp.get("line", 1),
                        symbol_references=refs,
                    )
                )
                resolved_count += 1

    if to_create:
        CodeDependency.objects.bulk_create(to_create, batch_size=500, ignore_conflicts=True)

    return resolved_count, unresolved_count


def bfs_related_files(index_version, start_file_id: int, max_depth: int = 1) -> dict:
    """Traverse the file dependency graph using BFS up to max_depth (1..2)."""
    depth_limit = min(max(int(max_depth), 1), 2)
    edges = list(
        CodeDependency.objects.filter(index_version=index_version).select_related(
            "source_file", "target_file"
        )
    )

    outgoing_adj: dict[int, list[int]] = {}
    incoming_adj: dict[int, list[int]] = {}
    files_by_id: dict[int, RepositoryFile] = {}
    direct_out = []
    direct_in = []

    for dep in edges:
        files_by_id[dep.source_file_id] = dep.source_file
        files_by_id[dep.target_file_id] = dep.target_file
        outgoing_adj.setdefault(dep.source_file_id, []).append(dep.target_file_id)
        incoming_adj.setdefault(dep.target_file_id, []).append(dep.source_file_id)

        if dep.source_file_id == start_file_id:
            direct_out.append(
                {
                    "file_id": dep.target_file.id,
                    "path": dep.target_file.path,
                    "import_name": dep.import_name,
                    "source_line": dep.source_line,
                    "symbol_references": dep.symbol_references,
                }
            )
        if dep.target_file_id == start_file_id:
            direct_in.append(
                {
                    "file_id": dep.source_file.id,
                    "path": dep.source_file.path,
                    "import_name": dep.import_name,
                    "source_line": dep.source_line,
                    "symbol_references": dep.symbol_references,
                }
            )

    visited = {start_file_id}
    queue = deque([(start_file_id, 0)])
    related = []

    while queue:
        current_id, depth = queue.popleft()
        if depth >= depth_limit:
            continue
        neighbors = set(outgoing_adj.get(current_id, [])) | set(incoming_adj.get(current_id, []))
        for neighbor_id in sorted(neighbors):
            if neighbor_id in visited:
                continue
            visited.add(neighbor_id)
            next_depth = depth + 1
            neighbor_file = files_by_id.get(neighbor_id)
            if neighbor_file:
                related.append(
                    {
                        "file_id": neighbor_file.id,
                        "path": neighbor_file.path,
                        "language": neighbor_file.language,
                        "parse_status": neighbor_file.parse_status,
                        "depth": next_depth,
                    }
                )
            queue.append((neighbor_id, next_depth))

    return {
        "dependencies": direct_out,
        "used_by": direct_in,
        "related_files": related,
        "depth": depth_limit,
    }
