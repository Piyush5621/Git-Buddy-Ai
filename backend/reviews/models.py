import hashlib
import secrets
import uuid
from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Organization(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ["created_at"]


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    github_id = models.CharField(max_length=50, blank=True, default="")
    github_username = models.CharField(max_length=100, blank=True, default="")
    avatar_url = models.URLField(max_length=500, blank=True, default="")
    github_token = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} ({self.github_username or 'Local'})"

class OrganizationMember(models.Model):
    ROLE_OWNER = "owner"
    ROLE_ADMIN = "admin"
    ROLE_MEMBER = "member"

    ROLE_CHOICES = [
        (ROLE_OWNER, "Owner"),
        (ROLE_ADMIN, "Admin"),
        (ROLE_MEMBER, "Member"),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="members"
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="org_memberships"
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_MEMBER)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("organization", "user")

    def __str__(self):
        return f"{self.user.username} in {self.organization.name} ({self.role})"


class ApiToken(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="auth_tokens"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def generate_token(cls, user):
        token_key = secrets.token_hex(32)
        cls.objects.create(key=hashlib.sha256(token_key.encode()).hexdigest(), user=user)
        return token_key

    def __str__(self):
        return f"Token for {self.user.username}"


class Review(models.Model):
    SOURCE_CODE = "code"
    SOURCE_PR = "pr"

    organization = models.ForeignKey(
        Organization,
        related_name="reviews",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        User,
        related_name="reviews",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=12, default="unknown")
    patches = models.JSONField(null=True, blank=True)
    code = models.TextField(blank=True)
    language = models.CharField(max_length=30, blank=True)
    summary = models.TextField(blank=True)
    source = models.CharField(max_length=4, default=SOURCE_CODE)
    pr_url = models.URLField(blank=True, default="")
    context_mode = models.CharField(max_length=20, default="standalone")
    commit_sha = models.CharField(max_length=64, blank=True, default="")
    index_version = models.ForeignKey(
        "RepositoryIndexVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviews",
    )
    context_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Issue(models.Model):
    review = models.ForeignKey(
        Review,
        related_name="issues",
        on_delete=models.CASCADE,
    )
    file = models.CharField(max_length=255, blank=True, default="")
    line = models.IntegerField(null=True, blank=True)
    severity = models.CharField(max_length=10)
    category = models.CharField(max_length=50)
    problem = models.TextField()
    why_it_matters = models.TextField()
    suggested_fix = models.TextField()
    confidence = models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    feedback = models.CharField(max_length=4, blank=True, default="")
    title = models.CharField(max_length=255, blank=True, default="")
    end_line = models.IntegerField(null=True, blank=True)
    symbol_name = models.CharField(max_length=255, blank=True, default="")
    root_cause = models.TextField(blank=True, default="")
    potential_impact = models.TextField(blank=True, default="")
    original_source = models.TextField(blank=True, default="")
    proposed_replacement = models.TextField(blank=True, default="")
    fix_explanation = models.TextField(blank=True, default="")
    assumptions = models.TextField(blank=True, default="")
    supporting_evidence = models.JSONField(default=list, blank=True)
    validation_status = models.CharField(max_length=24, default="not_applicable")
    validation_details = models.JSONField(default=dict, blank=True)
    github_comment_id = models.BigIntegerField(null=True, blank=True)
    github_comment_status = models.CharField(max_length=24, blank=True, default="")
    github_comment_error = models.CharField(max_length=255, blank=True, default="")

    REVIEW_OPEN = "open"
    REVIEW_ADDRESSED = "addressed"
    REVIEW_DISMISSED = "dismissed"
    REVIEW_NEEDS_DISCUSSION = "needs_discussion"
    REVIEW_STATUS_CHOICES = [
        (REVIEW_OPEN, "Open"),
        (REVIEW_ADDRESSED, "Addressed"),
        (REVIEW_DISMISSED, "Dismissed"),
        (REVIEW_NEEDS_DISCUSSION, "Needs discussion"),
    ]
    review_status = models.CharField(
        max_length=20, choices=REVIEW_STATUS_CHOICES, default=REVIEW_OPEN
    )

class RepositoryHook(models.Model):
    required_review_branch = models.CharField(max_length=255, blank=True)
    repository = models.CharField(max_length=255, unique=True)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    installer = models.ForeignKey(User, on_delete=models.CASCADE)
    hook_id = models.BigIntegerField(null=True)


class WebhookDelivery(models.Model):
    merge_status = models.CharField(max_length=16, blank=True, db_index=True)
    pr_metadata = models.JSONField(default=dict, blank=True)
    stage = models.CharField(max_length=32, blank=True)
    # Old receipts lack routing information and must never be replayed.
    status = models.CharField(max_length=20, default="legacy")
    organization = models.ForeignKey(Organization, null=True, on_delete=models.CASCADE)
    repository = models.CharField(max_length=255, blank=True)
    pull_number = models.PositiveIntegerField(null=True)
    installation_pk = models.BigIntegerField(null=True)
    installer_pk = models.BigIntegerField(null=True)
    review = models.OneToOneField(Review, null=True, on_delete=models.PROTECT)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(null=True)
    publish_after = models.DateTimeField(null=True)
    lease = models.UUIDField(null=True)
    comment_started = models.BooleanField(default=False)
    comment_id = models.BigIntegerField(null=True)
    last_error = models.CharField(max_length=80, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "available_at"], name="delivery_due_idx")]

    delivery_id = models.CharField(max_length=100, primary_key=True)
    payload_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Repository(models.Model):
    STATUS_IDLE = "idle"
    STATUS_QUEUED = "queued"
    STATUS_BUILDING = "building"
    STATUS_COMPLETE = "complete"
    STATUS_PARTIAL = "partial"
    STATUS_FAILED = "failed"

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="repositories"
    )
    github_id = models.BigIntegerField()
    owner = models.CharField(max_length=100)
    name = models.CharField(max_length=150)
    full_name = models.CharField(max_length=255)
    default_branch = models.CharField(max_length=100, default="main")
    is_private = models.BooleanField(default=False)
    html_url = models.URLField(max_length=500, blank=True, default="")
    last_indexed_commit = models.CharField(max_length=64, blank=True, default="")
    active_index = models.ForeignKey(
        "RepositoryIndexVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    indexing_status = models.CharField(max_length=20, default=STATUS_IDLE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "github_id"], name="uniq_org_repo_github_id"
            ),
            models.UniqueConstraint(
                fields=["organization", "full_name"], name="uniq_org_repo_full_name"
            ),
        ]
        ordering = ["full_name"]

    def __str__(self):
        return f"{self.full_name} ({self.organization_id})"


class RepositoryIndexVersion(models.Model):
    STATUS_BUILDING = "building"
    STATUS_COMPLETE = "complete"
    STATUS_PARTIAL = "partial"
    STATUS_FAILED = "failed"

    repository = models.ForeignKey(
        Repository, on_delete=models.CASCADE, related_name="index_versions"
    )
    commit_sha = models.CharField(max_length=64)
    branch = models.CharField(max_length=100, default="main")
    status = models.CharField(max_length=20, default=STATUS_BUILDING)
    tree_truncated = models.BooleanField(default=False)
    total_discovered_files = models.PositiveIntegerField(default=0)
    eligible_files = models.PositiveIntegerField(default=0)
    parsed_python_files = models.PositiveIntegerField(default=0)
    text_indexed_files = models.PositiveIntegerField(default=0)
    skipped_files = models.PositiveIntegerField(default=0)
    failed_files = models.PositiveIntegerField(default=0)
    total_source_bytes = models.PositiveIntegerField(default=0)
    function_count = models.PositiveIntegerField(default=0)
    class_count = models.PositiveIntegerField(default=0)
    new_files = models.PositiveIntegerField(default=0)
    modified_files = models.PositiveIntegerField(default=0)
    unchanged_reused_files = models.PositiveIntegerField(default=0)
    deleted_files = models.PositiveIntegerField(default=0)
    files_downloaded = models.PositiveIntegerField(default=0)
    resolved_dependencies = models.PositiveIntegerField(default=0)
    unresolved_imports = models.PositiveIntegerField(default=0)
    parser_version = models.CharField(max_length=16, default="2b")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["repository", "status"], name="repo_idx_status_idx"),
        ]


class RepositoryFile(models.Model):
    PARSE_PARSED = "parsed"
    PARSE_TEXT_ONLY = "text_only"
    PARSE_SKIPPED = "skipped"
    PARSE_ERROR = "error"

    index_version = models.ForeignKey(
        RepositoryIndexVersion, on_delete=models.CASCADE, related_name="files"
    )
    path = models.CharField(max_length=500)
    extension = models.CharField(max_length=32, blank=True, default="")
    language = models.CharField(max_length=40, blank=True, default="")
    blob_sha = models.CharField(max_length=64, blank=True, default="")
    content_hash = models.CharField(max_length=64, blank=True, default="")
    size_bytes = models.PositiveIntegerField(default=0)
    line_count = models.PositiveIntegerField(default=0)
    content = models.TextField(blank=True, default="")
    parse_status = models.CharField(max_length=20)
    parse_error = models.CharField(max_length=255, blank=True, default="")
    ast_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["index_version", "path"], name="uniq_index_file_path"
            ),
        ]
        indexes = [
            models.Index(fields=["index_version", "parse_status"], name="repo_file_status_idx"),
            models.Index(fields=["index_version", "language"], name="repo_file_lang_idx"),
        ]
        ordering = ["path"]


class CodeSymbol(models.Model):
    TYPE_FUNCTION = "function"
    TYPE_ASYNC_FUNCTION = "async_function"
    TYPE_CLASS = "class"
    TYPE_METHOD = "method"
    TYPE_ASYNC_METHOD = "async_method"

    file = models.ForeignKey(
        RepositoryFile, on_delete=models.CASCADE, related_name="symbols"
    )
    name = models.CharField(max_length=255)
    qualified_name = models.CharField(max_length=512)
    symbol_type = models.CharField(max_length=20)
    start_line = models.PositiveIntegerField()
    end_line = models.PositiveIntegerField()
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="children"
    )
    signature = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["start_line", "id"]
        indexes = [
            models.Index(fields=["file", "symbol_type"], name="code_sym_type_idx"),
            models.Index(fields=["qualified_name"], name="code_sym_qname_idx"),
        ]


class IndexingJob(models.Model):
    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_PARTIAL = "partial"
    STATUS_FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    repository = models.ForeignKey(
        Repository, on_delete=models.CASCADE, related_name="indexing_jobs"
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="indexing_jobs"
    )
    requested_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="indexing_jobs"
    )
    index_version = models.OneToOneField(
        RepositoryIndexVersion, null=True, blank=True, on_delete=models.SET_NULL
    )
    target_commit = models.CharField(max_length=64, blank=True, default="")
    is_branch_head = models.BooleanField(default=True)
    status = models.CharField(max_length=20, default=STATUS_QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(null=True, blank=True)
    publish_after = models.DateTimeField(null=True, blank=True)
    lease = models.UUIDField(null=True, blank=True)
    total_discovered_files = models.PositiveIntegerField(default=0)
    eligible_files = models.PositiveIntegerField(default=0)
    processed_files = models.PositiveIntegerField(default=0)
    parsed_files = models.PositiveIntegerField(default=0)
    skipped_files = models.PositiveIntegerField(default=0)
    failed_files = models.PositiveIntegerField(default=0)
    new_files = models.PositiveIntegerField(default=0)
    modified_files = models.PositiveIntegerField(default=0)
    unchanged_reused_files = models.PositiveIntegerField(default=0)
    deleted_files = models.PositiveIntegerField(default=0)
    files_downloaded = models.PositiveIntegerField(default=0)
    progress_percent = models.PositiveSmallIntegerField(default=0)
    error_message = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "available_at"], name="indexing_due_idx"),
        ]


class CodeDependency(models.Model):
    index_version = models.ForeignKey(
        RepositoryIndexVersion, on_delete=models.CASCADE, related_name="dependencies"
    )
    source_file = models.ForeignKey(
        RepositoryFile, on_delete=models.CASCADE, related_name="outgoing_dependencies"
    )
    target_file = models.ForeignKey(
        RepositoryFile, on_delete=models.CASCADE, related_name="incoming_dependencies"
    )
    import_name = models.CharField(max_length=255)
    source_line = models.PositiveIntegerField(default=1)
    symbol_references = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_file", "target_file", "import_name"],
                name="uniq_code_dependency",
            ),
        ]
        indexes = [
            models.Index(fields=["index_version", "source_file"], name="dep_idx_src_idx"),
            models.Index(fields=["index_version", "target_file"], name="dep_idx_tgt_idx"),
        ]
        ordering = ["source_line", "id"]


class AIProviderKey(models.Model):
    HEALTH_AVAILABLE = "available"
    HEALTH_COOLDOWN = "cooldown"
    HEALTH_INVALID = "invalid"
    HEALTH_DISABLED = "disabled"
    HEALTH_UNKNOWN = "unknown"

    HEALTH_CHOICES = [
        (HEALTH_AVAILABLE, "Available"),
        (HEALTH_COOLDOWN, "Cooldown"),
        (HEALTH_INVALID, "Invalid"),
        (HEALTH_DISABLED, "Disabled"),
        (HEALTH_UNKNOWN, "Unknown"),
    ]

    key_id = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=120, default="Primary")
    quota_group = models.CharField(max_length=120, default="default", db_index=True)
    key_fingerprint = models.CharField(max_length=64, blank=True, default="")
    is_active = models.BooleanField(default=True)
    health_status = models.CharField(max_length=20, choices=HEALTH_CHOICES, default=HEALTH_UNKNOWN)
    cooldown_until = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_error_category = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key_id"]


class AIUsageLog(models.Model):
    TYPE_STANDALONE_REVIEW = "standalone_review"
    TYPE_DIFF_ONLY_REVIEW = "diff_only_review"
    TYPE_REPOSITORY_AWARE_REVIEW = "repository_aware_review"
    TYPE_AI_CHAT = "ai_chat"
    TYPE_BENCHMARK = "benchmark"
    TYPE_DIAGNOSTIC = "diagnostic"

    STATUS_SUCCESS = "success"
    STATUS_RATE_LIMITED = "rate_limited"
    STATUS_AUTH_FAILED = "auth_failed"
    STATUS_PERMISSION_DENIED = "permission_denied"
    STATUS_MODEL_UNAVAILABLE = "model_unavailable"
    STATUS_TRANSIENT_ERROR = "transient_error"
    STATUS_TIMEOUT = "timeout"
    STATUS_INVALID_RESPONSE = "invalid_response"
    STATUS_UNAVAILABLE = "unavailable"
    STATUS_INTERRUPTED = "interrupted"

    attempt_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    operation_id = models.UUIDField(db_index=True)
    provider_key = models.ForeignKey(
        AIProviderKey, null=True, blank=True, on_delete=models.SET_NULL, related_name="usage_logs"
    )
    organization = models.ForeignKey(
        Organization, null=True, blank=True, on_delete=models.CASCADE, related_name="ai_usage_logs"
    )
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_usage_logs"
    )
    review = models.ForeignKey(
        Review, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_usage_logs"
    )
    issue = models.ForeignKey(
        Issue, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_usage_logs"
    )
    request_type = models.CharField(max_length=40, db_index=True)
    model_name = models.CharField(max_length=80, db_index=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    thinking_tokens = models.PositiveIntegerField(null=True, blank=True)
    cached_tokens = models.PositiveIntegerField(null=True, blank=True)
    total_tokens = models.PositiveIntegerField(null=True, blank=True)
    latency_ms = models.FloatField(null=True, blank=True)
    attempt_number = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=32, db_index=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["organization", "created_at"], name="ai_usage_org_dt_idx"),
            models.Index(fields=["request_type", "created_at"], name="ai_usage_type_dt_idx"),
            models.Index(fields=["provider_key", "created_at"], name="ai_usage_key_dt_idx"),
        ]
