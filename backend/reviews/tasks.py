"""The database owns scheduling, leases and results. Broker messages carry only a receipt ID."""
import logging
import os
import re
import uuid
from datetime import timedelta

from celery import shared_task
from django.db import DatabaseError, transaction
from django.db.models import Case, F, Q, Value, When
from django.utils import timezone

from .models import IndexingJob, Issue, OrganizationMember, Repository, RepositoryHook, RepositoryIndexVersion, WebhookDelivery
from .serializers import IssueSerializer
from .services.credentials import unseal
from .services.evidence_validation import STATUS_SOURCE_VERIFIED
from .services.gemini import added_lines
from .services.github import (
    CommentAccessDenied,
    post_review_status,
    GitHubAccessError,
    fetch_pr_files,
    fetch_pr_metadata,
    find_inline_comment,
    find_review_comment,
    format_review_markdown,
    post_pr_comment,
    post_pr_inline_comment,
    verify_repo_access,
)
from .services.indexing import execute_indexing_job
from .services.review import analyze_patches, persist, resolve_pr_context

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
ACTIVE = ("queued", "running")


def due(now):
    return WebhookDelivery.objects.filter(status__in=ACTIVE, available_at__lte=now)


def due_indexing(now):
    return IndexingJob.objects.filter(status__in=ACTIVE, available_at__lte=now)


def enqueue_delivery(key):
    """Best-effort immediate publish after DB commit; Beat recovers missed or failed publishes."""
    try:
        process_delivery.apply_async(args=[key], retry=False)
    except Exception as exc:
        logger.warning("Immediate dispatch failed for delivery %s (%s); Beat will recover.", key, type(exc).__name__)


def enqueue_indexing_job(job_id, force_rebuild: bool = False):
    """Best-effort immediate publish after DB commit; Beat recovers missed or failed publishes."""
    try:
        args = [str(job_id), True] if force_rebuild else [str(job_id)]
        process_indexing_job.apply_async(args=args, retry=False)
    except Exception as exc:
        logger.warning("Immediate dispatch failed for indexing job %s (%s); Beat will recover.", job_id, type(exc).__name__)


@shared_task
def dispatch_due():
    now = timezone.now()
    candidates = due(now).filter(Q(publish_after__isnull=True) | Q(publish_after__lte=now))
    for key in candidates.order_by("available_at").values_list("pk", flat=True)[:100]:
        if candidates.filter(pk=key).update(publish_after=now + timedelta(seconds=45)):
            # A crash on either side of publication makes the row eligible again.
            process_delivery.apply_async(args=[key], retry=False)

    dirty = WebhookDelivery.objects.filter(merge_status__in=("send_pending", "send_final"))
    for key in dirty.order_by("created_at").values_list("pk", flat=True)[:100]:
        publish_merge_status.delay(key)

    idx_candidates = due_indexing(now).filter(Q(publish_after__isnull=True) | Q(publish_after__lte=now))
    for job_id in idx_candidates.order_by("available_at").values_list("pk", flat=True)[:100]:
        if idx_candidates.filter(pk=job_id).update(publish_after=now + timedelta(seconds=45)):
            process_indexing_job.apply_async(args=[str(job_id)], retry=False)


class InstallationUnavailable(Exception):
    pass


def authorized_identity(job):
    hook = RepositoryHook.objects.select_related("installer__profile").filter(repository=job.repository).first()
    if (
        job.installation_pk is not None
        and hook
        and hook.pk == job.installation_pk
        and hook.hook_id
        and hook.installer_id == job.installer_pk
        and hook.organization_id == job.organization_id
        and hook.installer.is_active
        and OrganizationMember.objects.filter(
            organization_id=job.organization_id,
            user_id=hook.installer_id,
            role__in=("owner", "admin"),
        ).exists()
    ):
        profile = getattr(hook.installer, "profile", None)
        if profile and profile.github_token:
            return hook.installer, unseal(profile.github_token)
    raise InstallationUnavailable()


def merge_result(job):
    if job.status in ACTIVE:
        return "pending", "GitBuddy is reviewing this commit"
    review = job.review
    if job.status != "completed" or not review or review.status != "ai" or review.commit_sha != job.pr_metadata.get("head_sha"):
        return "error", "A complete AI review is required"
    if review.issues.filter(severity="high").exists():
        return "failure", "High-severity findings require a fix"
    # The reviewer only accepts findings on additions. A deletion-only file is unassessed.
    if not review.patches or any(not added_lines(patch) for patch in review.patches.values()):
        return "error", "Changed lines could not be fully reviewed"
    return "success", "Review complete with no high-severity findings"


@shared_task
def publish_merge_status(key):
    # GitHub stores statuses per commit. Serialize publications for the installation
    # and combine the latest delivery of each PR sharing this SHA.
    with transaction.atomic():
        job = WebhookDelivery.objects.get(pk=key)
        hook = RepositoryHook.objects.select_for_update().filter(pk=job.installation_pk).first()
        if not hook or not hook.required_review_branch or hook.required_review_branch != job.pr_metadata.get("base_branch"):
            return
        _, token = authorized_identity(job)
        sha = job.pr_metadata.get("head_sha", "")
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            return
        related = WebhookDelivery.objects.filter(installation_pk=hook.pk, organization_id=hook.organization_id,
            repository=hook.repository, pr_metadata__base_branch=hook.required_review_branch,
            pr_metadata__head_sha=sha).exclude(merge_status="")
        dirty = list(related.select_for_update().filter(merge_status__in=("send_pending", "send_final"))
                     .values_list("pk", flat=True))
        if not dirty:
            return
        latest = {}
        for delivery in related.select_related("review").order_by("-created_at", "-pk"):
            latest.setdefault(delivery.pull_number, delivery)
        rank = {"success": 0, "pending": 1, "error": 2, "failure": 3}
        state, message = max((merge_result(d) for d in latest.values()), key=lambda result: rank[result[0]])
        post_review_status(job.repository, sha, state, message, token)
        related.filter(pk__in=dirty).update(merge_status="sent")


def finish(owned, status, error="", **fields):
    owned.update(status=status, available_at=None, lease=None, last_error=error,
                 merge_status=Case(When(merge_status="", then=Value("")), default=Value("send_final")), **fields)


def retry_later(job, owned, error):
    if job.attempts >= MAX_ATTEMPTS:
        finish(owned, "needs_attention" if job.comment_started else "failed", error)
    else:
        delay = timedelta(seconds=10 * 2 ** (job.attempts - 1))
        owned.update(status="queued", available_at=timezone.now() + delay, publish_after=None,
                     lease=None, last_error=error)


def execute(job, owned):
    user, token = authorized_identity(job)
    url = f"https://github.com/{job.repository}/pull/{job.pull_number}"
    if not job.review_id:
        owned.update(stage="fetching_changes")
        files, limited = fetch_pr_files(url, token=token)
        if not files:
            finish(owned, "skipped", "no_reviewable_patches")
            return
        meta = fetch_pr_metadata(url, token=token)
        head_sha = meta.get("head_sha", "")
        expected = job.pr_metadata
        for key in ("head_sha", "base_sha"):
            if expected.get(key) and not meta.get(key):
                raise RuntimeError("PR metadata unavailable")
            if expected.get(key) and expected[key] != meta[key]:
                finish(owned, "skipped", "revision_superseded")
                return
        is_fork = bool(meta.get("is_fork", False))
        repo_context, idx, fallback_reason = resolve_pr_context(
            job.organization, job.repository, head_sha, files, is_fork=is_fork
        )

        # If index for PR head commit is missing and we have an authorized user + commit, schedule non-blocking indexing once.
        if (
            not repo_context
            and fallback_reason in ("index_unavailable", "repository_not_indexed")
            and head_sha
            and user is not None
            and job.attempts == 1
        ):
            repo_obj = Repository.objects.filter(
                organization=job.organization, full_name=job.repository.lower()
            ).first()
            if not repo_obj:
                try:
                    owner_name, repo_name = job.repository.split("/", 1)
                    gh_repo = verify_repo_access(owner_name, repo_name, token)
                    repo_obj, _ = Repository.objects.get_or_create(
                        organization=job.organization,
                        full_name=job.repository.lower(),
                        defaults={
                            "github_id": gh_repo["id"],
                            "owner": owner_name,
                            "name": repo_name,
                            "default_branch": gh_repo.get("default_branch") or "main",
                            "is_private": bool(gh_repo.get("private", False)),
                            "html_url": gh_repo.get("html_url") or "",
                        },
                    )
                except Exception:
                    repo_obj = None

            if repo_obj:
                with transaction.atomic():
                    Repository.objects.select_for_update().get(pk=repo_obj.pk)
                    existing_idx_job = IndexingJob.objects.filter(
                        repository=repo_obj,
                        target_commit=head_sha,
                        status__in=(IndexingJob.STATUS_QUEUED, IndexingJob.STATUS_RUNNING),
                    ).first()
                    if not existing_idx_job:
                        failed_idx = IndexingJob.objects.filter(
                            repository=repo_obj,
                            target_commit=head_sha,
                            status=IndexingJob.STATUS_FAILED,
                        ).exists()
                        if not failed_idx:
                            existing_idx_job = IndexingJob.objects.create(
                                repository=repo_obj,
                                organization=job.organization,
                                requested_by=user,
                                target_commit=head_sha,
                                is_branch_head=False,
                                status=IndexingJob.STATUS_QUEUED,
                                available_at=timezone.now(),
                            )
                            transaction.on_commit(lambda job_id=existing_idx_job.id: enqueue_indexing_job(job_id))
                        else:
                            fallback_reason = "index_failed"
                if existing_idx_job:
                    owned.update(
                        status="queued",
                        available_at=timezone.now() + timedelta(seconds=15),
                        publish_after=None,
                        lease=None,
                        last_error="waiting_for_index",
                    )
                    return

        if not repo_context and job.last_error == "waiting_for_index" and (
            timezone.now() < job.created_at + timedelta(minutes=3)
            and IndexingJob.objects.filter(organization=job.organization, repository__full_name=job.repository,
                                           target_commit=head_sha, status__in=("queued", "running")).exists()
        ):
            owned.update(status="queued", available_at=timezone.now() + timedelta(seconds=10),
                         publish_after=None, lease=None, attempts=F("attempts") - 1)
            return

        if not repo_context and fallback_reason == "index_unavailable" and job.attempts > 1:
            if head_sha and IndexingJob.objects.filter(
                organization=job.organization,
                repository__full_name=job.repository.lower(),
                target_commit=head_sha,
                status=IndexingJob.STATUS_FAILED,
            ).exists():
                fallback_reason = "index_failed"
            else:
                fallback_reason = "index_pending_timeout"

        findings, fields = analyze_patches(
            job.organization,
            url,
            files,
            limited,
            defer_transient=job.attempts < MAX_ATTEMPTS,
            set_stage=lambda stage: owned.update(stage=stage),
            user=user,
            operation_id=uuid.uuid5(uuid.NAMESPACE_URL, "gitbuddy:delivery:" + job.pk),
            pr_metadata={**meta, **job.pr_metadata, "trigger": "webhook"},
            repo_context=repo_context,
            commit_sha=head_sha,
            index_version_id=idx.id if idx else None,
            fallback_reason=fallback_reason,
        )
        with transaction.atomic():
            if not owned.select_for_update().exists():
                return
            authorized_identity(job)
            job.review = persist(job.organization, user, findings, **fields)
            owned.update(review=job.review)

    _, token = authorized_identity(job)
    owned.update(stage="publishing_comment")
    marker = f"<!-- gitbuddy-delivery:{job.payload_digest} -->"
    if job.comment_started:
        found = find_review_comment(job.repository, job.pull_number, marker, token)
        if found:
            finish(owned, "completed", comment_id=found)
        else:
            retry_later(job, owned, "comment_unconfirmed")
        return

    issues = IssueSerializer(job.review.issues.all(), many=True).data
    body = format_review_markdown(job.review.summary, issues, job.review)[:64000] + "\n\n" + marker
    # Commit intent before POST. After this point every recovery attempt is read-only on GitHub.
    if not owned.filter(comment_started=False).update(comment_started=True):
        return
    job.comment_started = True
    owner, repo = job.repository.split("/")
    comment = post_pr_comment(owner, repo, job.pull_number, body, token=token)
    _publish_inline_comments(job, owner, repo, token)
    finish(owned, "completed", comment_id=int(comment["id"]))


def _publish_inline_comments(job, owner: str, repo: str, token: str):
    """Best-effort inline comment publication, disabled by default and gated on source verification."""
    if os.getenv("ENABLE_GITHUB_INLINE_COMMENTS", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return
    review = job.review
    if not review or review.status != "ai" or not review.commit_sha:
        return

    meta = fetch_pr_metadata(f"https://github.com/{job.repository}/pull/{job.pull_number}", token=token)
    if meta.get("head_sha") != review.commit_sha:
        review.issues.filter(github_comment_status="").update(
            github_comment_status="skipped",
            github_comment_error="PR head commit changed since review.",
        )
        return

    patches = review.patches or {}
    diff_lines_by_file = {fn: added_lines(p) for fn, p in patches.items()}

    for issue in review.issues.all():
        if issue.github_comment_id:
            continue
        if issue.validation_status != STATUS_SOURCE_VERIFIED:
            Issue.objects.filter(pk=issue.pk).update(
                github_comment_status="skipped",
                github_comment_error=f"Validation status is {issue.validation_status}.",
            )
            continue
        if not issue.file or issue.file not in diff_lines_by_file or issue.line not in diff_lines_by_file[issue.file]:
            Issue.objects.filter(pk=issue.pk).update(
                github_comment_status="skipped",
                github_comment_error="Location is not an eligible added line in PR diff.",
            )
            continue

        marker = f"<!-- gitbuddy-inline:{job.payload_digest}:{issue.id} -->"
        if issue.github_comment_status == "pending":
            try:
                found = find_inline_comment(job.repository, job.pull_number, marker, token)
                if found:
                    Issue.objects.filter(pk=issue.pk).update(
                        github_comment_id=found,
                        github_comment_status="posted",
                        github_comment_error="",
                    )
                    continue
            except Exception as exc:
                Issue.objects.filter(pk=issue.pk).update(
                    github_comment_status="failed",
                    github_comment_error=type(exc).__name__[:255],
                )
                continue

        if not Issue.objects.filter(pk=issue.pk, github_comment_status="").update(github_comment_status="pending"):
            continue

        heading = issue.title or issue.problem
        comment_body = (
            f"**[{issue.severity.upper()}] {heading}** (`{issue.category}`)\n\n"
            f"{issue.problem}\n\n"
            f"**Suggested fix (unverified):**\n```\n{issue.proposed_replacement or issue.suggested_fix}\n```\n\n"
            f"{marker}"
        )
        try:
            posted = post_pr_inline_comment(
                owner, repo, job.pull_number, review.commit_sha, issue.file, issue.line, comment_body, token
            )
            Issue.objects.filter(pk=issue.pk).update(
                github_comment_id=int(posted["id"]),
                github_comment_status="posted",
                github_comment_error="",
            )
        except Exception as exc:
            Issue.objects.filter(pk=issue.pk).update(
                github_comment_status="failed",
                github_comment_error=type(exc).__name__[:255],
            )


@shared_task(soft_time_limit=460, time_limit=480)
def process_delivery(key):
    now = timezone.now()
    lease = uuid.uuid4()
    if not due(now).filter(pk=key).update(status="running", lease=lease, attempts=F("attempts") + 1,
                                         available_at=now + timedelta(minutes=9), publish_after=None):
        return
    owned = WebhookDelivery.objects.filter(pk=key, lease=lease)
    job = owned.select_related("organization", "review").get()
    if job.attempts > MAX_ATTEMPTS:
        finish(owned, "needs_attention" if job.comment_started else "failed", "attempts_exhausted")
        return
    try:
        execute(job, owned)
    except CommentAccessDenied:
        finish(owned, "needs_attention", "comment_access_denied")
    except DatabaseError:
        # Commit outcome may be unknown. The lease expires and the DB determines the next step.
        raise
    except InstallationUnavailable:
        finish(owned, "needs_attention" if job.comment_started else "failed", "installation_unavailable")
    except Exception as exc:
        logger.warning("Delivery %s attempt %d failed (%s)", key, job.attempts, type(exc).__name__)
        if isinstance(exc, ValueError) and not job.comment_started:
            finish(owned, "failed", "invalid_or_unavailable_pr")
        else:
            retry_later(job, owned, type(exc).__name__)


def _fail_indexing_job(owned, job, error_msg: str):
    now = timezone.now()
    owned.update(
        status=IndexingJob.STATUS_FAILED,
        available_at=None,
        lease=None,
        completed_at=now,
        error_message=error_msg[:255],
    )
    if not job.is_branch_head:
        return
    repo = job.repository
    fallback_status = repo.active_index.status if repo.active_index_id else Repository.STATUS_FAILED
    Repository.objects.filter(pk=repo.pk).update(indexing_status=fallback_status)


@shared_task(soft_time_limit=460, time_limit=480)
def process_indexing_job(job_id, force_rebuild: bool = False):
    now = timezone.now()
    lease = uuid.uuid4()
    if not due_indexing(now).filter(pk=job_id).update(
        status=IndexingJob.STATUS_RUNNING,
        lease=lease,
        attempts=F("attempts") + 1,
        available_at=now + timedelta(minutes=9),
        publish_after=None,
    ):
        return

    owned = IndexingJob.objects.filter(pk=job_id, lease=lease)
    job = owned.select_related("repository", "repository__active_index", "organization", "requested_by__profile").get()

    if job.attempts > MAX_ATTEMPTS:
        _fail_indexing_job(owned, job, "attempts_exhausted")
        return

    user = job.requested_by
    if (
        not user
        or not user.is_active
        or not OrganizationMember.objects.filter(organization_id=job.organization_id, user_id=user.pk).exists()
    ):
        _fail_indexing_job(owned, job, "workspace_membership_unavailable")
        return

    profile = getattr(user, "profile", None)
    token = unseal(profile.github_token) if profile and profile.github_token else ""
    if not token:
        _fail_indexing_job(owned, job, "github_credentials_unavailable")
        return

    try:
        execute_indexing_job(job, owned, token, force_rebuild=bool(force_rebuild))
    except DatabaseError:
        raise
    except GitHubAccessError as exc:
        _fail_indexing_job(owned, job, str(exc))
    except Exception as exc:
        logger.warning("Indexing job %s attempt %d failed (%s)", job_id, job.attempts, type(exc).__name__)
        if job.attempts >= MAX_ATTEMPTS:
            _fail_indexing_job(owned, job, type(exc).__name__)
        else:
            delay = timedelta(seconds=10 * 2 ** (job.attempts - 1))
            owned.update(
                status=IndexingJob.STATUS_QUEUED,
                available_at=timezone.now() + delay,
                publish_after=None,
                lease=None,
                error_message=type(exc).__name__[:255],
            )
