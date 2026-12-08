"""Isolated Phase 5A evaluation and benchmark runner."""
import json
import os
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..models import (
    AIUsageLog,
    CodeDependency,
    IndexingJob,
    Organization,
    OrganizationMember,
    Repository,
    RepositoryFile,
    RepositoryIndexVersion,
)
from ..services.context_retrieval import retrieve_repository_context
from ..services.evidence_validation import validate_finding_evidence
from ..services.gemini import (
    MAX_COMBINED_PROMPT_CHARS,
    _build_context_block,
    added_lines,
    model_name,
    redact,
    review_code,
)
from ..services.indexing import execute_indexing_job
from ..services.review import clean_issue, findings_for
from .dataset import build_incremental_repo_fixture, load_test_cases
from .metrics import (
    compute_accuracy_metrics,
    evaluate_retrieval_quality,
    match_case_findings,
    summarize_timings,
)


def _create_isolated_workspace():
    suffix = uuid.uuid4().hex[:8]
    user = User.objects.create_user(username=f"eval-runner-{suffix}")
    org = Organization.objects.create(name=f"Eval Sandbox {suffix}", slug=f"eval-sandbox-{suffix}")
    OrganizationMember.objects.create(user=user, organization=org, role="owner")
    return user, org


def _cleanup_isolated_workspace(user, org):
    if org is not None:
        Organization.objects.filter(pk=org.pk).delete()
    if user is not None:
        User.objects.filter(pk=user.pk).delete()


def _build_diff_prompt(pr_diff: str, target_file: str) -> str:
    code = redact(pr_diff)
    language = redact(target_file)
    return (
        "You are a senior code reviewer. The input below is a unified diff "
        f"from a GitHub pull request (file: {language}).\n\n"
        "Rules:\n"
        "- Identify real bugs, security issues, logical errors, missing error handling, and relevant performance problems.\n"
        "- Only comment on added lines (starting with '+', not '+++').\n"
        "- Skip deleted lines (starting with '-') and unchanged context lines.\n"
        "- Skip style nitpicks.\n"
        "- Only include an issue when your confidence is 80 or higher.\n"
        "- The 'line' value must be the line number in the NEW file "
        "(restart at the +start value in each @@ header; count context and additions).\n"
        "- Explain what the problem is, where it exists, why it occurs, what supporting code contributes, potential impact, and how to fix it.\n"
        "- Include title, root_cause, potential_impact, problematic_source, proposed_replacement, fix_explanation, assumptions, and supporting_evidence (exact file/line quotes from supplied context) when available.\n"
        "- If the diff looks fine, return an empty issues list and say so in the summary.\n\n"
        "Diff:\n"
        f"{code}"
    )


def _index_case_snapshot(repo: Repository, user: User, files_map: dict[str, str], commit_sha: str) -> tuple[RepositoryIndexVersion, float]:
    """Index a test case's repository files using the real indexing service with mocked GitHub transport."""
    import hashlib

    blobs = {
        path: {"content": content, "sha": hashlib.sha1(content.encode("utf-8")).hexdigest()}
        for path, content in files_map.items()
    }
    sha_to_bytes = {v["sha"]: v["content"].encode("utf-8") for v in blobs.values()}
    tree = [
        {"path": path, "type": "blob", "sha": info["sha"], "size": len(info["content"].encode("utf-8"))}
        for path, info in sorted(blobs.items())
    ]

    job = IndexingJob.objects.create(
        repository=repo,
        organization=repo.organization,
        requested_by=user,
        target_commit=commit_sha,
        is_branch_head=True,
        status=IndexingJob.STATUS_RUNNING,
    )
    owned_qs = IndexingJob.objects.filter(pk=job.pk)
    t0 = time.perf_counter()
    with ExitStack() as stack:
        stack.enter_context(patch("reviews.services.indexing.resolve_branch_commit", return_value=commit_sha))
        stack.enter_context(
            patch("reviews.services.indexing.fetch_repo_tree", return_value=(tree, False))
        )
        stack.enter_context(
            patch(
                "reviews.services.indexing.fetch_blob_content",
                side_effect=lambda _o, _r, sha, _t, **_kw: sha_to_bytes[sha],
            )
        )
        execute_indexing_job(job, owned_qs, "eval-mock-token")
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    repo.refresh_from_db()
    return repo.active_index, duration_ms


def run_indexing_benchmark(runs: int = 3) -> dict:
    """Run Scenarios A, B, C, D on a controlled ~100-file Python repository fixture across multiple runs."""
    fixture = build_incremental_repo_fixture()
    user, org = _create_isolated_workspace()
    runs = max(1, int(runs))
    try:
        scenarios = [
            ("Scenario A: Initial full indexing", "sha_a", fixture["commit_a"]),
            ("Scenario B: Modify 5 files and re-index", "sha_b", fixture["commit_b"]),
            ("Scenario C: Re-index same commit (no changes)", "sha_b", fixture["commit_b"]),
            ("Scenario D: Add 3, delete 2, rename 2 files", "sha_d", fixture["commit_d"]),
        ]
        per_scenario_runs: list[list[dict]] = [[] for _ in scenarios]

        for run_idx in range(runs):
            repo = Repository.objects.create(
                organization=org,
                github_id=990001 + run_idx,
                owner="eval",
                name=f"bench-100-{run_idx}",
                full_name=f"eval/bench-100-{run_idx}",
                default_branch="main",
                is_private=False,
            )
            full_downloads = None
            for s_idx, (label, sha, snapshot) in enumerate(scenarios):
                sha_to_bytes = {info["sha"]: info["content"].encode("utf-8") for info in snapshot.values()}
                tree = [
                    {"path": path, "type": "blob", "sha": info["sha"], "size": len(info["content"].encode("utf-8"))}
                    for path, info in sorted(snapshot.items())
                ]

                def _mock_blob(_o, _r, blob_sha, _t, **_kw):
                    return sha_to_bytes[blob_sha]

                prev_active_id = repo.active_index_id
                job = IndexingJob.objects.create(
                    repository=repo,
                    organization=org,
                    requested_by=user,
                    target_commit=sha,
                    is_branch_head=True,
                    status=IndexingJob.STATUS_RUNNING,
                )
                owned_qs = IndexingJob.objects.filter(pk=job.pk)
                t0 = time.perf_counter()
                with CaptureQueriesContext(connection) as qctx:
                    with ExitStack() as stack:
                        stack.enter_context(patch("reviews.services.indexing.resolve_branch_commit", return_value=sha))
                        stack.enter_context(
                            patch("reviews.services.indexing.fetch_repo_tree", return_value=(tree, False))
                        )
                        stack.enter_context(patch("reviews.services.indexing.fetch_blob_content", side_effect=_mock_blob))
                        execute_indexing_job(job, owned_qs, "eval-mock-token")
                duration_ms = round((time.perf_counter() - t0) * 1000, 2)

                repo.refresh_from_db()
                job.refresh_from_db()
                idx = repo.active_index
                reused_existing_index = prev_active_id is not None and idx.id == prev_active_id
                if full_downloads is None:
                    full_downloads = job.files_downloaded
                reduction_pct = (
                    round(((full_downloads - job.files_downloaded) / full_downloads) * 100, 2)
                    if full_downloads
                    else 0.0
                )
                dep_count = CodeDependency.objects.filter(index_version=idx).count()
                stored_files = RepositoryFile.objects.filter(index_version=idx).count()
                per_scenario_runs[s_idx].append(
                    {
                        "duration_ms": duration_ms,
                        "db_queries": len(qctx),
                        "reused_existing_index": reused_existing_index,
                        "total_eligible_files": job.eligible_files,
                        "stored_files_verified": stored_files,
                        "new_files": job.new_files,
                        "modified_files": job.modified_files,
                        "deleted_files": job.deleted_files,
                        "unchanged_reused_files": job.unchanged_reused_files,
                        "files_downloaded": job.files_downloaded,
                        "ast_parsed_operations": job.new_files + job.modified_files,
                        "resolved_dependencies": dep_count,
                        "download_reduction_pct": reduction_pct,
                        "source_and_deps_verified": stored_files == idx.eligible_files and dep_count > 0,
                    }
                )

        results = []
        for (label, sha, _), samples in zip(scenarios, per_scenario_runs):
            last = samples[-1]
            timing = summarize_timings([s["duration_ms"] for s in samples])
            results.append(
                {
                    "scenario": label,
                    "commit_sha": sha,
                    "runs": runs,
                    "timing": timing,
                    "duration_ms": timing["avg_ms"],
                    "db_queries": last["db_queries"],
                    "reused_existing_index": last["reused_existing_index"],
                    "total_eligible_files": last["total_eligible_files"],
                    "stored_files_verified": last["stored_files_verified"],
                    "new_files": last["new_files"],
                    "modified_files": last["modified_files"],
                    "deleted_files": last["deleted_files"],
                    "unchanged_reused_files": last["unchanged_reused_files"],
                    "files_downloaded": last["files_downloaded"],
                    "ast_parsed_operations": last["ast_parsed_operations"],
                    "resolved_dependencies": last["resolved_dependencies"],
                    "download_reduction_pct": last["download_reduction_pct"],
                    "source_and_deps_verified": all(s["source_and_deps_verified"] for s in samples),
                }
            )

        return {
            "github_transport": "mocked_in_memory",
            "runs": runs,
            "note": "Measures real indexing, AST parsing, dependency resolution, and Django ORM persistence; GitHub HTTP latency is mocked in memory.",
            "scenarios": results,
        }
    finally:
        _cleanup_isolated_workspace(user, org)


def run_retrieval_and_prompt_benchmark(cases: list[dict], runs: int = 3) -> dict:
    """Measure retrieval quality, latency distribution, and prompt size comparisons."""
    user, org = _create_isolated_workspace()
    try:
        per_case = []
        retrieval_samples_ms = []
        for idx_num, case in enumerate(cases, start=1):
            repo = Repository.objects.create(
                organization=org,
                github_id=980000 + idx_num,
                owner="eval",
                name=f"case-{case['id'].lower()}",
                full_name=f"eval/case-{case['id'].lower()}",
                default_branch="main",
                is_private=False,
            )
            files_map = {case["target_file"]: case["original_source"]}
            files_map.update(case.get("related_files") or {})
            commit_sha = f"sha_{case['id'].lower()}"
            index_ver, index_ms = _index_case_snapshot(repo, user, files_map, commit_sha)

            changed_lines = sorted(added_lines(case["pr_diff"]).keys())
            changed_input = [{"path": case["target_file"], "change_type": "modified", "lines": changed_lines}]

            case_timings = []
            last_ctx = None
            for _ in range(max(1, runs)):
                t0 = time.perf_counter()
                last_ctx = retrieve_repository_context(
                    repository=repo,
                    changed_files=changed_input,
                    target_commit=commit_sha,
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                case_timings.append(elapsed_ms)
                retrieval_samples_ms.append(elapsed_ms)

            diff_prompt = _build_diff_prompt(case["pr_diff"], case["target_file"])
            remaining = max(0, MAX_COMBINED_PROMPT_CHARS - len(diff_prompt) - 100)
            ctx_block, ctx_used = _build_context_block(last_ctx, remaining)
            rag_prompt = f"{diff_prompt}\n\n{ctx_block}" if ctx_used else diff_prompt
            full_repo_chars = sum(len(v) for v in files_map.values())

            quality = evaluate_retrieval_quality(case, last_ctx)
            quality["indexing_ms"] = index_ms
            quality["retrieval_timing"] = summarize_timings(case_timings)
            quality["prompt_sizes"] = {
                "diff_only_source_chars": len(case["pr_diff"]),
                "diff_only_prompt_chars": len(diff_prompt),
                "rag_retrieved_context_chars": len(ctx_block),
                "rag_total_prompt_chars": len(rag_prompt),
                "hypothetical_full_repo_source_chars": full_repo_chars,
            }
            quality["cross_file_audit"] = (
                {
                    "changed_file": case["target_file"],
                    "expected_related_files": sorted((case.get("related_files") or {}).keys()),
                    "actually_retrieved_files": sorted({s["file"] for s in (last_ctx.get("context") or [])}),
                    "sufficient": quality["sufficient_for_cross_file"],
                }
                if case.get("requires_cross_file")
                else None
            )
            per_case.append(quality)

        return {
            "runs_per_case": max(1, runs),
            "overall_retrieval_timing": summarize_timings(retrieval_samples_ms),
            "cases": per_case,
        }
    finally:
        _cleanup_isolated_workspace(user, org)


def run_review_benchmark(cases: list[dict], *, live_gemini: bool = False, runs: int = 1) -> dict:
    """Compare Diff-only (Approach A) vs Structural RAG (Approach B) via existing review_code()."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    configured_model = model_name()
    if not live_gemini:
        return {
            "status": "skipped",
            "reason": "Live Gemini evaluation not enabled (default safe mode; pass --live-gemini to execute).",
            "configured_model": configured_model,
            "planned_requests": len(cases) * 2 * max(1, runs),
        }
    if not api_key:
        return {
            "status": "skipped",
            "reason": "GEMINI_API_KEY is not configured.",
            "configured_model": configured_model,
            "planned_requests": len(cases) * 2 * max(1, runs),
        }

    user, org = _create_isolated_workspace()
    try:
        diff_only_results = []
        rag_results = []
        diff_latencies = {"prompt_ms": [], "gemini_ms": [], "validation_ms": [], "total_ms": []}
        rag_latencies = {"retrieval_ms": [], "prompt_ms": [], "gemini_ms": [], "validation_ms": [], "total_ms": []}
        diff_tokens = {"prompt": 0, "candidates": 0, "total": 0, "samples": 0}
        rag_tokens = {"prompt": 0, "candidates": 0, "total": 0, "samples": 0}
        diff_prompts = []
        rag_prompts = []
        failures = []

        for idx_num, case in enumerate(cases, start=1):
            repo = Repository.objects.create(
                organization=org,
                github_id=970000 + idx_num,
                owner="eval",
                name=f"live-{case['id'].lower()}",
                full_name=f"eval/live-{case['id'].lower()}",
                default_branch="main",
                is_private=False,
            )
            files_map = {case["target_file"]: case["original_source"]}
            files_map.update(case.get("related_files") or {})
            commit_sha = f"live_{case['id'].lower()}"
            index_ver, _ = _index_case_snapshot(repo, user, files_map, commit_sha)

            changed_lines_map = added_lines(case["pr_diff"])
            changed_input = [{"path": case["target_file"], "change_type": "modified", "lines": sorted(changed_lines_map.keys())}]
            supplied_diff_lines = {case["target_file"]: changed_lines_map}
            max_line = max(changed_lines_map, default=0)

            # Approach A: Diff-only
            t_total_a = time.perf_counter()
            t_p0 = time.perf_counter()
            diff_prompt = _build_diff_prompt(case["pr_diff"], case["target_file"])
            diff_latencies["prompt_ms"].append(round((time.perf_counter() - t_p0) * 1000, 2))
            diff_prompts.append(len(diff_prompt))

            res_a = review_code(
                case["pr_diff"],
                case["target_file"],
                is_diff=True,
                repo_context=None,
                organization=org,
                user=user,
                request_type=AIUsageLog.TYPE_BENCHMARK,
            )
            if res_a.get("status") == "heuristic":
                failures.append({"case_id": case["id"], "approach": "diff_only", "reason": "Gemini fell back to heuristic"})
            if isinstance(res_a.get("gemini_ms"), (int, float)):
                diff_latencies["gemini_ms"].append(float(res_a["gemini_ms"]))
            if res_a.get("token_usage"):
                tu = res_a["token_usage"]
                diff_tokens["prompt"] += tu.get("prompt_token_count", 0)
                diff_tokens["candidates"] += tu.get("candidates_token_count", 0)
                diff_tokens["total"] += tu.get("total_token_count", 0)
                diff_tokens["samples"] += 1

            t_v0 = time.perf_counter()
            raw_a = findings_for(res_a, max_line, changed_lines_map)
            val_a = [
                dict(
                    item,
                    file=case["target_file"],
                    **validate_finding_evidence(
                        item,
                        is_heuristic=(res_a["status"] == "heuristic"),
                        target_file=case["target_file"],
                        supplied_diff_lines=supplied_diff_lines,
                    ),
                )
                for item in raw_a
            ]
            diff_latencies["validation_ms"].append(round((time.perf_counter() - t_v0) * 1000, 2))
            diff_latencies["total_ms"].append(round((time.perf_counter() - t_total_a) * 1000, 2))
            diff_only_results.append(match_case_findings(case, val_a))

            # Approach B: Structural RAG
            t_total_b = time.perf_counter()
            t_r0 = time.perf_counter()
            repo_ctx = retrieve_repository_context(
                repository=repo,
                changed_files=changed_input,
                target_commit=commit_sha,
            )
            rag_latencies["retrieval_ms"].append(round((time.perf_counter() - t_r0) * 1000, 2))

            t_p1 = time.perf_counter()
            rem = max(0, MAX_COMBINED_PROMPT_CHARS - len(diff_prompt) - 100)
            ctx_blk, used = _build_context_block(repo_ctx, rem)
            rag_prompts.append(len(diff_prompt) + (len(ctx_blk) + 2 if used else 0))
            rag_latencies["prompt_ms"].append(round((time.perf_counter() - t_p1) * 1000, 2))

            res_b = review_code(
                case["pr_diff"],
                case["target_file"],
                is_diff=True,
                repo_context=repo_ctx,
                organization=org,
                user=user,
                request_type=AIUsageLog.TYPE_BENCHMARK,
            )
            if res_b.get("status") == "heuristic":
                failures.append({"case_id": case["id"], "approach": "structural_rag", "reason": "Gemini fell back to heuristic"})
            if isinstance(res_b.get("gemini_ms"), (int, float)):
                rag_latencies["gemini_ms"].append(float(res_b["gemini_ms"]))
            if res_b.get("token_usage"):
                tu = res_b["token_usage"]
                rag_tokens["prompt"] += tu.get("prompt_token_count", 0)
                rag_tokens["candidates"] += tu.get("candidates_token_count", 0)
                rag_tokens["total"] += tu.get("total_token_count", 0)
                rag_tokens["samples"] += 1

            t_v1 = time.perf_counter()
            raw_b = findings_for(res_b, max_line, changed_lines_map)
            val_b = [
                dict(
                    item,
                    file=case["target_file"],
                    **validate_finding_evidence(
                        item,
                        is_heuristic=(res_b["status"] == "heuristic"),
                        target_file=case["target_file"],
                        supplied_diff_lines=supplied_diff_lines,
                        repo_context=repo_ctx if res_b.get("context_used") else None,
                        index_version=index_ver if res_b.get("context_used") else None,
                    ),
                )
                for item in raw_b
            ]
            rag_latencies["validation_ms"].append(round((time.perf_counter() - t_v1) * 1000, 2))
            rag_latencies["total_ms"].append(round((time.perf_counter() - t_total_b) * 1000, 2))
            rag_results.append(match_case_findings(case, val_b))

        return {
            "status": "completed",
            "configured_model": configured_model,
            "diff_only": {
                "metrics": compute_accuracy_metrics(diff_only_results),
                "per_case": diff_only_results,
                "latencies": {k: summarize_timings(v) for k, v in diff_latencies.items()},
                "token_usage": diff_tokens,
                "avg_prompt_chars": round(sum(diff_prompts) / len(diff_prompts), 1) if diff_prompts else 0,
            },
            "structural_rag": {
                "metrics": compute_accuracy_metrics(rag_results),
                "per_case": rag_results,
                "latencies": {k: summarize_timings(v) for k, v in rag_latencies.items()},
                "token_usage": rag_tokens,
                "avg_prompt_chars": round(sum(rag_prompts) / len(rag_prompts), 1) if rag_prompts else 0,
            },
            "failures": failures,
        }
    finally:
        _cleanup_isolated_workspace(user, org)


def _fmt(val, pct=False):
    if val is None:
        return "Pending / N/A"
    if pct:
        return f"{val * 100:.1f}%"
    return str(val)


def _diff_str(a, b, pct=False):
    if a is None or b is None:
        return "Pending / N/A"
    d = b - a
    sign = "+" if d > 0 else ""
    if pct:
        return f"{sign}{d * 100:.1f} pp"
    return f"{sign}{round(d, 4)}"


def render_markdown_report(report: dict) -> str:
    live = report.get("review_evaluation", {})
    live_ok = live.get("status") == "completed"
    d_m = live.get("diff_only", {}).get("metrics", {}) if live_ok else {}
    r_m = live.get("structural_rag", {}).get("metrics", {}) if live_ok else {}

    ret = report.get("retrieval_and_prompts", {})
    ret_cases = ret.get("cases", [])
    avg_diff_chars = (
        round(sum(c["prompt_sizes"]["diff_only_prompt_chars"] for c in ret_cases) / len(ret_cases), 1)
        if ret_cases
        else "Not measured"
    )
    avg_rag_chars = (
        round(sum(c["prompt_sizes"]["rag_total_prompt_chars"] for c in ret_cases) / len(ret_cases), 1)
        if ret_cases
        else "Not measured"
    )
    avg_full_chars = (
        round(sum(c["prompt_sizes"]["hypothetical_full_repo_source_chars"] for c in ret_cases) / len(ret_cases), 1)
        if ret_cases
        else "Not measured"
    )

    lines = [
        "# GitBuddy AI — Phase 5A Benchmark Report",
        "",
        f"- **Execution Date**: {report['executed_at']}",
        f"- **Environment**: {report['environment']}",
        f"- **Configured Gemini Model**: `{report['configured_model']}`",
        f"- **Test Cases**: {', '.join(report['test_case_ids'])} ({len(report['test_case_ids'])} cases)",
        f"- **Retrieval Runs per Case**: {ret.get('runs_per_case', 'Not measured')}",
        f"- **Live Gemini Evaluation Status**: `{live.get('status', 'skipped')}`"
        + (f" — {live.get('reason')}" if live.get("reason") else ""),
        "",
        "## Diff-only vs Structural RAG Comparison",
        "",
        "| Metric | Diff-only | Structural RAG | Difference |",
        "|---|---|---|---|",
        f"| Precision | {_fmt(d_m.get('precision'), True)} | {_fmt(r_m.get('precision'), True)} | {_diff_str(d_m.get('precision'), r_m.get('precision'), True)} |",
        f"| Recall | {_fmt(d_m.get('recall'), True)} | {_fmt(r_m.get('recall'), True)} | {_diff_str(d_m.get('recall'), r_m.get('recall'), True)} |",
        f"| F1 Score | {_fmt(d_m.get('f1_score'), True)} | {_fmt(r_m.get('f1_score'), True)} | {_diff_str(d_m.get('f1_score'), r_m.get('f1_score'), True)} |",
        f"| Cross-file Detection Rate | {_fmt(d_m.get('cross_file_detection_rate'), True)} | {_fmt(r_m.get('cross_file_detection_rate'), True)} | {_diff_str(d_m.get('cross_file_detection_rate'), r_m.get('cross_file_detection_rate'), True)} |",
        f"| Source Reference Accuracy | {_fmt(d_m.get('source_reference_accuracy'), True)} | {_fmt(r_m.get('source_reference_accuracy'), True)} | {_diff_str(d_m.get('source_reference_accuracy'), r_m.get('source_reference_accuracy'), True)} |",
        f"| Unsupported Finding Rate | {_fmt(d_m.get('unsupported_finding_rate'), True)} | {_fmt(r_m.get('unsupported_finding_rate'), True)} | {_diff_str(d_m.get('unsupported_finding_rate'), r_m.get('unsupported_finding_rate'), True)} |",
        f"| Avg Prompt Characters | {avg_diff_chars} | {avg_rag_chars} | {round(avg_rag_chars - avg_diff_chars, 1) if isinstance(avg_diff_chars, (int, float)) and isinstance(avg_rag_chars, (int, float)) else 'Not measured'} |",
        f"| Hypothetical Full Repo Source Chars | N/A | {avg_full_chars} | Local baseline |",
        "",
        "## Incremental Indexing Benchmark (~100 Eligible Python Files)",
        "",
        "| Scenario | Eligible | New | Modified | Deleted | Reused | Downloads | AST Parsed | Deps | DB Queries | Index Reused | Avg Duration (ms) | Download Reduction |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for sc in (report.get("indexing_benchmark") or {}).get("scenarios", []):
        lines.append(
            f"| {sc['scenario']} | {sc['total_eligible_files']} | {sc['new_files']} | {sc['modified_files']} | "
            f"{sc['deleted_files']} | {sc['unchanged_reused_files']} | {sc['files_downloaded']} | "
            f"{sc['ast_parsed_operations']} | {sc['resolved_dependencies']} | {sc.get('db_queries', 'N/A')} | "
            f"{sc.get('reused_existing_index', False)} | {sc['duration_ms']} | {sc['download_reduction_pct']}% |"
        )

    lines.extend(
        [
            "",
            "## Known Limitations",
            "- Synthetic 10-case dataset does not represent production accuracy across arbitrary repositories.",
            "- Incremental indexing benchmark mocks GitHub HTTP blob/tree transport in memory; live GitHub API latency depends on network and rate limits.",
            "- Zero-denominator accuracy convention: `None` in JSON, `Pending / N/A` in Markdown.",
            "",
        ]
    )
    return "\n".join(lines)


def execute_benchmarks(
    *,
    case_ids: list[str] | None = None,
    runs: int = 3,
    live_gemini: bool = False,
    skip_indexing: bool = False,
    skip_retrieval: bool = False,
) -> dict:
    cases = load_test_cases(case_ids)
    report = {
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "environment": f"Django ({os.getenv('DB_ENGINE', 'sqlite3')})",
        "configured_model": model_name(),
        "test_case_ids": [c["id"] for c in cases],
        "indexing_benchmark": None if skip_indexing else run_indexing_benchmark(runs=runs),
        "retrieval_and_prompts": None if skip_retrieval else run_retrieval_and_prompt_benchmark(cases, runs=runs),
        "review_evaluation": run_review_benchmark(cases, live_gemini=live_gemini, runs=1),
    }
    return report


def write_benchmark_reports(report: dict, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "benchmark_report.json"
    md_path = output_dir / "benchmark_report.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return md_path, json_path
