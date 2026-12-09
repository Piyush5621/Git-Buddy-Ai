import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, time as dt_time, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponseForbidden
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.exceptions import PermissionDenied, ValidationError

import requests
from django.contrib.auth.models import User
from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import active_tokens, resolve_tenant, user_workspace
from .tasks import enqueue_delivery, enqueue_indexing_job
from .models import (
    ApiToken,
    IndexingJob,
    Issue,
    Organization,
    OrganizationMember,
    Repository,
    RepositoryFile,
    Review,
    RepositoryHook,
    WebhookDelivery,
    UserProfile,
)
from .serializers import (
    IndexingJobSerializer,
    RepositoryFileDetailSerializer,
    RepositoryFileListSerializer,
    RepositorySerializer,
    organizations_for,
    IssueSerializer,
    OrganizationSerializer,
    ReviewListSerializer,
    ReviewSerializer,
    UserSerializer,
)
from .services.gemini import chat_about_issue, model_name
from .services.review import review_source, review_patches
from .services.credentials import seal, unseal
from .services.ai_usage import (
    get_admin_credentials_report,
    get_ai_usage_activity,
    get_ai_usage_summary,
)
from .services.context_retrieval import retrieve_repository_context
from .services.dependencies import bfs_related_files
from .services.github import (
    GitHubAccessError,
    GitHubTransientError,
    _safe_github_request,
    fetch_pr_files,
    pr_snapshot,
    verify_repo_access,
)

logger = logging.getLogger(__name__)

AI_ERROR = {"error": "AI review failed. Please try again."}


class ObjectBodyView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method == "POST" and not isinstance(request.data, dict):
            raise ValidationError("Expected an object.")


class PublicView(ObjectBodyView):
    parser_classes = [JSONParser]
    permission_classes = [AllowAny]
    authentication_classes = []


class GitHubAuthUrlView(PublicView):
    def get(self, request):
        client_id = os.getenv("GITHUB_CLIENT_ID", "").strip()
        redirect_uri = os.getenv("GITHUB_REDIRECT_URI", "http://localhost:5173/auth/callback")
        scope = "read:user user:email repo"

        if not client_id or not os.getenv("GITHUB_CLIENT_SECRET", "").strip():
            return Response(
                {
                    "url": None,
                    "client_id_configured": False,
                    "message": "GitHub sign-in needs a configured OAuth client ID and secret.",
                }
            )

        state = signing.dumps(secrets.token_urlsafe(32), salt="github-state")
        request.session["oauth_state"] = state
        verifier = secrets.token_urlsafe(48)
        request.session["oauth_verifier"] = verifier
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = urlencode(dict(client_id=client_id, redirect_uri=redirect_uri, scope=scope, state=state,
                                prompt="select_account", code_challenge=challenge, code_challenge_method="S256"))
        auth_url = f"https://github.com/login/oauth/authorize?{params}"
        return Response({"url": auth_url, "client_id_configured": True})


class GitHubOAuthCallbackView(PublicView):
    """
    Exchanges temporary OAuth code for access token, fetches profile from GitHub,
    creates/updates User & Organization, and returns session token.
    """

    def post(self, request):
        state = request.data.get("state")
        if not state or state != request.session.pop("oauth_state", None):
            return Response({"error": "OAuth state mismatch."}, status=400)
        try:
            signing.loads(state, salt="github-state", max_age=600)
        except signing.BadSignature:
            return Response({"error": "OAuth request expired."}, status=400)
        verifier = request.session.pop("oauth_verifier", None)
        if not verifier:
            return Response({"error": "Please restart GitHub sign-in."}, status=400)
        code = request.data.get("code")
        if not code:
            return Response({"error": "Missing code parameter."}, status=400)

        client_id = os.getenv("GITHUB_CLIENT_ID", "").strip()
        client_secret = os.getenv("GITHUB_CLIENT_SECRET", "").strip()

        if not client_id or not client_secret:
            return Response(
                {
                    "error": "GitHub OAuth not configured on server (missing GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET in backend/.env)."
                },
                status=500,
            )

        token_url = "https://github.com/login/oauth/access_token"
        headers = {"Accept": "application/json"}
        token_data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": os.getenv("GITHUB_REDIRECT_URI", "http://localhost:5173/auth/callback"),
        }

        try:
            token_resp = _safe_github_request(
                "POST", token_url, headers=headers, json=token_data, timeout=15
            )
            token_resp.raise_for_status()
            token_json = token_resp.json()
        except Exception as exc:
            logger.exception("Failed to contact GitHub OAuth token endpoint: %s", exc)
            return Response({"error": "Failed to exchange OAuth code."}, status=502)

        access_token = token_json.get("access_token") if isinstance(token_json, dict) else None
        if not access_token:
            return Response({"error": "GitHub rejected the OAuth exchange."}, status=400)

        user_headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
        }
        try:
            user_resp = _safe_github_request(
                "GET", "https://api.github.com/user", headers=user_headers, timeout=15
            )
            user_resp.raise_for_status()
            gh_user = user_resp.json()
        except Exception as exc:
            logger.exception("Failed to fetch user profile from GitHub: %s", exc)
            return Response({"error": "Failed to fetch GitHub profile."}, status=502)

        if not isinstance(gh_user, dict) or type(gh_user.get("id")) is not int or not isinstance(gh_user.get("login"), str):
            return Response({"error": "Invalid GitHub profile."}, status=502)
        github_id = str(gh_user.get("id"))
        username = gh_user.get("login") or f"gh_user_{github_id}"
        email = gh_user.get("email") or ""
        name = gh_user.get("name") or username
        avatar_url = gh_user.get("avatar_url") or ""

        return self.complete_login(request, github_id, username, email, name, avatar_url, access_token)

    @transaction.atomic
    def complete_login(self, request, github_id, username, email, name, avatar_url, access_token):
        profile = UserProfile.objects.select_for_update().filter(github_id=github_id).first()
        if profile is None:
            # A deterministic, reserved login serializes concurrent first sign-ins.
            internal_name = "github:" + github_id
            user, created = User.objects.get_or_create(username=internal_name, defaults={"email": email, "first_name": name[:150]})
            if created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
                profile = UserProfile(user=user, github_id=github_id)
            else:
                profile = UserProfile.objects.filter(user=user, github_id=github_id).first()
                if profile is None:
                    return Response({"error": "Account identity conflict."}, status=409)
        user = profile.user
        if not user.is_active:
            raise PermissionDenied("Account is inactive.")
        profile.avatar_url = avatar_url
        profile.github_username = username
        profile.github_token = seal(access_token)
        profile.save()

        return login_response(request, user, username)


def login_response(request, user, display_name):
    membership = OrganizationMember.objects.select_related("organization").filter(user=user).first()
    if membership:
        org = membership.organization
    else:
        org = Organization.objects.create(name=f"{display_name}'s Team", slug=f"team-{secrets.token_hex(8)}")
        OrganizationMember.objects.create(organization=org, user=user, role="owner")
    token = ApiToken.generate_token(user)
    request.session.flush()
    request.session.set_expiry(30 * 86400)
    request.session["portal_token"] = hashlib.sha256(token.encode()).hexdigest()
    return Response({
        "token": token, "user": UserSerializer(user).data,
        "organizations": OrganizationSerializer(organizations_for(user), many=True, context={"user": user}).data,
        "active_organization": OrganizationSerializer(org, context={"user": user}).data,
    })


class DemoLoginView(PublicView):
    @staticmethod
    def enabled():
        return settings.DEBUG and os.getenv("ENABLE_DEMO_LOGIN", "").lower() == "true"

    def get(self, request):
        return Response({"enabled": self.enabled()})

    @transaction.atomic
    def post(self, request):
        if not self.enabled():
            return Response({"error": "Demo login is disabled."}, status=403)
        name = request.data.get("username", "developer")
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,40}", name):
            return Response({"error": "Invalid demo name."}, status=400)
        user = User.objects.create_user(username=f"demo-{secrets.token_hex(12)}", first_name=name)
        UserProfile.objects.create(user=user)
        return login_response(request, user, name)


class LogoutView(APIView):
    def post(self, request):
        request.auth.delete()
        request.session.flush()
        return Response(status=204)


class CurrentUserView(APIView):
    """
    Returns current authenticated user details and accessible organizations.
    """

    def get(self, request):
        user = request.user
        active_tenant = resolve_tenant(request)
        user_orgs = organizations_for(user)
        return Response(
            {
                "authenticated": True,
                "user": UserSerializer(user).data,
                "organizations": OrganizationSerializer(
                    user_orgs, many=True, context={"user": user}
                ).data,
                "active_organization": OrganizationSerializer(
                    active_tenant, context={"user": user}
                ).data,
            }
        )


class OrganizationListCreateView(ObjectBodyView):
    """
    Lists user organizations or creates a new Organization (workspace/team).
    """

    def get(self, request):
        user = request.user
        orgs = organizations_for(user)

        return Response(
            OrganizationSerializer(orgs, many=True, context={"user": user}).data
        )

    @transaction.atomic
    def post(self, request):
        name = request.data.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            return Response({"error": "Organization name is required."}, status=400)

        user = request.user
        name = name.strip()
        slug = f"{slugify(name)[:75] or 'team'}-{secrets.token_hex(8)}"
        org = Organization.objects.create(name=name, slug=slug)
        OrganizationMember.objects.create(organization=org, user=user, role=OrganizationMember.ROLE_OWNER)

        return Response(
            OrganizationSerializer(org, context={"user": user}).data, status=201
        )


class ReviewListCreateView(ObjectBodyView):
    def get(self, request):
        tenant = resolve_tenant(request)
        reviews = (
            Review.objects.filter(organization=tenant)
            .select_related("organization").annotate(issue_count=Count("issues"))
            .order_by("-created_at")
        )
        return Response(ReviewListSerializer(reviews, many=True).data)

    def post(self, request):
        code = request.data.get("code")
        language = request.data.get("language")

        tenant = resolve_tenant(request)
        try:
            review = review_source(tenant, request.user, code, language)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=400)

        return Response(ReviewSerializer(review).data, status=201)


def unavailable_repository(tenant, repository, hook):
    return bool(hook and hook.organization_id != tenant.id)


class PRReviewView(ObjectBodyView):
    def post(self, request):
        pr_url = request.data.get("pr_url", "")
        if not isinstance(pr_url, str) or not pr_url.strip():
            return Response({"error": "pr_url is required."}, status=400)
        pr_url = pr_url.strip()

        tenant = resolve_tenant(request)
        repository = "/".join(pr_url.split("/")[3:5]).lower()
        if unavailable_repository(tenant, repository, RepositoryHook.objects.filter(repository=repository).first()):
            raise PermissionDenied("Repository unavailable in this workspace.")
        user_token = get_effective_github_token(request.user)
        try:
            files, limited = fetch_pr_files(pr_url, token=user_token)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=400)
        except Exception:
            logger.exception("GitHub fetch failed")
            return Response(
                {"error": "Could not fetch the pull request. Is the repository public?"},
                status=502,
            )

        if not files:
            return Response(
                {
                    "error": (
                        "No reviewable files found in this pull request. "
                        "All files may be binary, generated, or too large."
                    )
                },
                status=400,
            )

        try:
            review = review_patches(tenant, request.user, pr_url, files, limited, token=user_token)
        except RuntimeError:
            return Response(AI_ERROR, status=502)
        return Response(ReviewSerializer(review).data, status=201)


class ReviewDetailView(APIView):
    def get(self, request, review_id):
        review = get_object_or_404(Review, pk=review_id, organization=resolve_tenant(request))
        data = ReviewSerializer(review).data
        return Response(data)


class ReviewSourceView(APIView):
    def get(self, request, review_id):
        review = get_object_or_404(
            Review.objects.select_related("index_version__repository"),
            pk=review_id,
            organization=resolve_tenant(request),
        )
        file_path = (request.query_params.get("file") or "").strip()
        if not file_path:
            return Response({"error": "file query parameter is required."}, status=400)

        if review.index_version_id:
            if review.index_version.repository.is_private and not get_effective_github_token(request.user):
                raise PermissionDenied("GitHub authentication is required to view private repository source.")
            repo_file = RepositoryFile.objects.filter(
                index_version=review.index_version, path=file_path
            ).first()
            if repo_file and repo_file.content:
                return Response(
                    {
                        "file": repo_file.path,
                        "commit_sha": review.commit_sha or review.index_version.commit_sha,
                        "complete": True,
                        "start_line": 1,
                        "end_line": repo_file.line_count,
                        "source": repo_file.content,
                    }
                )

        # Fallback: check stored immutable context_references if available
        return Response({"error": "Reviewed source file is unavailable."}, status=404)


class IssueFeedbackView(ObjectBodyView):
    def post(self, request, issue_id):
        issue = get_object_or_404(Issue, pk=issue_id, review__organization=resolve_tenant(request))
        feedback = request.data.get("feedback")
        if feedback not in ("up", "down"):
            return Response(
                {"error": 'Feedback must be "up" or "down".'},
                status=400,
            )
        issue.feedback = feedback
        issue.save(update_fields=["feedback"])
        return Response(IssueSerializer(issue).data)


class IssueStatusView(ObjectBodyView):
    VALID_STATUSES = {
        Issue.REVIEW_OPEN,
        Issue.REVIEW_ADDRESSED,
        Issue.REVIEW_DISMISSED,
        Issue.REVIEW_NEEDS_DISCUSSION,
    }

    def post(self, request, issue_id):
        issue = get_object_or_404(Issue, pk=issue_id, review__organization=resolve_tenant(request))
        review_status = request.data.get("review_status")
        if review_status not in self.VALID_STATUSES:
            return Response(
                {"error": "review_status must be open, addressed, dismissed, or needs_discussion."},
                status=400,
            )
        issue.review_status = review_status
        issue.save(update_fields=["review_status"])
        return Response(IssueSerializer(issue).data)


def installation_secret(master, hook):
    identity = f"{hook.organization_id}/{hook.repository}".encode()
    return hmac.new(master.encode(), identity, hashlib.sha256).hexdigest()


class GitHubWebhookView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = [JSONParser]

    """
    Receives GitHub webhook events for pull requests, reviews modified files with Gemini,
    and automatically posts a review comment directly onto the PR.
    """

    def _verify_signature(self, request) -> bool:
        secret = os.getenv("GITHUB_WEBHOOK_SECRET", "").strip()
        if not secret:
            return False

        # GitHub includes repository identity in the signed body. Use it only to
        # select a key until the signature has been verified.
        body = request.body
        payload = request.data
        repo = payload.get("repository") if isinstance(payload, dict) else None
        name = repo.get("full_name") if isinstance(repo, dict) else None
        if not name and isinstance(repo, dict) and isinstance(repo.get("owner"), dict):
            name = f"{repo['owner'].get('login')}/{repo.get('name')}"
        if not isinstance(name, str):
            return False
        hook = RepositoryHook.objects.filter(repository=name.lower(), hook_id__isnull=False).first()
        if not hook:
            return False
        request.signing_installation = (hook.pk, hook.organization_id)
        secret = installation_secret(secret, hook)
        sig_header = request.headers.get("X-Hub-Signature-256", "")
        if not sig_header.startswith("sha256="):
            logger.warning("Webhook: missing or malformed X-Hub-Signature-256 header")
            return False

        expected = hmac.new(
            key=secret.encode("utf-8"),
            msg=body,
            digestmod=hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(sig_header[7:].encode(), expected.encode())

    def post(self, request):
        event = request.headers.get("X-GitHub-Event", "")

        logger.info(
            "Webhook received | event=%s | content-type=%s | body-size=%d",
            event,
            request.content_type,
            len(request.body),
        )

        if not self._verify_signature(request):
            logger.warning("Webhook: signature mismatch — request rejected")
            return Response({"error": "Invalid signature"}, status=403)

        if event == "ping":
            logger.info("Webhook: ping received — sending pong")
            return Response({"status": "pong", "message": "Webhook active"}, status=200)

        if event != "pull_request":
            logger.info("Webhook: ignoring event '%s'", event)
            return Response(
                {"status": "ignored", "reason": f"Unhandled event '{event}'"}, status=200
            )

        data = request.data
        if not isinstance(data, dict):
            return Response({"error": "Expected a JSON object."}, status=400)
        action = data.get("action")
        logger.info("Webhook: pull_request action='%s'", action)

        installation_id, _ = request.signing_installation
        changes = data.get("changes")
        pr = data.get("pull_request")
        retargeted = (action == "edited" and isinstance(changes, dict) and "base" in changes
                      and isinstance(pr, dict) and isinstance(pr.get("base"), dict)
                      and RepositoryHook.objects.filter(pk=installation_id,
                          required_review_branch=pr["base"].get("ref")).exclude(required_review_branch="").exists())
        if action not in ("opened", "synchronize", "reopened") and not retargeted:
            return Response(
                {"status": "ignored", "reason": f"Action '{action}' does not require review"},
                status=200,
            )

        pr_data = data.get("pull_request", {})
        if not isinstance(pr_data, dict):
            return Response({"error": "Invalid pull request."}, status=400)
        pr_url = pr_data.get("html_url")
        pr_number = pr_data.get("number")
        repo_data = data.get("repository", {})
        if not isinstance(repo_data, dict) or not isinstance(repo_data.get("owner"), dict):
            return Response({"error": "Invalid repository."}, status=400)
        owner = repo_data.get("owner", {}).get("login")
        repo = repo_data.get("name")

        logger.info("Webhook: processing PR #%s — %s", pr_number, pr_url)

        if not pr_url or not pr_number or not owner or not repo:
            logger.error(
                "Webhook: malformed payload — pr_url=%s pr_number=%s owner=%s repo=%s",
                pr_url,
                pr_number,
                owner,
                repo,
            )
            return Response({"error": "Malformed pull request payload."}, status=400)

        repository = f"{owner}/{repo}".lower()
        if str(repo_data.get("full_name", repository)).lower() != repository:
            return Response({"error": "Inconsistent repository identity."}, status=400)
        if (not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository) or repo in (".", "..") or len(repository) > 255
                or pr_url != f"https://github.com/{owner}/{repo}/pull/{pr_number}" or type(pr_number) is not int or not 1 <= pr_number <= 2147483647
                ):
            return Response({"error": "Invalid PR identity."}, status=400)
        hook = RepositoryHook.objects.select_related("organization", "installer").filter(repository=repository, hook_id__isnull=False).first()
        if not hook:
            return Response({"error": "Unknown repository."}, status=403)
        if request.signing_installation != (hook.pk, hook.organization_id):
            return Response({"error": "Installation changed."}, status=403)
        if not hook.installer.is_active or not OrganizationMember.objects.filter(user=hook.installer, organization=hook.organization, role__in=("admin","owner")).exists():
            return Response({"error": "Inactive installation."}, status=403)
        tenant, user = hook.organization, hook.installer
        user_token = get_effective_github_token(user)
        if not tenant or not user_token:
            return Response({"error": "Webhook installation incomplete. Reconnect GitHub."}, status=403)
        delivery = request.headers.get("X-GitHub-Delivery", "")
        if not re.fullmatch(r"[A-Za-z0-9-]{1,100}", delivery):
            return Response({"error": "Invalid delivery ID."}, status=400)
        digest = hashlib.sha256(request.body).hexdigest()
        try:
            with transaction.atomic():
                WebhookDelivery.objects.create(
                    delivery_id=delivery, payload_digest=digest, organization=tenant,
                    repository=repository, pull_number=pr_number, status="queued",
                    merge_status="send_pending" if hook.required_review_branch and hook.required_review_branch == pr_snapshot(pr_data)["base_branch"] else "",
                    installation_pk=hook.pk if hook else None, installer_pk=user.pk if user else None,
                    pr_metadata={**pr_snapshot(pr_data), "action": action, "repository_id": repo_data.get("id"),
                                 "repository": repository, "number": pr_number, "url": pr_url},
                    available_at=timezone.now(),
                )
                transaction.on_commit(lambda: enqueue_delivery(delivery))
        except IntegrityError:
            if WebhookDelivery.objects.filter(Q(delivery_id=delivery) | Q(payload_digest=digest)).exists():
                return Response({"status": "duplicate"})
            raise
        return Response({"status": "queued", "delivery_id": delivery}, status=202)


class DashboardStatsView(APIView):
    """
    Returns aggregated KPIs, health metrics, and category breakdown for the SaaS dashboard,
    filtered to the active organization / tenant.
    """

    def get(self, request):
        tenant = resolve_tenant(request)
        tenant_filter = {"organization": tenant}
        issue_filter = {"review__organization": tenant}
        reviews = Review.objects.filter(**tenant_filter).aggregate(
            total=Count("id"), pr=Count("id", filter=Q(source="pr")), code=Count("id", filter=Q(source="code")))
        issues = Issue.objects.filter(**issue_filter).aggregate(total=Count("id"), **{
            severity: Count("id", filter=Q(severity=severity)) for severity in ("high", "medium", "low")
        })
        total_reviews, pr_count, code_count = reviews["total"], reviews["pr"], reviews["code"]
        total_issues, high_count, med_count, low_count = issues["total"], issues["high"], issues["medium"], issues["low"]

        category_counts = (
            Issue.objects.filter(**issue_filter)
            .values("category")
            .annotate(count=Count("id"))
            .order_by("-count")[:5]
        )

        penalty = (high_count * 10) + (med_count * 4) + (low_count * 1)
        health_score = max(35, min(99, 100 - penalty)) if total_reviews > 0 else 100

        recent_reviews = (
            Review.objects.filter(**tenant_filter)
            .select_related("organization").annotate(issue_count=Count("issues"))
            .order_by("-created_at")[:6]
        )

        today_start = timezone.localtime(timezone.now()).replace(hour=0, minute=0, second=0, microsecond=0)
        ai_today = get_ai_usage_summary(
            organization=tenant,
            start_date=today_start,
            include_benchmarks=bool(request.user.is_staff or request.user.is_superuser),
            is_platform_admin=bool(request.user.is_staff or request.user.is_superuser),
            recent_limit=5,
        )

        data = {
            "total_reviews": total_reviews,
            "total_issues": total_issues,
            "high_issues": high_count,
            "medium_issues": med_count,
            "low_issues": low_count,
            "pr_reviews": pr_count,
            "code_reviews": code_count,
            "health_score": health_score,
            "categories": list(category_counts),
            "recent_reviews": ReviewListSerializer(recent_reviews, many=True).data,
            "model_name": model_name(),
            "github_token_configured": bool(get_effective_github_token(request.user)),
            "ai_usage_today": {
                "total_logical_operations": ai_today["total_logical_operations"],
                "total_api_attempts": ai_today["total_api_attempts"],
                "total_tokens": ai_today["total_tokens"],
                "success_rate": ai_today["success_rate"],
            },
            "active_organization": (
                OrganizationSerializer(tenant, context={"user": request.user}).data
                if tenant
                else None
            ),
        }
        return Response(data)


def _parse_usage_date_range(request):
    """Parse period=today|7d|30d|custom (with start/end YYYY-MM-DD) into timezone-aware bounds."""
    now = timezone.now()
    local_now = timezone.localtime(now)
    period = (request.query_params.get("period") or "7d").strip().lower()
    if period == "today":
        start_dt = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        return period, start_dt, now
    if period == "7d":
        start_dt = (local_now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        return period, start_dt, now
    if period == "30d":
        start_dt = (local_now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        return period, start_dt, now
    if period == "custom":
        raw_start = (request.query_params.get("start") or "").strip()
        raw_end = (request.query_params.get("end") or "").strip()
        if not raw_start or not raw_end:
            raise ValidationError("start and end dates are required for custom period.")
        try:
            d_start = datetime.strptime(raw_start, "%Y-%m-%d").date()
            d_end = datetime.strptime(raw_end, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValidationError("Invalid date format; expected YYYY-MM-DD.") from exc
        if d_start > d_end:
            raise ValidationError("start date must be on or before end date.")
        if (d_end - d_start).days > 90:
            raise ValidationError("Date range cannot exceed 90 days.")
        tz = timezone.get_current_timezone()
        start_dt = timezone.make_aware(datetime.combine(d_start, dt_time.min), tz)
        end_dt = timezone.make_aware(datetime.combine(d_end, dt_time.max), tz)
        return period, start_dt, end_dt
    raise ValidationError("period must be today, 7d, 30d, or custom.")


class AIUsageSummaryView(APIView):
    def get(self, request):
        tenant = resolve_tenant(request)
        period, start_dt, end_dt = _parse_usage_date_range(request)
        is_admin = bool(request.user.is_staff or request.user.is_superuser)
        summary = get_ai_usage_summary(
            organization=tenant,
            start_date=start_dt,
            end_date=end_dt,
            include_benchmarks=is_admin,
            is_platform_admin=is_admin,
        )
        summary.update(
            {
                "period": period,
                "start_date": start_dt.isoformat(),
                "end_date": end_dt.isoformat(),
                "is_platform_admin": is_admin,
                "cost_estimate": {
                    "available": False,
                    "label": "Cost estimate unavailable",
                },
            }
        )
        return Response(summary)


class AIUsageActivityView(APIView):
    def get(self, request):
        tenant = resolve_tenant(request)
        _, start_dt, end_dt = _parse_usage_date_range(request)
        is_admin = bool(request.user.is_staff or request.user.is_superuser)
        req_type = (request.query_params.get("request_type") or "").strip()
        status_val = (request.query_params.get("status") or "").strip()
        model_val = (request.query_params.get("model") or "").strip()
        try:
            limit = int(request.query_params.get("limit", 20))
            offset = int(request.query_params.get("offset", 0))
        except (TypeError, ValueError) as exc:
            raise ValidationError("limit and offset must be integers.") from exc

        data = get_ai_usage_activity(
            organization=tenant,
            start_date=start_dt,
            end_date=end_dt,
            request_type=req_type,
            status=status_val,
            model_name=model_val,
            include_benchmarks=is_admin,
            limit=limit,
            offset=offset,
        )
        return Response(data)


class AIUsageCredentialsView(APIView):
    def get(self, request):
        if not (request.user.is_staff or request.user.is_superuser):
            raise PermissionDenied("Platform administrator access is required.")
        _, start_dt, end_dt = _parse_usage_date_range(request)
        return Response(
            {
                "credentials": get_admin_credentials_report(start_date=start_dt, end_date=end_dt),
            }
        )


class IssueAIChatView(ObjectBodyView):
    """
    Interactive Q&A assistant for explaining an issue, recommending fixes,
    or generating framework-specific unit tests with Gemini.
    """

    def post(self, request, issue_id):
        issue = get_object_or_404(
            Issue.objects.select_related("review"),
            pk=issue_id,
            review__organization=resolve_tenant(request),
        )
        question = request.data.get("question")
        history = request.data.get("history", [])

        if not isinstance(history, list) or len(history) > 6 or any(
            not isinstance(m, dict) or m.get("role") not in ("user", "model") or not isinstance(m.get("content"), str)
            or len(m["content"]) > 4000 for m in history
        ):
            return Response({"error": "Invalid chat history."}, status=400)
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            return Response({"error": "Question is required."}, status=400)

        rev = issue.review
        issue_dict = {
            "title": issue.title,
            "file": issue.file,
            "line": issue.line,
            "end_line": issue.end_line,
            "symbol_name": issue.symbol_name,
            "severity": issue.severity,
            "category": issue.category,
            "problem": issue.problem,
            "why_it_matters": issue.why_it_matters,
            "root_cause": issue.root_cause,
            "potential_impact": issue.potential_impact,
            "original_source": issue.original_source[:1500],
            "proposed_replacement": issue.proposed_replacement[:1500],
            "suggested_fix": issue.suggested_fix,
            "fix_explanation": issue.fix_explanation,
            "assumptions": issue.assumptions,
            "supporting_evidence": (issue.supporting_evidence or [])[:5],
            "commit_sha": rev.commit_sha,
            "validation_status": issue.validation_status,
            "validation_reason": (issue.validation_details or {}).get("reason", ""),
            "context_warnings": (rev.context_metadata or {}).get("warnings", []),
        }

        try:
            answer = chat_about_issue(
                issue_dict,
                question,
                history,
                organization=rev.organization,
                user=request.user,
                review=rev,
                issue=issue,
            )
            return Response({"response": answer})
        except Exception:
            logger.warning("AI chat unavailable for issue #%s", issue_id)
            return Response({"error": "AI chat unavailable."}, status=502)


def get_effective_github_token(user):
    profile = getattr(user, "profile", None)
    return unseal(profile.github_token) if profile and profile.github_token else ""


def get_current_webhook_url(request=None):
    """
    Returns the public webhook destination URL (preferring CURRENT_TUNNEL_URL from .env).
    """
    tunnel_url = os.getenv("CURRENT_TUNNEL_URL", "").strip().rstrip("/")
    if tunnel_url:
        return f"{tunnel_url}/api/webhooks/github/"
    if request:
        return request.build_absolute_uri("/api/webhooks/github/")
    return "http://localhost:8000/api/webhooks/github/"


class GitHubUserReposView(APIView):
    """
    Fetches the authenticated user's repositories from GitHub API
    and checks if our webhook is already active on each repo.
    """

    def get(self, request):
        tenant = resolve_tenant(request)
        token = get_effective_github_token(request.user)
        if not token:
            return Response(
                {
                    "error": "GitHub token not found. Please sign in with GitHub to view your repositories."
                },
                status=403,
            )

        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        try:
            resp = _safe_github_request(
                "GET",
                "https://api.github.com/user/repos?per_page=100&sort=updated&affiliation=owner,collaborator",
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 401:
                return Response(
                    {
                        "error": "GitHub authorization expired or invalid. Please reconnect GitHub.",
                        "reconnect_github": True,
                    },
                    status=401,
                )
            if resp.status_code != 200:
                return Response(
                    {"error": "GitHub repository listing failed."},
                    status=resp.status_code,
                )
            repos_data = resp.json()
        except Exception as exc:
            logger.exception("Failed to fetch user repos from GitHub: %s", exc)
            return Response({"error": "Failed to connect to GitHub API."}, status=502)

        webhook_url = get_current_webhook_url(request)
        names = [r["full_name"].lower() for r in repos_data]
        hooks = RepositoryHook.objects.in_bulk(names, field_name="repository")
        indexed_repos = {
            repo.full_name: repo
            for repo in Repository.objects.select_related("active_index").filter(
                organization=tenant, full_name__in=names
            )
        }
        result = []
        for r in repos_data:
            full_name = r.get("full_name", "")
            hook = hooks.get(full_name.lower())
            if unavailable_repository(tenant, full_name, hook):
                continue
            indexed = indexed_repos.get(full_name.lower())
            result.append(
                {
                    "id": r.get("id"),
                    "name": r.get("name"),
                    "full_name": full_name,
                    "owner": r.get("owner", {}).get("login"),
                    "private": r.get("private", False),
                    "language": r.get("language") or "",
                    "html_url": r.get("html_url"),
                    "default_branch": r.get("default_branch", "main"),
                    "description": r.get("description") or "",
                    "stars": r.get("stargazers_count", 0),
                    "forks": r.get("forks_count", 0),
                    "webhook_active": bool(hook and hook.hook_id),
                    "webhook_id": hook.hook_id if hook else None,
                    "updated_at": r.get("updated_at"),
                    "indexing_status": indexed.indexing_status if indexed else Repository.STATUS_IDLE,
                    "last_indexed_commit": indexed.last_indexed_commit if indexed else "",
                }
            )

        return Response(
            {
                "repositories": result,
                "webhook_url": webhook_url,
                "total_count": len(result),
            }
        )


class GitHubWebhookToggleView(ObjectBodyView):
    """
    1-Click install or delete webhook on a GitHub repository.
    """

    def post(self, request):
        tenant = resolve_tenant(request)
        if not tenant.members.filter(user=request.user, role__in=("owner", "admin")).exists():
            raise PermissionDenied("Workspace admin required.")
        owner, repo, enable = (request.data.get(k) for k in ("owner", "repo", "enable"))
        if not all(isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}", v) for v in (owner, repo)) or not isinstance(enable, bool):
            raise ValidationError("Invalid repository or enable flag.")
        token = get_effective_github_token(request.user)
        if not token:
            raise PermissionDenied("GitHub login required. Please reconnect GitHub.")
        repository = f"{owner}/{repo}".lower()
        if unavailable_repository(tenant, repository, None):
            raise PermissionDenied("Repository unavailable in this workspace.")
        url = f"https://api.github.com/repos/{repository}/hooks"
        destination = get_current_webhook_url(request)
        secret = os.getenv("GITHUB_WEBHOOK_SECRET", "").strip()
        if enable and (not secret or not os.getenv("CURRENT_TUNNEL_URL", "").startswith("https://")):
            return Response({"error": "Configure an HTTPS webhook URL and signing secret."}, status=503)
        headers = {"Authorization": f"Bearer {token}"}
        try:
            with transaction.atomic():
                hook, _ = RepositoryHook.objects.select_for_update().get_or_create(repository=repository,
                    defaults={"organization": tenant, "installer": request.user})
                if hook.organization_id != tenant.id:
                    raise PermissionDenied("Repository unavailable in this workspace.")
                if not enable:
                    if hook.hook_id:
                        response = _safe_github_request("DELETE", f"{url}/{hook.hook_id}", headers=headers, timeout=12)
                        if response.status_code != 204:
                            raise requests.RequestException("Hook removal unconfirmed")
                    hook.delete()
                    return Response({"status": "disabled"})
                payload = {"name": "web", "active": True, "events": ["pull_request"],
                           "config": {"url": destination, "content_type": "json", "secret": installation_secret(secret, hook)}}
                response = _safe_github_request("PATCH" if hook.hook_id else "POST",
                    f"{url}/{hook.hook_id}" if hook.hook_id else url, json=payload, headers=headers, timeout=12)
                response.raise_for_status()
                hook.hook_id = int(response.json()["id"])
                hook.installer = request.user
                hook.save()
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in (401, 403, 404):
                return Response({"error": "Reconnect GitHub with repository webhook administration access."}, status=403)
            return Response({"error": "GitHub could not update the installation."}, status=502)
        except (requests.RequestException, ValueError, KeyError):
            return Response({"error": "GitHub could not update the installation."}, status=502)
        return Response({"status": "enabled", "webhook_id": hook.hook_id, "webhook_url": destination})


def _validate_repo_slug(owner: str, repo: str) -> str | None:
    full_name = f"{owner}/{repo}".lower()
    if (
        not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", full_name)
        or repo in (".", "..")
        or len(full_name) > 255
    ):
        return None
    return full_name


def _get_authorized_repo(request, owner: str, repo: str) -> tuple[Organization, Repository]:
    tenant = resolve_tenant(request)
    full_name = _validate_repo_slug(owner, repo)
    if not full_name:
        raise ValidationError({"error": "Invalid repository identifier."})
    repository = get_object_or_404(
        Repository.objects.select_related("active_index"),
        organization=tenant,
        full_name=full_name,
    )
    if repository.is_private and not get_effective_github_token(request.user):
        raise PermissionDenied("GitHub authentication is required to access private repository indexes.")
    return tenant, repository


class RepositoryPullRequestsView(APIView):
    def get(self, request, owner, repo):
        tenant = resolve_tenant(request)
        name = _validate_repo_slug(owner, repo)
        if not name:
            raise ValidationError("Invalid repository.")
        get_object_or_404(RepositoryHook, organization=tenant, repository=name, hook_id__isnull=False)
        jobs = WebhookDelivery.objects.filter(organization=tenant, repository=name).select_related("review").annotate(
            findings=Count("review__issues"),
            high=Count("review__issues", filter=Q(review__issues__severity="high")),
            medium=Count("review__issues", filter=Q(review__issues__severity="medium")),
            low=Count("review__issues", filter=Q(review__issues__severity="low")),
        ).order_by("-created_at")[:100]
        deliveries = []
        for job in jobs:
            stage = job.stage if job.status == "running" else job.status
            if job.status == "queued" and job.last_error == "waiting_for_index":
                stage = "waiting_for_context"
            deliveries.append({**job.pr_metadata, "number": job.pull_number, "stage": stage,
                               "reason": job.last_error, "review_id": job.review_id,
                               "review_status": job.review.status if job.review_id else None,
                               "reviewed_at": job.review.created_at if job.review_id else None,
                               "commit": job.review.commit_sha if job.review_id else "",
                               "findings": job.findings, "high": job.high, "medium": job.medium, "low": job.low})
        result = {"deliveries": deliveries}
        if request.query_params.get("github") == "1":
            token = get_effective_github_token(request.user)
            if not token:
                raise PermissionDenied("Reconnect GitHub to list pull requests.")
            try:
                response = _safe_github_request("GET", f"https://api.github.com/repos/{name}/pulls",
                    headers={"Authorization": f"Bearer {token}"}, params={"state": "all", "per_page": 50,
                    "sort": "updated", "direction": "desc"}, timeout=12)
                response.raise_for_status()
                result["pulls"] = [{**pr_snapshot(pr), "number": pr["number"],
                                    "state": "merged" if pr.get("merged_at") else pr.get("state")}
                                   for pr in response.json()]
            except requests.RequestException:
                result["github_error"] = "Could not read GitHub pull requests. Check repository access."
        return Response(result)


class RepositoryIndexStartView(ObjectBodyView):
    def post(self, request, owner, repo):
        tenant = resolve_tenant(request)
        full_name = _validate_repo_slug(owner, repo)
        if not full_name:
            return Response({"error": "Invalid repository identifier."}, status=400)

        token = get_effective_github_token(request.user)
        if not token:
            return Response({"error": "GitHub authentication is required to index repositories."}, status=403)

        hook = RepositoryHook.objects.filter(repository=full_name, hook_id__isnull=False).first()
        if unavailable_repository(tenant, full_name, hook):
            return Response({"error": "Repository is reserved by another workspace."}, status=403)

        try:
            gh_repo = verify_repo_access(owner, repo, token)
        except GitHubAccessError as exc:
            return Response({"error": str(exc)}, status=403)
        except GitHubTransientError as exc:
            return Response({"error": str(exc)}, status=503)
        except Exception:
            return Response({"error": "Failed to verify repository access on GitHub."}, status=502)

        with transaction.atomic():
            repository, _ = Repository.objects.select_for_update().get_or_create(
                organization=tenant,
                full_name=full_name,
                defaults={
                    "github_id": gh_repo["id"],
                    "owner": gh_repo.get("owner", {}).get("login") or owner,
                    "name": gh_repo.get("name") or repo,
                    "default_branch": gh_repo.get("default_branch") or "main",
                    "is_private": bool(gh_repo.get("private", False)),
                    "html_url": gh_repo.get("html_url") or "",
                },
            )
            repository.github_id = gh_repo["id"]
            repository.default_branch = gh_repo.get("default_branch") or repository.default_branch
            repository.is_private = bool(gh_repo.get("private", False))
            repository.html_url = gh_repo.get("html_url") or repository.html_url

            existing = IndexingJob.objects.filter(
                repository=repository,
                status__in=(IndexingJob.STATUS_QUEUED, IndexingJob.STATUS_RUNNING),
            ).first()
            if existing:
                return Response(
                    {
                        "repository": RepositorySerializer(repository).data,
                        "job": IndexingJobSerializer(existing).data,
                        "already_active": True,
                    },
                    status=200,
                )

            force_rebuild = bool(request.data.get("force_rebuild", False))
            job = IndexingJob.objects.create(
                repository=repository,
                organization=tenant,
                requested_by=request.user,
                status=IndexingJob.STATUS_QUEUED,
                available_at=timezone.now(),
            )
            repository.indexing_status = Repository.STATUS_QUEUED
            repository.save(
                update_fields=["github_id", "default_branch", "is_private", "html_url", "indexing_status", "updated_at"]
            )
            transaction.on_commit(lambda: enqueue_indexing_job(job.id, force_rebuild=force_rebuild))

        return Response(
            {
                "repository": RepositorySerializer(repository).data,
                "job": IndexingJobSerializer(job).data,
                "already_active": False,
            },
            status=202,
        )


class RepositoryIndexStatusView(APIView):
    def get(self, request, owner, repo):
        _, repository = _get_authorized_repo(request, owner, repo)
        latest_job = repository.indexing_jobs.first()
        return Response(
            {
                "repository": RepositorySerializer(repository).data,
                "latest_job": IndexingJobSerializer(latest_job).data if latest_job else None,
            }
        )


class IndexingJobDetailView(APIView):
    def get(self, request, job_id):
        tenant = resolve_tenant(request)
        job = get_object_or_404(
            IndexingJob.objects.select_related("repository"),
            pk=job_id,
            organization=tenant,
        )
        if job.repository.is_private and not get_effective_github_token(request.user):
            raise PermissionDenied("GitHub authentication is required to view private repository jobs.")
        return Response(IndexingJobSerializer(job).data)


class RepositoryFilesListView(APIView):
    def get(self, request, owner, repo):
        _, repository = _get_authorized_repo(request, owner, repo)
        if not repository.active_index_id:
            return Response({"total": 0, "limit": 50, "offset": 0, "files": []})

        qs = (
            RepositoryFile.objects.filter(index_version=repository.active_index)
            .annotate(symbol_count=Count("symbols"))
            .order_by("path")
        )
        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(path__icontains=search)
        language = (request.query_params.get("language") or "").strip().lower()
        if language:
            qs = qs.filter(language=language)
        parse_status = (request.query_params.get("parse_status") or "").strip().lower()
        if parse_status:
            qs = qs.filter(parse_status=parse_status)

        try:
            limit = min(max(int(request.query_params.get("limit", 50)), 1), 100)
        except ValueError:
            limit = 50
        try:
            offset = max(int(request.query_params.get("offset", 0)), 0)
        except ValueError:
            offset = 0

        total = qs.count()
        page = qs[offset : offset + limit]
        return Response(
            {
                "total": total,
                "limit": limit,
                "offset": offset,
                "files": RepositoryFileListSerializer(page, many=True).data,
            }
        )


class RepositoryFileSymbolsView(APIView):
    def get(self, request, owner, repo, file_id):
        _, repository = _get_authorized_repo(request, owner, repo)
        if not repository.active_index_id:
            return Response({"error": "Repository has no completed index."}, status=404)
        repo_file = get_object_or_404(
            RepositoryFile.objects.prefetch_related("symbols"),
            pk=file_id,
            index_version=repository.active_index,
        )
        try:
            depth = min(max(int(request.query_params.get("depth", 1)), 1), 2)
        except ValueError:
            depth = 1
        data = RepositoryFileDetailSerializer(repo_file).data
        graph = bfs_related_files(repository.active_index, repo_file.id, max_depth=depth)
        data.update(graph)
        return Response(data)


class RepositoryContextPreviewView(ObjectBodyView):
    def post(self, request, owner, repo):
        _, repository = _get_authorized_repo(request, owner, repo)
        data = request.data
        changed_files = data.get("changed_files")

        if not changed_files:
            file_id = data.get("file_id")
            if not file_id:
                return Response({"error": "Provide file_id or changed_files."}, status=400)
            if not repository.active_index_id:
                return Response({"error": "Repository has no completed index."}, status=404)
            repo_file = get_object_or_404(
                RepositoryFile,
                pk=file_id,
                index_version=repository.active_index,
            )
            entry = {"path": repo_file.path, "change_type": "modified"}
            if data.get("start_line") is not None:
                try:
                    start_line = int(data["start_line"])
                    end_line = int(data.get("end_line") or start_line)
                except (TypeError, ValueError):
                    return Response({"error": "Invalid line range."}, status=400)
                if start_line < 1 or end_line < start_line:
                    return Response({"error": "Invalid line range."}, status=400)
                entry["start_line"] = start_line
                entry["end_line"] = end_line
            changed_files = [entry]

        if not isinstance(changed_files, list) or len(changed_files) > 20:
            return Response({"error": "changed_files must be a list of at most 20 items."}, status=400)

        try:
            max_depth = int(data.get("max_depth", 2))
        except (TypeError, ValueError):
            max_depth = 2

        target_commit = (data.get("commit_sha") or "").strip() or None
        result = retrieve_repository_context(
            repository=repository,
            changed_files=changed_files,
            target_commit=target_commit,
            max_bfs_depth=max_depth,
        )
        return Response(result)


@ensure_csrf_cookie
def server_portal_view(request):
    """Server-rendered Django Template portal with CSRF-protected quick audit form."""
    token = active_tokens().filter(key=request.session.get("portal_token")).first()
    if not token:
        return HttpResponseForbidden("Sign in through the GitBuddy frontend to open the audit portal.")
    try:
        tenant = user_workspace(token.user, request.GET.get("org_id"))
    except PermissionDenied:
        return HttpResponseForbidden("Workspace membership required.")
    code = request.POST.get("code", "")
    language = request.POST.get("language", "python")
    review, error = None, ""
    if request.method == "POST":
        try:
            review = review_source(tenant, token.user, code, language)
        except ValueError as exc:
            error = str(exc)
    reviews = Review.objects.filter(organization=tenant)
    return render(request, "reviews/portal.html", {
        "recent_reviews": reviews.select_related("organization").annotate(issue_count=Count("issues"))[:8],
        "total_reviews": reviews.count(), "total_issues": Issue.objects.filter(review__organization=tenant).count(),
        "org_count": token.user.org_memberships.count(), "model_name": model_name(), "created_review": review,
        "created_issues": review.issues.all() if review else [], "error_message": error,
        "submitted_code": code, "submitted_language": language,
        "frontend_url": os.getenv("GITHUB_REDIRECT_URI", "http://localhost:5173/auth/callback").split("/auth/callback")[0],
    })
