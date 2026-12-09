# GitBuddy project brain

GitBuddy gives developers a first-pass review of a snippet or selected GitHub PR patches. Phase 0 stabilizes the React and Django application. The next product phase aims to attach repository evidence to findings.

| Start here | Responsibility |
|---|---|
| frontend/src/App.jsx, context/AuthContext.jsx and context/ThemeContext.jsx | Sidebar/topbar shell, login, workspace selection, light/dark/system theme and workspace-local lifetime |
| frontend/src/styles.css and components/ui.jsx | CSS custom property design tokens and reusable UI primitives |
| frontend/src/pages and components | Landing, Overview (`DashboardPage.jsx` with Today's AI Usage), Repositories, 3-panel Reviews, AI Usage (`AIUsagePage.jsx`), History and Settings; CodePanel, DiffViewer, IssueCard, AIChatDrawer and OrgSwitcher |
| frontend/src/api.js | JSON client, bearer and workspace headers, cookie transport and session expiry |
| backend/config, health.py, celery.py and reviews/urls.py | Runtime settings, readiness probe, Celery app, middleware and API/portal routes |
| backend/reviews/auth.py, views.py and tasks.py | Token resolution, membership checks, HTTP contracts (`review_source`, `issue_status`, finding-aware `issue_ai_chat`), OAuth, signed deliveries and async webhook worker |
| backend/reviews/services/review.py and evidence_validation.py | Shared source/patch analysis, Structural RAG integration, deterministic evidence validation, short-lived cache and atomic writes |
| backend/reviews/services/gemini.py, api_key_manager.py, ai_usage.py and github.py | Centralized Gemini SDK execution (`execute_gemini_generation`), health-aware Redis Round Robin credential rotation, quota-group cooldowns, `AIUsageLog` tracking, Phase 6B ORM aggregates, PR filtering and comment formatting |
| backend/reviews/services/file_filter.py, python_ast.py, dependencies.py, indexing.py and context_retrieval.py | Path/size/secret filtering, built-in ast Python parser, batched import/symbol dependency resolution + BFS traversal, identical-commit index reuse + bulk ORM indexing and structural RAG retrieval |
| backend/reviews/models.py, migrations, serializers.py and management/commands/sqlite_transfer.py | PostgreSQL/SQLite/MySQL schema (incl. Repository, RepositoryIndexVersion, RepositoryFile, CodeSymbol, CodeDependency, IndexingJob), public representations and encrypted SQLite-to-PostgreSQL transfer |
| compose.yaml, .env.example, backend/Dockerfile, frontend/Dockerfile | Containerized 5-service Docker Compose stack (frontend, backend, db, redis, worker) |
| backend/reviews/evaluation and management/commands/benchmark_gitbuddy.py | Phase 5A controlled evaluation dataset (`TC01`-`TC10`), accuracy/retrieval metrics, incremental indexing & prompt benchmarks |

GitHub OAuth or local demo login issues a bearer token. The browser stores the token and selected workspace in localStorage. Portal requests use a signed HttpOnly cookie linked to the same revocable token. The API checks current membership. GitHub API calls and repository webhook installations use the authenticated user's encrypted OAuth token (`UserProfile.github_token`) or the OAuth-installed `RepositoryHook` identity—no global `.env` `GITHUB_TOKEN` operator fallback is used.

Review requests validate input, call Gemini or local checks, validate findings and save one review with its findings. Webhooks verify the signature, identify the installation, persist a `WebhookDelivery` job (`status="queued"`), return `202`, and dispatch `process_delivery` via `transaction.on_commit` (with Celery Beat `dispatch_due` recovery). New PR reviews keep their patch snapshot. Review status, confidence and coverage each describe different things.

Automatic PR deliveries retain a signed PR snapshot and processing stage (migration 0012). The worker checks the event revision against GitHub, waits up to three minutes from receipt for commit-specific indexing, and links per-file attempts to one delivery operation. Repositories exposes PRs, revisions and publication outcomes. See [automatic PR review verification](docs/AUTOMATIC_PR_REVIEW_VERIFICATION.md) for the live test status.

Installed hooks can opt one base branch into the GitHub commit status `GitBuddy Review` (migration 0013). Beat publishes queued and terminal outcomes independently of analysis and comment publication. See [merge requirements](docs/ARCHITECTURE.md#required-pr-review-status).

The repository index badge follows the default-branch build and its published index. PR-specific builds report progress on their own jobs. Migration 0014 repairs stale building badges for finished indexes.

## Verification

From backend with its virtual environment active, run `python manage.py test reviews`, `python manage.py check` and `python manage.py makemigrations --check --dry-run`. In Docker, run `docker compose up -d --build` and `docker compose exec -T backend python manage.py test reviews`. From frontend run `npm test`, `npm run build`, then `python tests/browser-smoke.py` with Chrome installed or CHROME_BIN configured. Tests use mocked providers. Apply migrations before starting the updated application. See README.md for setup.

## Constraints and next work

Keep review logic shared between the portal, manual API and webhook paths. Preserve the JSON contracts and limit stored or transmitted content to the selected input. Existing reviews can lack provenance and patches. Synchronous provider latency, limited patch coverage, key rotation, crash recovery for deliveries and browser token storage remain operational constraints.

Consult [architecture](docs/ARCHITECTURE.md), [feature status and roadmap](docs/FEATURES.md), [AI pipeline](docs/AI_PIPELINE.md), [API reference](docs/API_REFERENCE.md), [database](docs/DATABASE.md), [decisions](docs/DECISIONS.md), the [Phase 0 implementation report](docs/PHASE_0_REPORT.md), the [Phase 0.1 implementation report](docs/PHASE_0_1_REPORT.md), the [Phase 1 implementation report](docs/PHASE_1_REPORT.md), the [Phase 2A implementation report](docs/PHASE_2A_REPORT.md), the [Phase 2B implementation report](docs/PHASE_2B_REPORT.md), the [Phase 2C implementation report](docs/PHASE_2C_REPORT.md), the [Phase 3A implementation report](docs/PHASE_3A_REPORT.md), the [Phase 3B implementation report](docs/PHASE_3B_REPORT.md), the [Phase 4 implementation report](docs/PHASE_4_REPORT.md), the [Phase 5A evaluation report](docs/PHASE_5A_REPORT.md), the [Phase 5B optimization and stabilization report](docs/PHASE_5B_REPORT.md), the [Phase 6A API key management and AI reliability report](docs/PHASE_6A_REPORT.md) and the [Phase 6B AI usage dashboard report](docs/PHASE_6B_REPORT.md). README.md owns local and Docker setup. PROJECT_DOCUMENTATION.md is a pre-stabilization workspace guide and predates these contracts.

The guest landing page offers GitHub account selection, an interactive browser-run shipping-rule example and a separate local demo workspace. OAuth uses signed browser state and an S256 PKCE verifier, with the configured frontend callback repeated during token exchange.
