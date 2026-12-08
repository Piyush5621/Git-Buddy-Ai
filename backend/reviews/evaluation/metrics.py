"""Accuracy, retrieval quality, and latency metric calculations for Phase 5A."""
import statistics

LINE_TOLERANCE = 5
ZERO_DIV_NOTE = "0 denominator -> None (reported as N/A in summary tables)"


def _finding_text(finding: dict) -> str:
    parts = [
        finding.get("title", ""),
        finding.get("category", ""),
        finding.get("problem", ""),
        finding.get("why_it_matters", ""),
        finding.get("root_cause", ""),
        finding.get("potential_impact", ""),
        finding.get("suggested_fix", ""),
        finding.get("fix_explanation", ""),
    ]
    return " ".join(str(p) for p in parts if p).lower()


def _location_matches(predicted: dict, expected: dict, default_file: str) -> bool:
    pred_file = (predicted.get("file") or default_file or "").strip()
    exp_file = (expected.get("file") or default_file or "").strip()
    if pred_file != exp_file:
        return False
    pred_line = predicted.get("line")
    if not isinstance(pred_line, int):
        return False
    start = max(1, int(expected.get("start_line", 1)) - LINE_TOLERANCE)
    end = int(expected.get("end_line") or expected.get("start_line") or 1) + LINE_TOLERANCE
    return start <= pred_line <= end


def _semantic_matches(predicted: dict, expected: dict) -> tuple[bool, int]:
    text = _finding_text(predicted)
    keywords = [str(k).lower() for k in (expected.get("keywords") or []) if k]
    hits = sum(1 for kw in keywords if kw in text)
    if hits >= 1:
        return True, hits
    exp_cat = str(expected.get("category") or "").strip().lower()
    pred_cat = str(predicted.get("category") or "").strip().lower()
    return bool(exp_cat and pred_cat and exp_cat == pred_cat), 0


def _suggested_fix_useful(finding: dict) -> bool:
    fix = str(finding.get("suggested_fix") or "").strip()
    replacement = str(finding.get("proposed_replacement") or "").strip()
    return len(fix) >= 12 or len(replacement) >= 8


def match_case_findings(case: dict, predicted_findings: list[dict]) -> dict:
    """
    Match predicted findings against expected findings using location + semantic meaning.
    Deduplicates multiple predictions hitting the same expected bug (counts at most 1 TP per expected bug)
    and separates ambiguous findings requiring manual review.
    """
    expected_list = case.get("expected_findings") or []
    default_file = case.get("target_file", "")
    matched_expected_ids: set[str] = set()
    duplicate_matches = 0
    tp = 0
    fp = 0
    ambiguous = []
    source_verified_count = 0
    unsupported_count = 0
    useful_fix_count = 0
    supporting_ref_hits = 0
    supporting_ref_total = 0

    expected_evidence_files = {
        ev
        for exp in expected_list
        for ev in (exp.get("expected_supporting_evidence") or [])
    }

    for pred in predicted_findings or []:
        if pred.get("validation_status") == "source_verified":
            source_verified_count += 1
        elif pred.get("validation_status") == "unsupported":
            unsupported_count += 1

        if _suggested_fix_useful(pred):
            useful_fix_count += 1

        for ev in pred.get("supporting_evidence") or []:
            if isinstance(ev, dict) and ev.get("file"):
                supporting_ref_total += 1
                if ev["file"] in expected_evidence_files or ev["file"] == default_file:
                    supporting_ref_hits += 1

        matched_exp = None
        location_only_exp = None
        for exp in expected_list:
            loc_ok = _location_matches(pred, exp, default_file)
            sem_ok, kw_hits = _semantic_matches(pred, exp)
            if loc_ok and sem_ok and (kw_hits >= 1 or not exp.get("keywords")):
                matched_exp = exp
                break
            if loc_ok and location_only_exp is None:
                location_only_exp = exp

        if matched_exp is not None:
            exp_id = matched_exp["id"]
            if exp_id in matched_expected_ids:
                duplicate_matches += 1
            else:
                matched_expected_ids.add(exp_id)
                tp += 1
        elif location_only_exp is not None:
            ambiguous.append(
                {
                    "title": pred.get("title") or pred.get("problem", "")[:80],
                    "file": pred.get("file") or default_file,
                    "line": pred.get("line"),
                    "reason": "Location matched expected range, but semantic keywords did not match; marked for manual review.",
                }
            )
        else:
            fp += 1

    fn = len(expected_list) - len(matched_expected_ids)
    return {
        "case_id": case["id"],
        "requires_cross_file": bool(case.get("requires_cross_file")),
        "expected_count": len(expected_list),
        "predicted_count": len(predicted_findings or []),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "duplicate_matches": duplicate_matches,
        "ambiguous": ambiguous,
        "source_verified_count": source_verified_count,
        "unsupported_count": unsupported_count,
        "useful_fix_count": useful_fix_count,
        "supporting_ref_hits": supporting_ref_hits,
        "supporting_ref_total": supporting_ref_total,
    }


def safe_div(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


def compute_accuracy_metrics(case_results: list[dict]) -> dict:
    """Aggregate TP, FP, FN, Precision, Recall, F1, cross-file rate, and reference rates."""
    tp = sum(r["tp"] for r in case_results)
    fp = sum(r["fp"] for r in case_results)
    fn = sum(r["fn"] for r in case_results)
    total_predicted = sum(r["predicted_count"] for r in case_results)
    ambiguous_count = sum(len(r["ambiguous"]) for r in case_results)
    duplicate_matches = sum(r["duplicate_matches"] for r in case_results)

    precision = safe_div(tp, tp + fp)
    recall = safe_div(tp, tp + fn)
    f1 = (
        round((2 * precision * recall) / (precision + recall), 4)
        if precision is not None and recall is not None and (precision + recall) > 0
        else None
    )

    cross_cases = [r for r in case_results if r["requires_cross_file"]]
    cross_expected = sum(r["expected_count"] for r in cross_cases)
    cross_tp = sum(r["tp"] for r in cross_cases)

    source_verified = sum(r["source_verified_count"] for r in case_results)
    unsupported = sum(r["unsupported_count"] for r in case_results)
    useful_fixes = sum(r["useful_fix_count"] for r in case_results)

    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1_score": f1,
        "zero_denominator_convention": ZERO_DIV_NOTE,
        "duplicate_matches_deduped": duplicate_matches,
        "ambiguous_manual_review_count": ambiguous_count,
        "cross_file_bugs_detected": cross_tp,
        "cross_file_bugs_total": cross_expected,
        "cross_file_detection_rate": safe_div(cross_tp, cross_expected),
        "source_verified_findings": source_verified,
        "total_predicted_findings": total_predicted,
        "source_reference_accuracy": safe_div(source_verified, total_predicted),
        "unsupported_findings": unsupported,
        "unsupported_finding_rate": safe_div(unsupported, total_predicted),
        "suggested_fix_useful_count": useful_fixes,
        "suggested_fix_usefulness_rate": safe_div(useful_fixes, total_predicted),
    }


def evaluate_retrieval_quality(case: dict, repo_context: dict) -> dict:
    """Evaluate whether Structural RAG retrieved the expected supporting files and symbols."""
    snippets = repo_context.get("context") or []
    stats = repo_context.get("statistics") or {}
    retrieved_files = {s.get("file") for s in snippets if s.get("file")}
    expected_files = {
        ev
        for exp in (case.get("expected_findings") or [])
        for ev in (exp.get("expected_supporting_evidence") or [])
    }
    target_file = case.get("target_file", "")
    relevant_files = expected_files | ({target_file} if target_file else set())

    relevant_snippets = sum(1 for s in snippets if s.get("file") in relevant_files)
    irrelevant_snippets = len(snippets) - relevant_snippets
    missing_files = sorted(expected_files - retrieved_files)
    expected_found = sorted(expected_files & retrieved_files)

    retrieved_symbols = [
        f"{s.get('file')}:{s.get('symbol') or 'module'}"
        for s in snippets
    ]
    truncated = int(stats.get("truncated_snippets") or 0) > 0 or int(stats.get("omitted_snippets") or 0) > 0

    return {
        "case_id": case["id"],
        "requires_cross_file": bool(case.get("requires_cross_file")),
        "expected_supporting_files": sorted(expected_files),
        "expected_supporting_files_retrieved": expected_found,
        "missing_required_evidence": missing_files,
        "retrieved_symbols": retrieved_symbols,
        "relevant_snippets_selected": relevant_snippets,
        "irrelevant_snippets_selected": irrelevant_snippets,
        "context_truncated": truncated,
        "retrieval_duration_ms": float(stats.get("duration_ms") or 0.0),
        "retrieved_source_chars": int(stats.get("total_chars") or 0),
        "sufficient_for_cross_file": (len(missing_files) == 0) if case.get("requires_cross_file") else True,
    }


def summarize_timings(samples_ms: list[float]) -> dict:
    """Compute min, max, average, median, and run count for timing samples."""
    if not samples_ms:
        return {"runs": 0, "min_ms": None, "max_ms": None, "avg_ms": None, "median_ms": None}
    return {
        "runs": len(samples_ms),
        "min_ms": round(min(samples_ms), 2),
        "max_ms": round(max(samples_ms), 2),
        "avg_ms": round(statistics.mean(samples_ms), 2),
        "median_ms": round(statistics.median(samples_ms), 2),
    }
