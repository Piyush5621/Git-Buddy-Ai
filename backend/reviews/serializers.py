from django.contrib.auth.models import User
from django.db.models import Count, OuterRef, Subquery
from rest_framework import serializers

from .models import (
    CodeSymbol,
    IndexingJob,
    Issue,
    Organization,
    OrganizationMember,
    Repository,
    RepositoryFile,
    RepositoryIndexVersion,
    Review,
    UserProfile,
)


def organizations_for(user):
    memberships = OrganizationMember.objects.filter(user=user)
    return Organization.objects.filter(pk__in=memberships.values("organization_id")).annotate(
        total_members=Count("members"),
        current_role=Subquery(memberships.filter(organization=OuterRef("pk")).values("role")[:1]),
    )


class OrganizationSerializer(serializers.ModelSerializer):
    member_count = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "created_at", "member_count", "role"]

    def get_member_count(self, obj):
        return obj.total_members if hasattr(obj, "total_members") else obj.members.count()

    def get_role(self, obj):
        if hasattr(obj, "current_role"):
            return obj.current_role
        user = self.context.get("user")
        if not user or not user.is_authenticated:
            return "member"
        membership = obj.members.filter(user=user).first()
        return membership.role if membership else "member"


class UserProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserProfile
        fields = ["github_id", "github_username", "avatar_url", "created_at"]


class UserSerializer(serializers.ModelSerializer):
    profile = UserProfileSerializer(read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "profile"]


class IssueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Issue
        fields = [
            "id",
            "title",
            "file",
            "line",
            "end_line",
            "symbol_name",
            "severity",
            "category",
            "problem",
            "why_it_matters",
            "root_cause",
            "potential_impact",
            "original_source",
            "suggested_fix",
            "proposed_replacement",
            "fix_explanation",
            "assumptions",
            "supporting_evidence",
            "validation_status",
            "validation_details",
            "github_comment_id",
            "github_comment_status",
            "github_comment_error",
            "review_status",
            "confidence",
            "feedback",
        ]


class ReviewSerializer(serializers.ModelSerializer):
    issues = IssueSerializer(many=True, read_only=True)
    organization_name = serializers.CharField(
        source="organization.name", read_only=True, default=""
    )

    class Meta:
        model = Review
        fields = [
            "id",
            "organization",
            "organization_name",
            "patches",
            "code",
            "language",
            "summary",
            "status",
            "source",
            "pr_url",
            "context_mode",
            "commit_sha",
            "index_version",
            "context_metadata",
            "created_at",
            "issues",
        ]


class ReviewListSerializer(serializers.ModelSerializer):
    pr = serializers.JSONField(source="context_metadata.pr", read_only=True, default=dict)
    issue_count = serializers.IntegerField(read_only=True)
    organization_name = serializers.CharField(
        source="organization.name", read_only=True, default=""
    )

    class Meta:
        model = Review
        fields = [
            "id",
            "organization",
            "organization_name",
            "language",
            "summary",
            "status",
            "source",
            "pr_url",
            "context_mode",
            "commit_sha",
            "created_at",
            "issue_count",
            "pr",
        ]


class RepositoryIndexVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RepositoryIndexVersion
        fields = [
            "id",
            "commit_sha",
            "branch",
            "status",
            "tree_truncated",
            "total_discovered_files",
            "eligible_files",
            "parsed_python_files",
            "text_indexed_files",
            "skipped_files",
            "failed_files",
            "total_source_bytes",
            "function_count",
            "class_count",
            "new_files",
            "modified_files",
            "unchanged_reused_files",
            "deleted_files",
            "files_downloaded",
            "resolved_dependencies",
            "unresolved_imports",
            "created_at",
            "completed_at",
        ]


class IndexingJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = IndexingJob
        fields = [
            "id",
            "repository",
            "target_commit",
            "status",
            "attempts",
            "total_discovered_files",
            "eligible_files",
            "processed_files",
            "parsed_files",
            "skipped_files",
            "failed_files",
            "new_files",
            "modified_files",
            "unchanged_reused_files",
            "deleted_files",
            "files_downloaded",
            "progress_percent",
            "error_message",
            "created_at",
            "started_at",
            "completed_at",
        ]


class RepositorySerializer(serializers.ModelSerializer):
    active_index = RepositoryIndexVersionSerializer(read_only=True)

    class Meta:
        model = Repository
        fields = [
            "id",
            "github_id",
            "owner",
            "name",
            "full_name",
            "default_branch",
            "is_private",
            "html_url",
            "last_indexed_commit",
            "indexing_status",
            "active_index",
            "updated_at",
        ]


class RepositoryFileListSerializer(serializers.ModelSerializer):
    symbol_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = RepositoryFile
        fields = [
            "id",
            "path",
            "extension",
            "language",
            "size_bytes",
            "line_count",
            "parse_status",
            "parse_error",
            "symbol_count",
        ]


class CodeSymbolSerializer(serializers.ModelSerializer):
    class Meta:
        model = CodeSymbol
        fields = [
            "id",
            "name",
            "qualified_name",
            "symbol_type",
            "start_line",
            "end_line",
            "parent",
            "signature",
            "metadata",
        ]


class RepositoryFileDetailSerializer(serializers.ModelSerializer):
    symbols = CodeSymbolSerializer(many=True, read_only=True)

    class Meta:
        model = RepositoryFile
        fields = [
            "id",
            "path",
            "extension",
            "language",
            "blob_sha",
            "size_bytes",
            "line_count",
            "parse_status",
            "parse_error",
            "ast_metadata",
            "symbols",
        ]
