"""Reusable Django ORM aggregation helpers for Phase 6B AI Usage monitoring."""
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate

from ..models import AIUsageLog
from .api_key_manager import get_sanitized_credentials_status

REVIEW_REQUEST_TYPES = (
    AIUsageLog.TYPE_STANDALONE_REVIEW,
    AIUsageLog.TYPE_DIFF_ONLY_REVIEW,
    AIUsageLog.TYPE_REPOSITORY_AWARE_REVIEW,
)


def _filtered_usage_queryset(
    *,
    organization=None,
    start_date=None,
    end_date=None,
    include_benchmarks: bool = False,
    is_platform_admin: bool = False,
):
    """Build a workspace-isolated AIUsageLog queryset."""
    if organization is None and not is_platform_admin:
        return AIUsageLog.objects.none()

    qs = AIUsageLog.objects.all()
    if organization is not None:
        qs = qs.filter(organization=organization)
    if not include_benchmarks:
        qs = qs.exclude(request_type__in=(AIUsageLog.TYPE_BENCHMARK, AIUsageLog.TYPE_DIAGNOSTIC))
    if start_date is not None:
        qs = qs.filter(created_at__gte=start_date)
    if end_date is not None:
        qs = qs.filter(created_at__lte=end_date)
    return qs


def get_ai_usage_summary(
    *,
    organization=None,
    start_date=None,
    end_date=None,
    include_benchmarks: bool = False,
    is_platform_admin: bool = False,
    recent_limit: int = 25,
) -> dict:
    """Compute workspace-scoped (or admin-global) AI usage aggregates and sanitized activity."""
    qs = _filtered_usage_queryset(
        organization=organization,
        start_date=start_date,
        end_date=end_date,
        include_benchmarks=include_benchmarks,
        is_platform_admin=is_platform_admin,
    )

    agg = qs.aggregate(
        total_logical_operations=Count("operation_id", distinct=True),
        total_api_attempts=Count("id"),
        successful_attempts=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
        failed_attempts=Count(
            "id",
            filter=~Q(status__in=(AIUsageLog.STATUS_SUCCESS, AIUsageLog.STATUS_INTERRUPTED)),
        ),
        interrupted_attempts=Count("id", filter=Q(status=AIUsageLog.STATUS_INTERRUPTED)),
        retry_attempts=Count("id", filter=Q(attempt_number__gt=1)),
        attempts_with_token_metadata=Count("id", filter=Q(total_tokens__isnull=False)),
        attempts_missing_token_metadata=Count("id", filter=Q(total_tokens__isnull=True)),
        input_tokens=Sum("input_tokens"),
        output_tokens=Sum("output_tokens"),
        thinking_tokens=Sum("thinking_tokens"),
        cached_tokens=Sum("cached_tokens"),
        total_tokens=Sum("total_tokens"),
        avg_latency_ms=Avg("latency_ms"),
    )

    total_attempts = agg["total_api_attempts"] or 0
    successful = agg["successful_attempts"] or 0
    success_rate = round(successful / total_attempts, 4) if total_attempts else None

    by_date = [
        {
            "date": row["day"].isoformat() if row["day"] else None,
            "attempts": row["attempts"],
            "successful": row["successful"],
            "reviews": row["reviews"],
            "ai_chat": row["ai_chat"],
            "benchmarks": row["benchmarks"],
            "diagnostics": row["diagnostics"],
            "total_tokens": row["total_tokens"],
        }
        for row in (
            qs.annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(
                attempts=Count("id"),
                successful=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
                reviews=Count("id", filter=Q(request_type__in=REVIEW_REQUEST_TYPES)),
                ai_chat=Count("id", filter=Q(request_type=AIUsageLog.TYPE_AI_CHAT)),
                benchmarks=Count("id", filter=Q(request_type=AIUsageLog.TYPE_BENCHMARK)),
                diagnostics=Count("id", filter=Q(request_type=AIUsageLog.TYPE_DIAGNOSTIC)),
                total_tokens=Sum("total_tokens"),
            )
            .order_by("day")
        )
    ]

    by_request_type = [
        {
            **row,
            "avg_latency_ms": round(row["avg_latency_ms"], 2) if row["avg_latency_ms"] is not None else None,
        }
        for row in (
            qs.values("request_type")
            .annotate(
                attempts=Count("id"),
                successful=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
                total_tokens=Sum("total_tokens"),
                avg_latency_ms=Avg("latency_ms"),
            )
            .order_by("-attempts", "request_type")
        )
    ]

    by_model = [
        {
            **row,
            "success_rate": round(row["successful"] / row["attempts"], 4) if row["attempts"] else None,
            "avg_latency_ms": round(row["avg_latency_ms"], 2) if row["avg_latency_ms"] is not None else None,
        }
        for row in (
            qs.values("model_name")
            .annotate(
                attempts=Count("id"),
                successful=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
                total_tokens=Sum("total_tokens"),
                avg_latency_ms=Avg("latency_ms"),
            )
            .order_by("-attempts", "model_name")
        )
    ]

    by_credential = []
    if is_platform_admin:
        by_credential = list(
            qs.values("provider_key__key_id", "provider_key__label", "provider_key__quota_group")
            .annotate(
                attempts=Count("id"),
                successful=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
                failed=Count("id", filter=~Q(status=AIUsageLog.STATUS_SUCCESS)),
                total_tokens=Sum("total_tokens"),
                avg_latency_ms=Avg("latency_ms"),
            )
            .order_by("-attempts")
        )

    recent_activity = [
        {
            "attempt_id": str(row["attempt_id"]),
            "operation_id": str(row["operation_id"]),
            "request_type": row["request_type"],
            "model_name": row["model_name"],
            "status": row["status"],
            "error_code": row["error_code"],
            "attempt_number": row["attempt_number"],
            "latency_ms": row["latency_ms"],
            "total_tokens": row["total_tokens"],
            "review_id": row["review_id"],
            "issue_id": row["issue_id"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in qs.values(
            "attempt_id",
            "operation_id",
            "request_type",
            "model_name",
            "status",
            "error_code",
            "attempt_number",
            "latency_ms",
            "total_tokens",
            "review_id",
            "issue_id",
            "created_at",
        )[: max(1, min(int(recent_limit), 100))]
    ]

    return {
        "total_logical_operations": agg["total_logical_operations"] or 0,
        "total_api_attempts": total_attempts,
        "successful_attempts": successful,
        "failed_attempts": agg["failed_attempts"] or 0,
        "interrupted_attempts": agg["interrupted_attempts"] or 0,
        "retry_attempts": agg["retry_attempts"] or 0,
        "success_rate": success_rate,
        "attempts_with_token_metadata": agg["attempts_with_token_metadata"] or 0,
        "attempts_missing_token_metadata": agg["attempts_missing_token_metadata"] or 0,
        "input_tokens": agg["input_tokens"],
        "output_tokens": agg["output_tokens"],
        "thinking_tokens": agg["thinking_tokens"],
        "cached_tokens": agg["cached_tokens"],
        "total_tokens": agg["total_tokens"],
        "avg_latency_ms": round(agg["avg_latency_ms"], 2) if agg["avg_latency_ms"] is not None else None,
        "by_date": by_date,
        "by_request_type": by_request_type,
        "by_model": by_model,
        "by_credential": by_credential,
        "recent_activity": recent_activity,
    }


def get_ai_usage_activity(
    *,
    organization,
    start_date=None,
    end_date=None,
    request_type: str = "",
    status: str = "",
    model_name: str = "",
    include_benchmarks: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """Return paginated, sanitized AIUsageLog activity for an authorized workspace."""
    qs = _filtered_usage_queryset(
        organization=organization,
        start_date=start_date,
        end_date=end_date,
        include_benchmarks=include_benchmarks,
        is_platform_admin=include_benchmarks,
    )
    if request_type:
        qs = qs.filter(request_type=request_type)
    if status:
        qs = qs.filter(status=status)
    if model_name:
        qs = qs.filter(model_name=model_name)

    total = qs.count()
    bounded_limit = max(1, min(int(limit), 100))
    bounded_offset = max(0, int(offset))

    rows = qs.values(
        "attempt_id",
        "operation_id",
        "request_type",
        "model_name",
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "cached_tokens",
        "total_tokens",
        "latency_ms",
        "attempt_number",
        "status",
        "error_code",
        "review_id",
        "issue_id",
        "created_at",
    )[bounded_offset : bounded_offset + bounded_limit]

    items = [
        {
            "attempt_id": str(r["attempt_id"]),
            "operation_id": str(r["operation_id"]),
            "request_type": r["request_type"],
            "model_name": r["model_name"],
            "input_tokens": r["input_tokens"],
            "output_tokens": r["output_tokens"],
            "thinking_tokens": r["thinking_tokens"],
            "cached_tokens": r["cached_tokens"],
            "total_tokens": r["total_tokens"],
            "latency_ms": r["latency_ms"],
            "attempt_number": r["attempt_number"],
            "status": r["status"],
            "error_code": r["error_code"],
            "review_id": r["review_id"],
            "issue_id": r["issue_id"],
            "created_at": r["created_at"].isoformat(),
        }
        for r in rows
    ]
    return {"total": total, "limit": bounded_limit, "offset": bounded_offset, "items": items}


def get_admin_credentials_report(*, start_date=None, end_date=None) -> list[dict]:
    """Combine sanitized credential health metadata with global usage aggregates (admin-only)."""
    creds = get_sanitized_credentials_status()
    qs = AIUsageLog.objects.all()
    if start_date is not None:
        qs = qs.filter(created_at__gte=start_date)
    if end_date is not None:
        qs = qs.filter(created_at__lte=end_date)

    stats_by_key = {
        row["provider_key__key_id"]: row
        for row in (
            qs.filter(provider_key__isnull=False)
            .values("provider_key__key_id")
            .annotate(
                total_attempts=Count("id"),
                successful_attempts=Count("id", filter=Q(status=AIUsageLog.STATUS_SUCCESS)),
                failed_attempts=Count(
                    "id",
                    filter=~Q(status__in=(AIUsageLog.STATUS_SUCCESS, AIUsageLog.STATUS_INTERRUPTED)),
                ),
                total_tokens=Sum("total_tokens"),
                avg_latency_ms=Avg("latency_ms"),
            )
        )
    }

    report = []
    for cred in creds:
        st = stats_by_key.get(cred["key_id"], {})
        total_attempts = st.get("total_attempts") or 0
        successful = st.get("successful_attempts") or 0
        avg_lat = st.get("avg_latency_ms")
        report.append(
            {
                **cred,
                "total_attempts": total_attempts,
                "successful_attempts": successful,
                "failed_attempts": st.get("failed_attempts") or 0,
                "success_rate": round(successful / total_attempts, 4) if total_attempts else None,
                "total_tokens": st.get("total_tokens"),
                "avg_latency_ms": round(avg_lat, 2) if avg_lat is not None else None,
            }
        )
    return report
