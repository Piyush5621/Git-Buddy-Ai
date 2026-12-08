"""Repository indexing orchestration: incremental reuse, tree retrieval, filtering, Python AST, and dependencies."""
import hashlib

from django.db import transaction
from django.utils import timezone

from ..models import CodeSymbol, IndexingJob, Repository, RepositoryFile, RepositoryIndexVersion
from .dependencies import resolve_index_dependencies
from .file_filter import (
    MAX_ELIGIBLE_FILES,
    MAX_FILE_BYTES,
    MAX_TOTAL_SOURCE_BYTES,
    decode_text_content,
    evaluate_file_path,
)
from .github import (
    GitHubAccessError,
    GitHubTransientError,
    fetch_blob_content,
    fetch_repo_tree,
    resolve_branch_commit,
)
from .python_ast import parse_python_source

PARSER_VERSION = "2b"


def _bulk_persist_files_and_symbols(pending_entries: list[tuple[RepositoryFile, list, bool]]) -> None:
    """Persist RepositoryFile and CodeSymbol records in bounded ORM bulk batches."""
    if not pending_entries:
        return
    repo_files = [entry[0] for entry in pending_entries]
    with transaction.atomic():
        RepositoryFile.objects.bulk_create(repo_files, batch_size=500)

        # Level-by-level symbol persistence preserves self-referential parent FKs across bulk_create.
        # Each item in active_nodes tracks: (is_cloned, raw_item, created_map, target_file, old_key, parent_key)
        pending_nodes = []
        for repo_file, symbols_data, is_cloned in pending_entries:
            if not symbols_data:
                continue
            created_map = {}
            if is_cloned:
                for sym in symbols_data:
                    new_sym = CodeSymbol(
                        file=repo_file,
                        name=sym.name,
                        qualified_name=sym.qualified_name,
                        symbol_type=sym.symbol_type,
                        start_line=sym.start_line,
                        end_line=sym.end_line,
                        signature=sym.signature,
                        metadata=sym.metadata,
                    )
                    pending_nodes.append((new_sym, created_map, sym.id, sym.parent_id))
            else:
                for idx, item in enumerate(symbols_data):
                    new_sym = CodeSymbol(
                        file=repo_file,
                        name=item["name"][:255],
                        qualified_name=item["qualified_name"][:512],
                        symbol_type=item["symbol_type"],
                        start_line=item["start_line"],
                        end_line=item["end_line"],
                        signature=item["signature"],
                        metadata=item["metadata"],
                    )
                    pending_nodes.append((new_sym, created_map, idx, item["parent_idx"]))

        while pending_nodes:
            ready_batch = []
            next_pending = []
            for new_sym, created_map, own_key, parent_key in pending_nodes:
                if parent_key is None:
                    new_sym.parent = None
                    ready_batch.append((new_sym, created_map, own_key))
                elif parent_key in created_map:
                    new_sym.parent = created_map[parent_key]
                    ready_batch.append((new_sym, created_map, own_key))
                else:
                    next_pending.append((new_sym, created_map, own_key, parent_key))

            if not ready_batch:
                # Defensive guard for orphan parent references
                for new_sym, created_map, own_key, _ in next_pending:
                    new_sym.parent = None
                    ready_batch.append((new_sym, created_map, own_key))
                next_pending = []

            CodeSymbol.objects.bulk_create([item[0] for item in ready_batch], batch_size=500)
            for new_sym, created_map, own_key in ready_batch:
                created_map[own_key] = new_sym
            pending_nodes = next_pending


def _count_cloned_symbols(symbols_list: list[CodeSymbol]) -> tuple[int, int]:
    class_count = sum(1 for s in symbols_list if s.symbol_type == CodeSymbol.TYPE_CLASS)
    func_count = len(symbols_list) - class_count
    return func_count, class_count


def _count_parsed_symbols(symbols_data: list[dict]) -> tuple[int, int]:
    class_count = sum(1 for s in symbols_data if s["symbol_type"] == CodeSymbol.TYPE_CLASS)
    func_count = len(symbols_data) - class_count
    return func_count, class_count


def execute_indexing_job(job, owned_qs, token: str, *, force_rebuild: bool = False):
    """Fetch repository tree at a single commit SHA, reuse compatible/unchanged files, parse changes, and resolve dependencies."""
    repo = job.repository
    branch = repo.default_branch or "main"
    commit_sha = job.target_commit or resolve_branch_commit(repo.owner, repo.name, branch, token)
    owned_qs.update(target_commit=commit_sha, started_at=job.started_at or timezone.now())

    if not force_rebuild:
        existing_complete = (
            RepositoryIndexVersion.objects.filter(
                repository=repo,
                repository__organization=repo.organization,
                commit_sha=commit_sha,
                status=RepositoryIndexVersion.STATUS_COMPLETE,
                parser_version=PARSER_VERSION,
            )
            .order_by("-created_at")
            .first()
        )
        if existing_complete is not None:
            now = timezone.now()
            with transaction.atomic():
                if not owned_qs.select_for_update().exists():
                    raise RuntimeError("Indexing lease lost before reuse.")
                repo_updates = {"updated_at": now}
                if job.is_branch_head or not repo.active_index_id:
                    repo_updates.update(
                        {
                            "active_index": existing_complete,
                            "last_indexed_commit": commit_sha,
                            "indexing_status": existing_complete.status,
                        }
                    )
                Repository.objects.filter(pk=repo.pk).update(**repo_updates)
                owned_qs.update(
                    status=IndexingJob.STATUS_COMPLETED,
                    total_discovered_files=existing_complete.total_discovered_files,
                    eligible_files=existing_complete.eligible_files,
                    processed_files=existing_complete.eligible_files,
                    parsed_files=existing_complete.parsed_python_files + existing_complete.text_indexed_files,
                    skipped_files=existing_complete.skipped_files,
                    failed_files=0,
                    new_files=0,
                    modified_files=0,
                    unchanged_reused_files=existing_complete.eligible_files,
                    deleted_files=0,
                    files_downloaded=0,
                    progress_percent=100,
                    completed_at=now,
                    available_at=None,
                    lease=None,
                    error_message="",
                )
            return

    tree_entries, tree_truncated = fetch_repo_tree(repo.owner, repo.name, commit_sha, token)
    blobs = [e for e in tree_entries if e.get("type") == "blob" and e.get("path") and e.get("sha")]

    prev_index = (
        repo.active_index
        if repo.active_index_id
        and repo.active_index.status in (RepositoryIndexVersion.STATUS_COMPLETE, RepositoryIndexVersion.STATUS_PARTIAL)
        and repo.active_index.parser_version == PARSER_VERSION
        else None
    )
    prev_by_path = {}
    prev_by_blob = {}
    if prev_index:
        for pf in prev_index.files.prefetch_related("symbols").all():
            prev_by_path[pf.path] = pf
            if pf.blob_sha and pf.parse_status in (RepositoryFile.PARSE_PARSED, RepositoryFile.PARSE_TEXT_ONLY):
                prev_by_blob.setdefault(pf.blob_sha, pf)

    index_version = RepositoryIndexVersion.objects.create(
        repository=repo,
        commit_sha=commit_sha,
        branch=branch,
        status=RepositoryIndexVersion.STATUS_BUILDING,
        tree_truncated=tree_truncated,
        total_discovered_files=len(blobs),
        parser_version=PARSER_VERSION,
    )
    owned_qs.update(index_version=index_version, total_discovered_files=len(blobs))
    Repository.objects.filter(pk=repo.pk).update(indexing_status=Repository.STATUS_BUILDING)

    eligible_entries = []
    skipped_count = 0
    limit_reached = False

    for entry in blobs:
        decision = evaluate_file_path(entry["path"], entry.get("size"))
        if not decision["eligible"]:
            skipped_count += 1
            continue
        if len(eligible_entries) >= MAX_ELIGIBLE_FILES:
            limit_reached = True
            skipped_count += 1
            continue
        eligible_entries.append((entry, decision))

    eligible_paths = {e["path"] for e, _ in eligible_entries}
    deleted_count = len(set(prev_by_path.keys()) - eligible_paths) if prev_by_path else 0

    total_eligible = len(eligible_entries)
    index_version.eligible_files = total_eligible
    index_version.skipped_files = skipped_count
    index_version.deleted_files = deleted_count
    index_version.save(update_fields=["eligible_files", "skipped_files", "deleted_files"])
    owned_qs.update(eligible_files=total_eligible, skipped_files=skipped_count, deleted_files=deleted_count)

    processed = 0
    parsed_python = 0
    text_indexed = 0
    failed = 0
    total_bytes = 0
    total_functions = 0
    total_classes = 0
    new_files = 0
    modified_files = 0
    unchanged_reused = 0
    files_downloaded = 0

    try:
        pending_entries = []
        for entry, decision in eligible_entries:
            if not owned_qs.exists():
                raise RuntimeError("Indexing lease lost.")

            path = entry["path"]
            blob_sha = entry["sha"]
            ext = decision["extension"]
            lang = decision["language"]

            # Incremental reuse check: exact path+blob match, or renamed file with identical valid blob_sha.
            prev_exact = prev_by_path.get(path)
            reusable = None
            is_rename = False
            if (
                prev_exact
                and prev_exact.blob_sha == blob_sha
                and prev_exact.parse_status in (RepositoryFile.PARSE_PARSED, RepositoryFile.PARSE_TEXT_ONLY)
                and prev_exact.language == lang
            ):
                reusable = prev_exact
            elif path not in prev_by_path and blob_sha in prev_by_blob and prev_by_blob[blob_sha].language == lang:
                reusable = prev_by_blob[blob_sha]
                is_rename = True

            if reusable is not None:
                if total_bytes + reusable.size_bytes > MAX_TOTAL_SOURCE_BYTES:
                    limit_reached = True
                    skipped_count += 1
                    processed += 1
                    continue
                reused_syms = list(reusable.symbols.all())
                fns, clss = _count_cloned_symbols(reused_syms)
                pending_entries.append(
                    (
                        RepositoryFile(
                            index_version=index_version,
                            path=path[:500],
                            extension=reusable.extension,
                            language=reusable.language,
                            blob_sha=reusable.blob_sha,
                            content_hash=reusable.content_hash,
                            size_bytes=reusable.size_bytes,
                            line_count=reusable.line_count,
                            content=reusable.content,
                            parse_status=reusable.parse_status,
                            parse_error="",
                            ast_metadata=reusable.ast_metadata,
                        ),
                        reused_syms,
                        True,
                    )
                )
                total_bytes += reusable.size_bytes
                total_functions += fns
                total_classes += clss
                if reusable.parse_status == RepositoryFile.PARSE_PARSED:
                    parsed_python += 1
                else:
                    text_indexed += 1
                unchanged_reused += 1
                if is_rename:
                    new_files += 1
                processed += 1
                if processed % 25 == 0 or processed == total_eligible:
                    pct = int((processed / total_eligible) * 100) if total_eligible else 100
                    owned_qs.update(
                        processed_files=processed,
                        parsed_files=parsed_python + text_indexed,
                        skipped_files=skipped_count,
                        failed_files=failed,
                        new_files=new_files,
                        modified_files=modified_files,
                        unchanged_reused_files=unchanged_reused,
                        files_downloaded=files_downloaded,
                        progress_percent=min(pct, 99),
                    )
                continue

            is_modified = path in prev_by_path
            try:
                files_downloaded += 1
                raw_bytes = fetch_blob_content(repo.owner, repo.name, blob_sha, token, max_bytes=MAX_FILE_BYTES)
            except (GitHubTransientError, GitHubAccessError):
                raise
            except ValueError as exc:
                pending_entries.append(
                    (
                        RepositoryFile(
                            index_version=index_version,
                            path=path[:500],
                            extension=ext[:32],
                            language=lang[:40],
                            blob_sha=blob_sha[:64],
                            size_bytes=entry.get("size") or 0,
                            parse_status=RepositoryFile.PARSE_SKIPPED,
                            parse_error=str(exc)[:255],
                        ),
                        [],
                        False,
                    )
                )
                skipped_count += 1
                processed += 1
                continue
            except Exception as exc:
                pending_entries.append(
                    (
                        RepositoryFile(
                            index_version=index_version,
                            path=path[:500],
                            extension=ext[:32],
                            language=lang[:40],
                            blob_sha=blob_sha[:64],
                            size_bytes=entry.get("size") or 0,
                            parse_status=RepositoryFile.PARSE_ERROR,
                            parse_error=type(exc).__name__[:255],
                        ),
                        [],
                        False,
                    )
                )
                failed += 1
                processed += 1
                continue

            if total_bytes + len(raw_bytes) > MAX_TOTAL_SOURCE_BYTES:
                limit_reached = True
                skipped_count += 1
                processed += 1
                continue

            text = decode_text_content(raw_bytes)
            if text is None:
                pending_entries.append(
                    (
                        RepositoryFile(
                            index_version=index_version,
                            path=path[:500],
                            extension=ext[:32],
                            language=lang[:40],
                            blob_sha=blob_sha[:64],
                            size_bytes=len(raw_bytes),
                            parse_status=RepositoryFile.PARSE_SKIPPED,
                            parse_error="binary_or_non_utf8",
                        ),
                        [],
                        False,
                    )
                )
                skipped_count += 1
                processed += 1
                continue

            if is_modified:
                modified_files += 1
            else:
                new_files += 1

            total_bytes += len(raw_bytes)
            content_hash = hashlib.sha256(raw_bytes).hexdigest()
            line_count = len(text.splitlines())

            if lang == "python":
                parsed = parse_python_source(text)
                if parsed["status"] == "parsed":
                    fns, clss = _count_parsed_symbols(parsed["symbols"])
                    pending_entries.append(
                        (
                            RepositoryFile(
                                index_version=index_version,
                                path=path[:500],
                                extension=ext[:32],
                                language=lang[:40],
                                blob_sha=blob_sha[:64],
                                content_hash=content_hash,
                                size_bytes=len(raw_bytes),
                                line_count=line_count,
                                content=text,
                                parse_status=RepositoryFile.PARSE_PARSED,
                                ast_metadata={"imports": parsed["imports"], "calls": parsed["calls"]},
                            ),
                            parsed["symbols"],
                            False,
                        )
                    )
                    total_functions += fns
                    total_classes += clss
                    parsed_python += 1
                else:
                    pending_entries.append(
                        (
                            RepositoryFile(
                                index_version=index_version,
                                path=path[:500],
                                extension=ext[:32],
                                language=lang[:40],
                                blob_sha=blob_sha[:64],
                                content_hash=content_hash,
                                size_bytes=len(raw_bytes),
                                line_count=line_count,
                                content=text,
                                parse_status=RepositoryFile.PARSE_ERROR,
                                parse_error=parsed["error"][:255],
                            ),
                            [],
                            False,
                        )
                    )
                    failed += 1
            else:
                pending_entries.append(
                    (
                        RepositoryFile(
                            index_version=index_version,
                            path=path[:500],
                            extension=ext[:32],
                            language=lang[:40],
                            blob_sha=blob_sha[:64],
                            content_hash=content_hash,
                            size_bytes=len(raw_bytes),
                            line_count=line_count,
                            content=text,
                            parse_status=RepositoryFile.PARSE_TEXT_ONLY,
                        ),
                        [],
                        False,
                    )
                )
                text_indexed += 1

            processed += 1
            if processed % 25 == 0 or processed == total_eligible:
                pct = int((processed / total_eligible) * 100) if total_eligible else 100
                owned_qs.update(
                    processed_files=processed,
                    parsed_files=parsed_python + text_indexed,
                    skipped_files=skipped_count,
                    failed_files=failed,
                    new_files=new_files,
                    modified_files=modified_files,
                    unchanged_reused_files=unchanged_reused,
                    files_downloaded=files_downloaded,
                    progress_percent=min(pct, 99),
                )

        _bulk_persist_files_and_symbols(pending_entries)
        resolved_deps, unresolved_imps = resolve_index_dependencies(index_version)

        is_partial = tree_truncated or limit_reached or failed > 0
        final_index_status = (
            RepositoryIndexVersion.STATUS_PARTIAL if is_partial else RepositoryIndexVersion.STATUS_COMPLETE
        )
        final_job_status = "partial" if is_partial else "completed"
        now = timezone.now()

        with transaction.atomic():
            if not owned_qs.select_for_update().exists():
                raise RuntimeError("Indexing lease lost before publish.")
            index_version.status = final_index_status
            index_version.parsed_python_files = parsed_python
            index_version.text_indexed_files = text_indexed
            index_version.skipped_files = skipped_count
            index_version.failed_files = failed
            index_version.total_source_bytes = total_bytes
            index_version.function_count = total_functions
            index_version.class_count = total_classes
            index_version.new_files = new_files
            index_version.modified_files = modified_files
            index_version.unchanged_reused_files = unchanged_reused
            index_version.deleted_files = deleted_count
            index_version.files_downloaded = files_downloaded
            index_version.resolved_dependencies = resolved_deps
            index_version.unresolved_imports = unresolved_imps
            index_version.completed_at = now
            index_version.save()

            repo_updates = {"updated_at": now}
            if job.is_branch_head or not repo.active_index_id:
                repo_updates.update(
                    {
                        "active_index": index_version,
                        "last_indexed_commit": commit_sha,
                        "indexing_status": final_index_status,
                    }
                )
            Repository.objects.filter(pk=repo.pk).update(**repo_updates)
            owned_qs.update(
                status=final_job_status,
                processed_files=processed,
                parsed_files=parsed_python + text_indexed,
                skipped_files=skipped_count,
                failed_files=failed,
                new_files=new_files,
                modified_files=modified_files,
                unchanged_reused_files=unchanged_reused,
                deleted_files=deleted_count,
                files_downloaded=files_downloaded,
                progress_percent=100,
                completed_at=now,
                available_at=None,
                lease=None,
                error_message="",
            )
    except Exception:
        RepositoryIndexVersion.objects.filter(pk=index_version.pk).update(
            status=RepositoryIndexVersion.STATUS_FAILED,
            completed_at=timezone.now(),
        )
        raise
