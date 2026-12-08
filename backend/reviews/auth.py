import hashlib
from datetime import timedelta

from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import ApiToken, OrganizationMember


def active_tokens():
    return ApiToken.objects.select_related("user").filter(
        user__is_active=True, created_at__gt=timezone.now() - timedelta(days=30)
    )


class TokenAuth(authentication.BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() not in ("bearer", "token"):
            raise exceptions.AuthenticationFailed("Invalid authorization header.")
        digest = hashlib.sha256(parts[1].encode()).hexdigest()
        token = active_tokens().filter(key=digest).first()
        if not token:
            raise exceptions.AuthenticationFailed("Invalid or expired session token.")
        return token.user, token


def user_workspace(user, org_id=None):
    memberships = OrganizationMember.objects.select_related("organization").filter(user=user)
    if org_id is not None:
        if not str(org_id).isascii() or not str(org_id).isdigit() or len(str(org_id)) > 18:
            raise exceptions.PermissionDenied("Invalid workspace.")
        memberships = memberships.filter(organization_id=org_id)
    membership = memberships.first()
    if not membership:
        raise exceptions.PermissionDenied("Workspace membership required.")
    return membership.organization


def resolve_tenant(request):
    return user_workspace(request.user, request.headers.get("X-Organization-Id", request.query_params.get("org_id")))
