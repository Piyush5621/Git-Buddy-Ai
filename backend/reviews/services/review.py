import hashlib
import json
import time
import uuid

from django.core.cache import cache
from django.db import transaction

from ..models import AIUsageLog, Issue, Repository, RepositoryIndexVersion, Review
from .context_retrieval import retrieve_repository_context
from .evidence_validation import validate_finding_evidence
from .gemini import added_lines, model_name, review_code
from .github import extract_changed_files_from_patches, fetch_pr_metadata

VALID_SEVERITIES = {"high", "medium", "low"}


def validate_source(code, language):
    if not isinstance(code, str) or not code.strip():
        raise ValueError("Source code is required.")
    if len(code) > 15_000 or not isinstance(language, str) or not language.strip() or len(language.strip()) > 30:
        raise ValueError("Invalid code or language.")


def clean_issue(raw, total_lines):
    if not isinstance(raw, dict):
        return None
    severity = str(raw.get("severity", "")).lower()
    if severity not in VALID_SEVERITIES:
        return None
    try:
        confidence = int(raw.get("confidence", 0))
    except (TypeError, ValueError):
        return None
    if not 80 <= confidence <= 100:
        return None

    category = raw.get("category")
    problem = raw.get("problem")
    why_it_matters = raw.get("why_it_matters")
    suggested_fix = raw.get("suggested_fix")
    if not all(isinstance(v, str) and v.strip() for v in (category, problem, why_it_matters, suggested_fix)):
        return None

    line = raw.get("line")
    if isinstance(line, bool) or not isinstance(line, int) or line < 1 or line > total_lines:
        line = None

    end_line = raw.get("end_line")
    if isinstance(end_line, bool) or not isinstance(end_line, int) or end_line < 1 or end_line > total_lines:
        end_line = line
    if line is not None and end_line is not None and end_line < line:
        end_line = line

    return {
        "title": str(raw.get("title") or "").strip()[:255],
        "line": line,
        "end_line": end_line,
        "symbol_name": str(raw.get("symbol_name") or "").strip()[:255],
        "severity": severity,
        "category": category.strip()[:50],
        "problem": problem.strip(),
        "why_it_matters": why_it_matters.strip(),
        "root_cause": str(raw.get("root_cause") or "").strip(),
        "potential_impact": str(raw.get("potential_impact") or "").strip(),
        "problematic_source": str(raw.get("problematic_source") or "").strip(),
        "suggested_fix": suggested_fix.strip(),
        "proposed_replacement": str(raw.get("proposed_replacement") or "").strip(),
        "fix_explanation": str(raw.get("fix_explanation") or "").strip(),
        "assumptions": str(raw.get("assumptions") or "").strip(),
        "supporting_evidence": raw.get("supporting_evidence") if isinstance(raw.get("supporting_evidence"), list) else [],
        "confidence": confidence,
    }


def _apply_validation(findings: list[dict], **val_kwargs) -> list[dict]:
    enriched = []
    for item in findings:
        val = validate_finding_evidence(item, **val_kwargs)
        cleaned = dict(item)
        cleaned.pop("problematic_source", None)
        cleaned["validation_status"] = val["validation_status"]
        cleaned["validation_details"] = val["validation_details"]
        cleaned["original_source"] = val["original_source"]
        cleaned["supporting_evidence"] = val["supporting_evidence"]
        enriched.append(cleaned)
    return enriched


@transaction.atomic
def persist(tenant, user, findings, *, operation_id=None, **fields):
    op_id = operation_id or fields.pop("_operation_id", None)
    fields.pop("_operation_id", None)
    review = Review.objects.create(organization=tenant, created_by=user, **fields)
    Issue.objects.bulk_create([Issue(review=review, **item) for item in findings])
    if op_id is not None:
        AIUsageLog.objects.filter(operation_id=op_id, review__isnull=True).update(review=review)
    return review


def findings_for(result, total_lines, additions=None):
    findings = []
    for raw in result["issues"]:
        item = clean_issue(raw, total_lines)
        if item and (additions is None or item["line"] in additions):
            findings.append(item)
    return findings


def analyze(tenant, code, language, is_diff=False, repo_context=None, *, pr_metadata=None, user=None, operation_id=None):
    has_ctx = bool(repo_context and repo_context.get("context"))
    commit_sha = repo_context.get("commit_sha", "") if has_ctx else ""
    identity = [tenant.pk, model_name(), code, language, is_diff, has_ctx, commit_sha, pr_metadata, (repo_context or {}).get("context", [])]
    key = "review-v2-" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    result = cache.get(key)
    if result is None:
        result = review_code(
            code,
            language,
            is_diff=is_diff,
            **({"pr_metadata": pr_metadata} if pr_metadata else {}),
            repo_context=repo_context if has_ctx else None,
            organization=tenant,
            user=user,
            operation_id=operation_id,
        )
        if result["status"] == "ai":
            cache.set(key, result, timeout=300)
    return result


def review_source(tenant, user, code, language):
    validate_source(code, language)
    op_id = uuid.uuid4()
    result = analyze(tenant, code, language.strip(), user=user, operation_id=op_id)
    raw_issues = findings_for(result, len(code.split("\n")))
    supplied_lines = {idx: line for idx, line in enumerate(code.split("\n"), start=1)}
    issues = _apply_validation(
        raw_issues,
        is_heuristic=(result["status"] == "heuristic"),
        supplied_source_lines=supplied_lines,
    )
    status = result["status"]
    summary = result["summary"]
    if len(raw_issues) < len(result["issues"]):
        status, summary = "partial", summary + "\nSome findings failed validation."
    return persist(
        tenant,
        user,
        issues,
        operation_id=op_id,
        code=code,
        language=language.strip(),
        summary=summary,
        status=status,
        context_mode="standalone",
    )


def resolve_pr_context(tenant, repo_full_name: str, head_sha: str, files: list[dict], is_fork: bool = False):
    """Look up a matching commit-pinned RepositoryIndexVersion and retrieve Structural RAG context."""
    if is_fork:
        return None, None, "fork_pr"
    if not head_sha or not repo_full_name:
        return None, None, "missing_head_commit"
    repo = Repository.objects.filter(organization=tenant, full_name=repo_full_name.lower()).first()
    if not repo:
        return None, None, "repository_not_indexed"
    idx = (
        RepositoryIndexVersion.objects.filter(
            repository=repo,
            commit_sha=head_sha,
            status__in=(RepositoryIndexVersion.STATUS_COMPLETE, RepositoryIndexVersion.STATUS_PARTIAL),
        )
        .order_by("-created_at")
        .first()
    )
    if not idx:
        return None, None, "index_unavailable"
    changed_files = extract_changed_files_from_patches(files)
    pkg = retrieve_repository_context(repository=repo, changed_files=changed_files, target_commit=head_sha)
    return pkg, idx, ""


def review_patches(tenant, user, url, files, limited=False, token=None):
    meta = fetch_pr_metadata(url, token=token)
    head_sha = meta.get("head_sha", "")
    base_repo = meta.get("base_repo", "")
    is_fork = bool(meta.get("is_fork", False))
    repo_context, idx, fallback_reason = resolve_pr_context(tenant, base_repo, head_sha, files, is_fork=is_fork)
    issues, fields = analyze_patches(
        tenant,
        url,
        files,
        limited=limited,
        repo_context=repo_context,
        commit_sha=head_sha,
        index_version_id=idx.id if idx else None,
        fallback_reason=fallback_reason,
        user=user,
        pr_metadata={**meta, "url": url, "trigger": "manual"},
    )
    op_id = fields.pop("_operation_id", None)
    return persist(tenant, user, issues, operation_id=op_id, **fields)


class TemporaryReviewFailure(RuntimeError):
    pass


def analyze_patches(
    tenant,
    url,
    files,
    limited=False,
    defer_transient=False,
    repo_context=None,
    commit_sha: str = "",
    index_version_id: int | None = None,
    fallback_reason: str = "",
    user=None,
    operation_id=None,
    pr_metadata=None,
    set_stage=None,
):
    t0 = time.monotonic()
    pr_operation_id = operation_id or uuid.uuid4()
    patches = {f["filename"]: f["patch"] for f in files}
    supplied_diff_lines = {fn: added_lines(p) for fn, p in patches.items()}
    index_obj = (
        RepositoryIndexVersion.objects.filter(pk=index_version_id).first()
        if index_version_id
        else None
    )
    issues, summaries, statuses = [], [], []
    used_rag = False
    total_gemini_ms = 0.0
    token_usage = None

    for filename, patch in patches.items():
        if set_stage:
            set_stage("analyzing")
        try:
            result = analyze(
                tenant,
                patch,
                filename,
                is_diff=True,
                pr_metadata=pr_metadata,
                repo_context=repo_context,
                user=user,
                operation_id=pr_operation_id,
            )
        except Exception:
            summaries.append(f"{filename}: review unavailable.")
            statuses.append("failed")
            continue
        if defer_transient and result.get("temporary_failure"):
            raise TemporaryReviewFailure("Gemini temporarily unavailable")
        if result.get("context_used"):
            used_rag = True
        if isinstance(result.get("gemini_ms"), (int, float)):
            total_gemini_ms += float(result["gemini_ms"])
        if result.get("token_usage") and token_usage is None:
            token_usage = result["token_usage"]

        if set_stage:
            set_stage("validating_findings")
        additions = supplied_diff_lines[filename]
        raw_findings = findings_for(result, max(additions, default=0), additions)
        validated_findings = _apply_validation(
            raw_findings,
            is_heuristic=(result["status"] == "heuristic"),
            target_file=filename,
            supplied_diff_lines={filename: additions},
            repo_context=repo_context if result.get("context_used") else None,
            index_version=index_obj if result.get("context_used") else None,
        )
        issues.extend(dict(item, file=filename) for item in validated_findings)
        statuses.append(result["status"] if len(raw_findings) == len(result["issues"]) else "partial")
        summaries.append(f"{filename}: {result['summary']}")

    if all(status == "failed" for status in statuses):
        raise RuntimeError("All file reviews failed.")
    status = statuses[0] if len(set(statuses)) == 1 else "partial"
    if limited:
        status = "partial"
        summaries.insert(0, "File selection or patch limits restricted review coverage.")
    if status == "partial":
        summaries.insert(0, "Partial review. Some files or findings could not be fully analyzed.")

    if status == "heuristic":
        context_mode = "diff_only"
        effective_fallback = fallback_reason or "gemini_unavailable"
    elif used_rag:
        context_mode = "repository_aware"
        effective_fallback = ""
    else:
        context_mode = "diff_only"
        effective_fallback = fallback_reason or ("empty_context" if repo_context else "")

    warnings = []
    if limited:
        warnings.append("PR diff selection or patch size limits restricted coverage.")
    if repo_context and repo_context.get("status") == "partial":
        warnings.append("Repository index coverage is partial.")

    ctx_stats = dict((repo_context or {}).get("statistics") or {})
    ctx_stats["total_ms"] = round((time.monotonic() - t0) * 1000, 2)
    if total_gemini_ms > 0:
        ctx_stats["gemini_ms"] = round(total_gemini_ms, 2)
    if token_usage:
        ctx_stats["token_usage"] = token_usage

    ctx_refs = [
        {
            "file": c["file"],
            "symbol": c["symbol"],
            "start_line": c["start_line"],
            "end_line": c["end_line"],
            "priority": c["priority"],
            "reason": c["reason"],
        }
        for c in ((repo_context or {}).get("context") or [])
    ]

    context_metadata = {
        "pr": pr_metadata or {},
        "files": getattr(files, "manifest", None) or {f["filename"]: {k: v for k, v in f.items() if k not in ("filename", "patch")} for f in files},
        "context_included": used_rag,
        "statistics": ctx_stats,
        "context_references": ctx_refs,
        "warnings": warnings,
        "fallback_reason": effective_fallback,
    }

    return issues, dict(
        _operation_id=pr_operation_id,
        pr_url=url,
        source=Review.SOURCE_PR,
        patches=patches,
        summary="\n".join(summaries),
        status=status,
        context_mode=context_mode,
        commit_sha=commit_sha or (repo_context or {}).get("commit_sha", ""),
        index_version_id=index_version_id if used_rag else None,
        context_metadata=context_metadata,
    )
