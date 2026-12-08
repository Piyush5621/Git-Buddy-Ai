"""Deterministic validation of AI findings against exact evidence supplied to Gemini."""
from ..models import CodeDependency, CodeSymbol

STATUS_SOURCE_VERIFIED = "source_verified"
STATUS_PARTIALLY_SUPPORTED = "partially_supported"
STATUS_UNSUPPORTED = "unsupported"
STATUS_NOT_APPLICABLE = "not_applicable"


def _normalize_ws(text: str) -> str:
    return " ".join((text or "").split())


def _build_context_line_map(repo_context: dict | None) -> dict[str, dict[int, str]]:
    """Map file path -> {line_num: line_text} ONLY for snippets actually supplied to Gemini."""
    line_map: dict[str, dict[int, str]] = {}
    for snip in (repo_context or {}).get("context") or []:
        path = snip.get("file") or ""
        start = snip.get("start_line")
        source = snip.get("source") or ""
        if not path or not isinstance(start, int) or start < 1:
            continue
        file_lines = line_map.setdefault(path, {})
        for offset, text in enumerate(source.splitlines()):
            file_lines[start + offset] = text
    return line_map


def _extract_range(file_lines: dict[int, str], start_line: int, end_line: int) -> str | None:
    if not file_lines or start_line < 1 or end_line < start_line:
        return None
    collected = []
    for ln in range(start_line, end_line + 1):
        if ln not in file_lines:
            return None
        collected.append(file_lines[ln])
    return "\n".join(collected)


def validate_finding_evidence(
    finding: dict,
    *,
    is_heuristic: bool = False,
    target_file: str = "",
    supplied_source_lines: dict[int, str] | None = None,
    supplied_diff_lines: dict[str, dict[int, str]] | None = None,
    repo_context: dict | None = None,
    index_version=None,
) -> dict:
    """Validate primary and supporting references against exact supplied evidence."""
    if is_heuristic:
        return {
            "validation_status": STATUS_NOT_APPLICABLE,
            "validation_details": {
                "reason": "Heuristic fallback finding; source verification not applicable.",
                "runtime_verified": False,
                "checks": {},
            },
            "original_source": "",
            "supporting_evidence": [],
        }

    ctx_lines_by_file = _build_context_line_map(repo_context)
    primary_file = (finding.get("file") or target_file or "").strip()
    start_line = finding.get("line")
    end_line = finding.get("end_line") or start_line

    checks = {
        "file_found": False,
        "lines_valid": False,
        "quote_matched": True,
        "symbol_matched": True,
        "commit_matched": True,
    }

    if repo_context and index_version is not None:
        if repo_context.get("commit_sha") != index_version.commit_sha:
            checks["commit_matched"] = False
            return {
                "validation_status": STATUS_UNSUPPORTED,
                "validation_details": {
                    "reason": "Context commit SHA does not match reviewed index version.",
                    "runtime_verified": False,
                    "checks": checks,
                },
                "original_source": "",
                "supporting_evidence": [],
            }

    # Resolve primary file lines strictly from supplied evidence
    primary_lines = None
    if supplied_source_lines is not None:
        primary_lines = supplied_source_lines
        checks["file_found"] = True
    elif supplied_diff_lines is not None and primary_file in supplied_diff_lines:
        primary_lines = supplied_diff_lines[primary_file]
        checks["file_found"] = True
    elif primary_file in ctx_lines_by_file:
        primary_lines = ctx_lines_by_file[primary_file]
        checks["file_found"] = True

    if not checks["file_found"]:
        return {
            "validation_status": STATUS_UNSUPPORTED,
            "validation_details": {
                "reason": f"Referenced file '{primary_file}' was not in supplied evidence.",
                "runtime_verified": False,
                "checks": checks,
            },
            "original_source": "",
            "supporting_evidence": [],
        }

    if not isinstance(start_line, int) or isinstance(start_line, bool) or not isinstance(end_line, int) or isinstance(end_line, bool):
        return {
            "validation_status": STATUS_UNSUPPORTED,
            "validation_details": {
                "reason": "Missing or non-integer line reference.",
                "runtime_verified": False,
                "checks": checks,
            },
            "original_source": "",
            "supporting_evidence": [],
        }

    actual_source = _extract_range(primary_lines, start_line, end_line)
    if actual_source is None:
        return {
            "validation_status": STATUS_UNSUPPORTED,
            "validation_details": {
                "reason": f"Line range {start_line}-{end_line} is not present in supplied evidence.",
                "runtime_verified": False,
                "checks": checks,
            },
            "original_source": "",
            "supporting_evidence": [],
        }
    checks["lines_valid"] = True

    quoted = (finding.get("problematic_source") or "").strip()
    if quoted:
        norm_q = _normalize_ws(quoted)
        norm_a = _normalize_ws(actual_source)
        if norm_q and norm_q not in norm_a and norm_a not in norm_q:
            checks["quote_matched"] = False
            return {
                "validation_status": STATUS_UNSUPPORTED,
                "validation_details": {
                    "reason": "Quoted source does not match actual code at referenced lines.",
                    "runtime_verified": False,
                    "checks": checks,
                },
                "original_source": actual_source,
                "supporting_evidence": [],
            }

    symbol_name = (finding.get("symbol_name") or "").strip()
    if symbol_name and index_version is not None:
        sym_exists = CodeSymbol.objects.filter(
            file__index_version=index_version,
            file__path=primary_file,
            start_line__lte=end_line,
            end_line__gte=start_line,
        ).filter(name=symbol_name).exists() or CodeSymbol.objects.filter(
            file__index_version=index_version,
            file__path=primary_file,
            start_line__lte=end_line,
            end_line__gte=start_line,
            qualified_name=symbol_name,
        ).exists()
        if not sym_exists:
            checks["symbol_matched"] = False
            return {
                "validation_status": STATUS_UNSUPPORTED,
                "validation_details": {
                    "reason": f"Symbol '{symbol_name}' was not found at lines {start_line}-{end_line} in '{primary_file}'.",
                    "runtime_verified": False,
                    "checks": checks,
                },
                "original_source": actual_source,
                "supporting_evidence": [],
            }

    # Validate each supporting evidence item independently against supplied evidence
    validated_support = []
    any_support_failed = False
    for raw_ev in finding.get("supporting_evidence") or []:
        if not isinstance(raw_ev, dict):
            any_support_failed = True
            continue
        ev_file = (raw_ev.get("file") or "").strip()
        ev_start = raw_ev.get("start_line")
        ev_end = raw_ev.get("end_line") or ev_start
        ev_quote = (raw_ev.get("quoted_source") or "").strip()
        ev_expl = (raw_ev.get("explanation") or "").strip()

        ev_lines = ctx_lines_by_file.get(ev_file) or (supplied_diff_lines or {}).get(ev_file)
        if not ev_lines and supplied_source_lines is not None and ev_file == primary_file:
            ev_lines = supplied_source_lines

        ev_status = "verified"
        ev_reason = "Matched supplied evidence."
        actual_ev_source = ""

        if not ev_lines:
            ev_status = "unsupported"
            ev_reason = f"Supporting file '{ev_file}' was not in supplied evidence."
            any_support_failed = True
        elif not isinstance(ev_start, int) or not isinstance(ev_end, int):
            ev_status = "unsupported"
            ev_reason = "Invalid supporting line numbers."
            any_support_failed = True
        else:
            actual_ev_source = _extract_range(ev_lines, ev_start, ev_end) or ""
            if not actual_ev_source:
                ev_status = "unsupported"
                ev_reason = f"Supporting lines {ev_start}-{ev_end} not found in supplied evidence."
                any_support_failed = True
            elif ev_quote:
                nq, na = _normalize_ws(ev_quote), _normalize_ws(actual_ev_source)
                if nq and nq not in na and na not in nq:
                    ev_status = "unsupported"
                    ev_reason = "Supporting quoted source does not match supplied lines."
                    any_support_failed = True

        dep_supported = None
        if index_version is not None and ev_file and ev_file != primary_file:
            dep_supported = (
                CodeDependency.objects.filter(
                    index_version=index_version,
                    source_file__path=primary_file,
                    target_file__path=ev_file,
                ).exists()
                or CodeDependency.objects.filter(
                    index_version=index_version,
                    source_file__path=ev_file,
                    target_file__path=primary_file,
                ).exists()
            )

        validated_support.append(
            {
                "file": ev_file,
                "start_line": ev_start,
                "end_line": ev_end,
                "quoted_source": actual_ev_source or ev_quote,
                "explanation": ev_expl,
                "validation_status": ev_status,
                "reason": ev_reason,
                "dependency_supported": dep_supported,
            }
        )

    final_status = STATUS_PARTIALLY_SUPPORTED if any_support_failed else STATUS_SOURCE_VERIFIED
    final_reason = (
        "Primary reference validated, but one or more supporting references could not be verified."
        if any_support_failed
        else "Primary reference and supporting evidence match supplied source."
    )
    return {
        "validation_status": final_status,
        "validation_details": {
            "reason": final_reason,
            "runtime_verified": False,
            "checks": checks,
        },
        "original_source": actual_source,
        "supporting_evidence": validated_support,
    }
