# Database

| Model | Identity and relationships |
|---|---|
| Django User | Owns tokens, optional GitHub profile, memberships and created reviews |
| UserProfile | One-to-one user. GitHub ID, username, avatar and encrypted OAuth token. API serializers omit the credential |
| ApiToken | SHA-256 digest primary key, user and creation time. Authentication rejects inactive users and tokens older than 30 days |
| Organization | Name, unique slug and creation time |
| OrganizationMember | Unique organization/user pair, owner/admin/member role and join time |
| Review | Nullable organization and creator, source code or PR URL, language, summary, timestamp, status, `context_mode`, `commit_sha`, `index_version` FK, `context_metadata` JSON, and nullable JSON patch snapshot |
| Issue | Required review FK, optional file, line/end_line, symbol_name, severity, category, title, explanation fields, root_cause, potential_impact, original_source, proposed_replacement, fix_explanation, assumptions, supporting_evidence, validation_status/details, github_comment_id/status/error, confidence, feedback and developer `review_status` (`open`, `addressed`, `dismissed`, `needs_discussion`) |
| AIProviderKey | Sanitized Gemini credential metadata (`key_id`, `label`, `quota_group`, SHA-256 `key_fingerprint`, `is_active`, `health_status`, `cooldown_until`, `last_used_at`, `last_error_category`) — never stores raw secrets |
| AIUsageLog | Per-attempt Gemini SDK telemetry (`attempt_id`, `operation_id`, optional `provider_key`, `organization`, `user`, `review`, `issue` FKs, `request_type`, `model_name`, nullable token counts, `latency_ms`, `attempt_number`, `status`, sanitized `error_code`) |
| RepositoryHook | Unique normalized repository, organization, installer and remote hook ID |
| Repository | Workspace-scoped GitHub repository metadata, `last_indexed_commit`, `active_index` FK, and `indexing_status` |
| RepositoryIndexVersion | Commit-pinned index snapshot (`building`, `complete`, `partial`, `failed`) with file and symbol counts |
| RepositoryFile | Unique `(index_version, path)` file metadata, `blob_sha`, `content_hash`, `parse_status`, and `ast_metadata` (`imports`, `calls`) |
| CodeSymbol | Extracted Python `function`, `async_function`, `class`, `method`, `async_method` with `qualified_name`, line range, `parent` FK, and `signature` |
| CodeDependency | Directed edge `(source_file, target_file, import_name)` within one `index_version`, plus `source_line` and unambiguous `symbol_references` |
| IndexingJob | UUID-keyed durable indexing job with Celery lease, `attempts`, `available_at`, `publish_after`, and live progress counts |
| WebhookDelivery | Signed PR metadata snapshot, worker stage, delivery ID primary key, unique SHA-256 digest of the signed payload, status (`queued`, `running`, `completed`, `skipped`, `failed`, `needs_attention`, `legacy`), workspace/repository/PR routing, `installation_pk`, `installer_pk`, `review` OneToOne, `attempts`, `available_at`, `publish_after`, `lease` UUID, `comment_started`, `comment_id`, `last_error` and creation timestamp |

Deleting a review cascades to its findings. Deleting a creator sets Review.created_by to null. Organization deletion cascades to its reviews, memberships and installations. GitHub assets are external and require separate cleanup.

0001 creates reviews and issues. 0002 adds PR metadata and issue file paths. 0003 introduces identity, workspaces, tokens and nullable review ownership. 0004 adds provenance, snapshots, installation bindings and delivery receipts. It encrypts existing nonempty GitHub credentials and replaces stored bearer keys with their digests. It preserves user IDs, memberships and review contents. Legacy patch snapshots and provenance cannot be reconstructed from a mutable PR URL. 0005 adds asynchronous webhook job state, lease tracking, and the `delivery_due_idx` index on `(status, available_at)`. 0006 adds `Repository`, `RepositoryIndexVersion`, `RepositoryFile`, `CodeSymbol`, and `IndexingJob` for commit-pinned repository indexing and Python AST storage. 0007 adds `CodeDependency` and incremental indexing / dependency statistics on `RepositoryIndexVersion` and `IndexingJob`. 0008 adds `context_mode`, `commit_sha`, `index_version`, and `context_metadata` to `Review` and `is_branch_head` to `IndexingJob`. 0009 adds structured finding, evidence validation, before-and-after fix, and GitHub inline comment tracking fields to `Issue`.

Back up the database and retain its SECRET_KEY before applying 0004. The digest conversion is one-way. Restore a matched pre-migration backup to roll back. Changing SECRET_KEY requires re-encryption of GitHub credentials or new GitHub authorization. Do not guess workspace ownership for earlier unassigned rows.

## SQLite-to-PostgreSQL migration and rollback

1. Keep the original `backend/db.sqlite3` intact; `sqlite_transfer backup` opens it read-only (`?mode=ro`) and runs `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.
2. Create an encrypted backup containing the SQLite snapshot and matching `SECRET_KEY`:
   `python manage.py sqlite_transfer backup <archive.enc>` (passphrase >= 16 characters, scrypt + Fernet).
3. Apply Django migrations to a clean target PostgreSQL database (`python manage.py migrate --noinput`).
4. Rehearse first against a dedicated `rehearsal_*` database using `--confirm-target rehearsal_<name> --rehearsal`.
5. For production cutover (only after operator confirmation), run `python manage.py sqlite_transfer import <archive.enc> --confirm-target <db_name>`, which verifies `SECRET_KEY`, migrates an isolated copy of the snapshot, inserts all rows in a single transaction, resets PostgreSQL sequences, verifies row-by-row equality, and validates `unseal()` on all stored GitHub tokens.
6. To roll back, switch `DB_ENGINE=sqlite` with the preserved `backend/db.sqlite3` and matching `SECRET_KEY`.
