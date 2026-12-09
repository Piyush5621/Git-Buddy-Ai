# HTTP API

Paths below are relative to /api/. JSON write requests take an object. Authenticated requests send Authorization with Bearer followed by the application token. X-Organization-Id selects a current membership, with org_id as a query alternative. Invalid credentials yield 401, denied membership yields 403 and an inaccessible review or finding yields 404. Errors can carry error or DRF detail.

| Method and path | Access and request | Successful response |
|---|---|---|
| GET auth/github/url/ | Public, allow cookies | url and client_id_configured. The redirect includes signed state |
| POST auth/github/callback/ | Public, same browser cookie, code and state | token, user, organizations, active_organization |
| POST auth/demo-login/ | Debug plus ENABLE_DEMO_LOGIN=true, optional username | Same login structure, fresh identity |
| GET auth/me/ | Bearer | authenticated, user, organizations, active_organization |
| POST auth/logout/ | Bearer | 204, current token revoked |
| GET organizations/ | Bearer | Array of memberships' organizations with id, name, slug, created_at, role and member_count |
| POST organizations/ | Bearer, name | 201, organization and owner role |
| GET stats/ | Workspace member | Review/issue totals, severity counts, category counts, health_score, recent_reviews, model and integration metadata |
| GET reviews/ | Workspace member | Newest-first summaries with issue_count and status |
| POST reviews/ | Workspace member, code and language | 201, full review and issues |
| POST reviews/from-pr/ | Workspace member, pr_url | 201, PR review with filename-to-patch map |
| GET reviews/{id}/ | Member of selected review workspace | Full review including code, language, source, pr_url, summary, status, timestamps, organization, issues and patches |
| GET reviews/{id}/source/?file=... | Member of selected review workspace (GitHub token required if repo is private) | Commit-pinned indexed source file (`file`, `commit_sha`, `complete`, `start_line`, `end_line`, `source`) |
| POST issues/{id}/feedback/ | Workspace member, feedback equal to up or down | Updated issue |
| POST issues/{id}/status/ | Workspace member, `review_status` in `open`, `addressed`, `dismissed`, `needs_discussion` | Updated issue (does not alter `validation_status`) |
| POST issues/{id}/chat/ | Workspace member, question and optional history of role/content objects | response text (backend enriches prompt with finding root cause, impact, evidence, commit SHA, validation status and context warnings) |
| GET repos/ | Workspace member with GitHub credential | repositories (including `indexing_status` and `last_indexed_commit`), webhook_url, total_count. Up to 100 accessible repositories |
| POST repos/webhook/toggle/ | Workspace owner/admin with GitHub permissions, owner, repo, boolean enable | status, plus webhook_id and webhook_url when enabled. Server selects the managed hook |
| POST repos/{owner}/{repo}/index/ | Workspace member with GitHub access | 202 with `repository` and `job` (`200` with `already_active: true` if queued/running) |
| GET repos/{owner}/{repo}/index/status/ | Workspace member (GitHub token required if private) | `repository` (with `active_index`) and `latest_job` |
| GET repos/{owner}/{repo}/files/ | Workspace member (GitHub token required if private), `search`, `language`, `parse_status`, `limit`, `offset` | Paginated `files` from `active_index` omitting source text |
| GET repos/{owner}/{repo}/files/{file_id}/symbols/ | Workspace member (GitHub token required if private), optional `depth` (`1` or `2`) | File metadata, `ast_metadata` (`imports`, `calls`), `symbols`, `dependencies`, `used_by`, and BFS `related_files` |
| POST repos/{owner}/{repo}/context/preview/ | Workspace member (GitHub token required if private), `file_id`+line range or `changed_files`, optional `commit_sha`, `max_depth` | Prioritized, budget-bounded structural RAG context package (`status`, `commit_sha`, `context`, `statistics`) without calling Gemini |
| GET indexing-jobs/{job_id}/ | Workspace member (GitHub token required if repo is private) | `IndexingJob` progress, counts, and status |
| GET ai/usage/ | Workspace member (`period=today\|7d\|30d\|custom` with `start`/`end` YYYY-MM-DD, max 90 days) | Logical operations, API attempts, token totals, latency, `by_date`, `by_request_type`, `by_model`, `cost_estimate` |
| GET ai/usage/activity/ | Workspace member (`period`, `request_type`, `status`, `model`, `limit`, `offset`) | Paginated sanitized `AIUsageLog` activity items (no prompts, source, or raw errors) |
| GET ai/usage/credentials/ | Platform administrator (`is_staff` / `is_superuser`) only | Read-only credential health metadata + per-key usage aggregates (no raw secrets or fingerprints) |
| GET repos/{owner}/{repo}/pulls/ | Workspace member with an installed repository hook | Latest 100 delivery revisions, processing stages, review IDs and publication outcomes. Optional github=1 also reads the 50 most recently updated PRs using the current user OAuth token |
| POST webhooks/github/ | Signed raw body and X-GitHub-Event. PR actions also require X-GitHub-Delivery | 200 pong, ignored or duplicate. Accepted PR events return 202 with status and delivery_id |

An issue includes id, file, line, end_line, symbol_name, title, severity, category, problem, why_it_matters, root_cause, potential_impact, original_source, proposed_replacement, suggested_fix, fix_explanation, assumptions, supporting_evidence, validation_status, validation_details, github_comment_id, github_comment_status, github_comment_error, confidence, feedback and review_status. Review lists omit source text and patch payloads. Older records expose unknown provenance and nullable patches. Chat roles are user and model.

GitHub webhook aliases include /webhooks/github/ at the server root and slashless webhook variants. GET and POST / or /portal/ render the quick-audit form using the login cookie. Supply org_id in the portal URL to select a membership. POST requires CSRF and form values code and language.
