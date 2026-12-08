# Phase 0 decisions

| Decision | Reason and trade-off |
|---|---|
| Keep the React/Vite and Django/DRF monolith | Shared services remove divergent behavior without a second deployment unit |
| Deny unspecified public access; use membership-scoped object queries | Every data path needs an authenticated principal. Explicit invalid workspace selection fails closed |
| Give each demo login a fresh identity and require a development flag | Prevents a chosen display name from opening another user's workspace. Repeated logins create local demo records |
| Hash application bearer keys and encrypt GitHub tokens | Bearer verification needs only a digest. GitHub calls need recoverable credentials. Encryption depends on stable key management |
| Retain bounded PR patches | History and line highlights must refer to the reviewed version. Storage includes a copy of reviewed source |
| Use one workspace per managed repository | Webhook routing is explicit. Workspace sharing of a repository requires a future permission model |
| Persist a delivery claim before external processing | Retries can follow known pre-persistence failures. A worker crash or ambiguous remote comment needs reconciliation |
| Keep a small in-process analysis cache and bounded synchronous provider calls | Reduces sequential duplicate calls within a worker. Durable queues, shared caching and rate controls remain future operations work |
| Refresh lists on mount and focus | Removes idle four-second requests. External changes become visible on refocus, remount or dashboard refresh |
| Share one `gitbuddy-django:dev` image for `backend` and `worker` | Avoids duplicate Python dependency builds; `worker` runs Celery with embedded Beat (`--schedule=/tmp/gitbuddy-beat`) |
| Store webhook job state, leases and results in PostgreSQL (`CELERY_TASK_IGNORE_RESULT = True`) | Redis acts strictly as a volatile broker; Beat (`dispatch_due`) recovers missed publishes and expired worker leases from PostgreSQL |
| Persist `comment_started` before `post_pr_comment` and reconcile via HTML marker | Prevents blind duplicate GitHub comment creation after ambiguous timeouts; unconfirmed comments transition to `needs_attention` |
| Use `sqlite_transfer` with `scrypt` + Fernet archive and `--confirm-target` | Preserves the original SQLite file read-only, bundles `SECRET_KEY`, rehearses `0004`/`0005` on a temp copy, and verifies row equality and sequences |
| Build Phase 1 design system in plain CSS custom properties with `ThemeContext` | Avoids adding Tailwind or component libraries; supports `light`, `dark`, and `system` without FOUC |
| Keep findings inside the 3-panel Review workspace rather than a global Findings page | `/api/reviews/` omits nested `issues`; avoids unbounded client N+1 fetches until a dedicated backend endpoint exists |
| Parse Python with built-in `ast` and index non-Python files as text only | Avoids external parser dependencies and never executes repository code; `imports`/`calls` are stored as syntax facts for Phase 2B |
| Publish completed/partial `RepositoryIndexVersion` atomically via `Repository.active_index` | Prevents readers from seeing half-built indexes and preserves the previous usable index if a re-index fails |
| Resolve Python dependencies in Django ORM (`CodeDependency`) with in-memory BFS (depth 1–2) | Avoids a separate graph database; uses simple Python dicts, `deque`, and `visited` sets with `parser_version` invalidation for incremental reuse |
| Use deterministic rule-based structural RAG (`context_retrieval.py`) before Gemini integration | Keeps retrieval explainable, commit-consistent, and budget-bounded without embeddings or vector databases |
| Reschedule webhook delivery instead of blocking Celery worker during missing-commit indexing | Prevents worker deadlock; `is_branch_head=False` ensures PR commit indexes never overwrite a newer default-branch `active_index` |
| Gate GitHub inline PR comments behind `ENABLE_GITHUB_INLINE_COMMENTS=false` default and `source_verified` status | Prevents unvalidated AI findings or stale commits from posting inline comments; keeps summary comment intact |
| Separate developer `Issue.review_status` from AI `validation_status` | Allows developers to triage findings (`open`, `addressed`, `dismissed`, `needs_discussion`) without mutating evidence verification provenance |
| Serve commit-pinned indexed source via `GET /api/reviews/{id}/source/` instead of live branch reads | Keeps the Phase 4 unified Code Viewer (`Diff`, `Source`, `Suggested Fix`) consistent with the reviewed commit and workspace isolation |
| Run `benchmark_gitbuddy` in an ephemeral `setup_databases` sandbox by default with `--live-gemini` opt-in | Guarantees zero pollution of production or SQLite development data and avoids accidental paid Gemini calls during local benchmark runs |
| Reuse identical complete `RepositoryIndexVersion` (same repo, workspace, commit SHA, `parser_version`) unless `force_rebuild=True` | Eliminates redundant file/symbol cloning and dependency rebuilding on unchanged commits (Scenario C: `221.62 ms` -> `3.51 ms`, `8` DB queries) while leaving `index_version=None` on the no-op `IndexingJob` |
| Persist `RepositoryFile` and `CodeSymbol` via level-by-level `bulk_create` (`batch_size=500`) | Preserves self-referential `CodeSymbol.parent` FKs on both SQLite and PostgreSQL without per-row ORM inserts |
| Retain per-file `review_code()` calls in `analyze_patches()` | Multi-file prompt measurement showed shared context duplication (`2136` chars across 3 files), but live Gemini quality validation is blocked by invalid `GEMINI_API_KEY`; avoid unverified prompt changes |
| Coordinate multi-key Gemini Round Robin via Redis `INCR` and `quota_group` cooldowns in PostgreSQL/Redis | Shares rotation across Django and Celery workers while preventing 429 quota bypass across keys in the same Google project; stores only SHA-256 fingerprints in `AIProviderKey` |
| Remove `gemini-2.5-flash` fallback (`404` for new users) and set `GEMINI_REVIEW_TIMEOUT_MS=45000` | Avoids wasted 404 fallback attempts and resolves `gemini-3.5-flash` 504 timeouts observed at 20s without multiplying SDK/app/Celery retries |
| Propagate one `operation_id` across all per-file calls in `analyze_patches()` and restrict `/api/ai/usage/credentials/` to `is_staff`/`is_superuser` | Accurately distinguishes 1 logical multi-file PR review from N actual API attempts, and prevents ordinary workspace owners from viewing global credential health |
