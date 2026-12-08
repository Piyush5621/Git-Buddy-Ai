"""Centralized Gemini API credential loading, health-aware Round Robin, and quota-group management."""
import hashlib
import logging
import os
import re
import threading
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone

from ..models import AIProviderKey

logger = logging.getLogger(__name__)

RR_REDIS_KEY = "gitbuddy:gemini:rr_counter"
QUOTA_GROUP_REDIS_PREFIX = "gitbuddy:gemini:quota_cooldown:"
DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = int(os.getenv("GEMINI_RATE_LIMIT_COOLDOWN_SECONDS", "60"))

_local_lock = threading.Lock()
_local_rr_counter = 0


@dataclass(frozen=True)
class LoadedCredential:
    key_id: str
    label: str
    quota_group: str
    secret: str
    fingerprint: str


def _fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _get_redis_client():
    """Return a short-timeout Redis client using the existing Celery broker URL, or None."""
    try:
        import redis

        url = getattr(settings, "CELERY_BROKER_URL", "") or os.getenv("CELERY_BROKER_URL", "")
        if not url or not url.startswith(("redis://", "rediss://")):
            return None
        return redis.Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=1.0)
    except Exception:
        return None


def load_configured_credentials() -> list[LoadedCredential]:
    """
    Load configured GEMINI_API_KEY and numbered GEMINI_API_KEY_<N> credentials from environment.
    Ignores empty values and deduplicates identical secrets without hardcoding a key limit.
    """
    raw_slots: list[tuple[int, str, str, str, str]] = []
    default_group = (os.getenv("GEMINI_API_KEY_QUOTA_GROUP") or "default").strip() or "default"

    primary = (os.getenv("GEMINI_API_KEY") or "").strip()
    if primary:
        raw_slots.append(
            (
                1,
                "primary",
                (os.getenv("GEMINI_API_KEY_LABEL") or "Primary").strip() or "Primary",
                default_group,
                primary,
            )
        )

    numbered_pattern = re.compile(r"^GEMINI_API_KEY_(\d+)$")
    for env_name, env_val in os.environ.items():
        match = numbered_pattern.match(env_name)
        if not match:
            continue
        idx = int(match.group(1))
        if idx < 2:
            continue
        secret = (env_val or "").strip()
        if not secret:
            continue
        label = (os.getenv(f"GEMINI_API_KEY_{idx}_LABEL") or f"Key {idx}").strip() or f"Key {idx}"
        qgroup = (os.getenv(f"GEMINI_API_KEY_{idx}_QUOTA_GROUP") or default_group).strip() or default_group
        raw_slots.append((idx, f"key_{idx}", label, qgroup, secret))

    raw_slots.sort(key=lambda item: item[0])

    seen_fingerprints: set[str] = set()
    credentials: list[LoadedCredential] = []
    for _, key_id, label, qgroup, secret in raw_slots:
        fp = _fingerprint(secret)
        if fp in seen_fingerprints:
            logger.warning("Duplicate Gemini API credential ignored for slot '%s'.", key_id)
            continue
        seen_fingerprints.add(fp)
        credentials.append(
            LoadedCredential(
                key_id=key_id,
                label=label,
                quota_group=qgroup,
                secret=secret,
                fingerprint=fp,
            )
        )
    return credentials


def sync_provider_keys(credentials: list[LoadedCredential]) -> dict[str, AIProviderKey]:
    """
    Ensure AIProviderKey metadata rows exist for configured credentials without storing secrets.
    Resets an invalid key to unknown when its underlying secret fingerprint changes.
    """
    synced: dict[str, AIProviderKey] = {}
    for cred in credentials:
        obj, created = AIProviderKey.objects.get_or_create(
            key_id=cred.key_id,
            defaults={
                "label": cred.label[:120],
                "quota_group": cred.quota_group[:120],
                "key_fingerprint": cred.fingerprint,
                "is_active": True,
                "health_status": AIProviderKey.HEALTH_UNKNOWN,
            },
        )
        if not created:
            updates = []
            if obj.label != cred.label[:120]:
                obj.label = cred.label[:120]
                updates.append("label")
            if obj.quota_group != cred.quota_group[:120]:
                obj.quota_group = cred.quota_group[:120]
                updates.append("quota_group")
            if obj.key_fingerprint != cred.fingerprint:
                obj.key_fingerprint = cred.fingerprint
                updates.append("key_fingerprint")
                if obj.health_status in (AIProviderKey.HEALTH_INVALID, AIProviderKey.HEALTH_COOLDOWN):
                    obj.health_status = AIProviderKey.HEALTH_UNKNOWN
                    obj.cooldown_until = None
                    obj.last_error_category = ""
                    updates.extend(["health_status", "cooldown_until", "last_error_category"])
            if updates:
                obj.save(update_fields=[*updates, "updated_at"])
        synced[cred.key_id] = obj
    return synced


def _next_rr_index() -> tuple[int, str]:
    """Increment shared Redis counter atomically; fall back conservatively to process-local lock."""
    client = _get_redis_client()
    if client is not None:
        try:
            val = int(client.incr(RR_REDIS_KEY)) - 1
            return val, "redis"
        except Exception as exc:
            logger.warning("Redis Round Robin counter unavailable (%s); using local fallback.", type(exc).__name__)

    global _local_rr_counter
    with _local_lock:
        val = _local_rr_counter
        _local_rr_counter += 1
    return val, "local_fallback"


def _redis_quota_in_cooldown(quota_group: str) -> bool:
    client = _get_redis_client()
    if client is None:
        return False
    try:
        return bool(client.exists(f"{QUOTA_GROUP_REDIS_PREFIX}{quota_group}"))
    except Exception:
        return False


def select_credential(exclude_key_ids: set[str] | None = None) -> tuple[LoadedCredential | None, AIProviderKey | None, str]:
    """
    Select an eligible Gemini credential using health-aware Round Robin.
    Returns (LoadedCredential, AIProviderKey, selection_mode) or (None, None, reason).
    """
    credentials = load_configured_credentials()
    if not credentials:
        return None, None, "no_credentials_configured"

    excluded = exclude_key_ids or set()
    try:
        key_rows = sync_provider_keys(credentials)
    except DatabaseError:
        key_rows = {}

    now = timezone.now()
    cooldown_groups: set[str] = set()
    for row in key_rows.values():
        if row.cooldown_until and row.cooldown_until > now:
            cooldown_groups.add(row.quota_group)

    eligible: list[tuple[LoadedCredential, AIProviderKey | None]] = []
    for cred in credentials:
        if cred.key_id in excluded:
            continue
        row = key_rows.get(cred.key_id)
        if row is not None:
            if not row.is_active or row.health_status in (AIProviderKey.HEALTH_INVALID, AIProviderKey.HEALTH_DISABLED):
                continue
            if row.cooldown_until and row.cooldown_until > now:
                continue
        if cred.quota_group in cooldown_groups or _redis_quota_in_cooldown(cred.quota_group):
            cooldown_groups.add(cred.quota_group)
            continue
        eligible.append((cred, row))

    if not eligible:
        return None, None, "all_credentials_unavailable"

    idx, mode = _next_rr_index()
    chosen_cred, chosen_row = eligible[idx % len(eligible)]
    if chosen_row is not None:
        try:
            AIProviderKey.objects.filter(pk=chosen_row.pk).update(last_used_at=now)
        except DatabaseError:
            pass
    return chosen_cred, chosen_row, mode


def mark_credential_success(provider_key: AIProviderKey | None) -> None:
    if provider_key is None:
        return
    try:
        AIProviderKey.objects.filter(pk=provider_key.pk).update(
            health_status=AIProviderKey.HEALTH_AVAILABLE,
            cooldown_until=None,
            last_error_category="",
            last_used_at=timezone.now(),
        )
    except DatabaseError:
        pass


def mark_credential_failure(
    provider_key: AIProviderKey | None,
    *,
    category: str,
    retry_after_seconds: int | None = None,
) -> None:
    """Update credential or quota-group health using sanitized failure categories."""
    if provider_key is None:
        return
    now = timezone.now()
    try:
        if category == "auth_failed":
            AIProviderKey.objects.filter(pk=provider_key.pk).update(
                health_status=AIProviderKey.HEALTH_INVALID,
                last_error_category="auth_failed",
                updated_at=now,
            )
        elif category == "rate_limited":
            seconds = max(5, int(retry_after_seconds or DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS))
            until = now + timedelta(seconds=seconds)
            AIProviderKey.objects.filter(quota_group=provider_key.quota_group).update(
                health_status=AIProviderKey.HEALTH_COOLDOWN,
                cooldown_until=until,
                last_error_category="rate_limited",
                updated_at=now,
            )
            client = _get_redis_client()
            if client is not None:
                try:
                    client.setex(f"{QUOTA_GROUP_REDIS_PREFIX}{provider_key.quota_group}", seconds, "1")
                except Exception:
                    pass
        elif category in ("permission_denied", "transient_error", "timeout"):
            AIProviderKey.objects.filter(pk=provider_key.pk).update(
                last_error_category=category[:64],
                updated_at=now,
            )
    except DatabaseError:
        pass


def get_sanitized_credentials_status() -> list[dict]:
    """Return non-secret metadata for configured Gemini credentials."""
    credentials = load_configured_credentials()
    try:
        sync_provider_keys(credentials)
        rows = AIProviderKey.objects.order_by("key_id")
        return [
            {
                "key_id": r.key_id,
                "label": r.label,
                "quota_group": r.quota_group,
                "is_active": r.is_active,
                "health_status": r.health_status,
                "cooldown_until": r.cooldown_until.isoformat() if r.cooldown_until else None,
                "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
                "last_error_category": r.last_error_category,
            }
            for r in rows
        ]
    except DatabaseError:
        return [
            {
                "key_id": c.key_id,
                "label": c.label,
                "quota_group": c.quota_group,
                "is_active": True,
                "health_status": AIProviderKey.HEALTH_UNKNOWN,
                "cooldown_until": None,
                "last_used_at": None,
                "last_error_category": "",
            }
            for c in credentials
        ]
