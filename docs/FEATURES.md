# Feature inventory

| State | Capability | Implementation or limitation |
|---|---|---|
| Implemented | GitHub login, isolated demo sessions, workspace creation and switching | AuthContext, auth.py and views.py |
| Implemented | Snippet review and CSRF-protected HTML audit | ReviewListCreateView and server_portal_view share review_source |
| Implemented | PR review, saved history and diff inspector | PRReviewView and review_patches persist selected patches. Earlier PRs lack snapshots |
| Implemented | Dashboard, issue votes and contextual chat | Organization-scoped queries. Chat history lives in the open drawer |
| Implemented | Repository discovery and webhook management | OAuth identity supplies accessible repositories. Installation status follows local bindings |
| Implemented | Phase 4 Advanced Review Workspace: directory-grouped file navigator, unified Diff/Source/Suggested Fix viewer, cross-file evidence navigation, finding search/filters/sort, developer review status & completion progress, finding-aware AI chat and mobile panel switcher | `ReviewPage.jsx`, `CodePanel.jsx`, `DiffViewer.jsx`, `IssueCard.jsx`, `AIChatDrawer.jsx`, `views.py` |
| Implemented | Phase 6A Centralized API Key Management & AI Usage Tracking: multi-credential Redis Round Robin, quota-group cooldowns, `AIProviderKey`/`AIUsageLog` persistence, and Phase 6B ORM aggregates | `api_key_manager.py`, `gemini.py`, `ai_usage.py`, `models.py` |
| Implemented | Phase 6B AI Usage & Monitoring Dashboard: workspace-scoped usage summary, paginated activity, admin-only credential telemetry, `AIUsagePage.jsx`, and `DashboardPage.jsx` summary | `AIUsagePage.jsx`, `DashboardPage.jsx`, `App.jsx`, `views.py`, `ai_usage.py` |
| Implemented | Repository indexing, Python AST extraction, dependency graph & incremental re-indexing | `file_filter.py`, `python_ast.py`, `dependencies.py`, `indexing.py`, `CodeDependency`, BFS depth 1–2 traversal, and Index Explorer in `RepositoriesPage.jsx` |
| Implemented | Structural RAG context retrieval & preview | `context_retrieval.py` and `POST /api/repos/{owner}/{repo}/context/preview/` (priorities 1–5, commit check, budget limits, Context Preview UI) |
| Implemented | Core RAG integration (Augmentation + Generation) | `review.py`, `gemini.py`, `tasks.py`, and `ReviewPage.jsx` support `repository_aware`, `diff_only`, and `standalone` modes with commit-pinned lookup, non-blocking webhook indexing, and immutable `context_metadata` |
| Implemented | Evidence validation, before/after suggestions & gated inline PR comments | `evidence_validation.py`, `IssueCard.jsx`, and `tasks.py` (`ENABLE_GITHUB_INLINE_COMMENTS`, disabled by default) |
| Deferred | Dedicated global Findings explorer page | `/api/reviews/` omits nested `issues`; findings remain inside the Review workspace until a paginated findings API is added |
| Partial | Automated PR review | Signed supported events produce a review and attempt an issue comment. Crash recovery and comment reconciliation require operator attention |
| Partial | Degraded review | Local rules cover three narrow patterns. A review can be partial because coverage was capped or findings failed validation |
| Retired | Anonymous shared workspace and unsigned webhook processing | Replaced with explicit membership and signed routing |

## Confirmed future direction

The repository intelligence engine will index repositories incrementally, extract functions and classes with ASTs, map dependencies and references, retrieve code context and support semantic retrieval where beneficial. Gemini reviews will use that repository context.

Evidence-driven findings will include exact paths and line ranges, relevant code, root cause, cross-file evidence, potential business impact, concrete fixes, before-and-after comparisons, fix verification status and inline GitHub review comments.

Phase 4 completes the synchronized three-panel developer review workspace (file navigator, unified diff/source/suggested-fix viewer, cross-file evidence navigation, finding filters/status tracking, and finding-aware AI chat) using the existing React + Django + PostgreSQL + Celery stack.
