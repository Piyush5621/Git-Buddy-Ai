# GitBuddy AI

**GitBuddy AI** is a repository-aware AI code review platform built with Django, Django REST Framework, PostgreSQL, Redis, Celery, and React. It indexes Python repositories using Python's built-in `ast` module, builds a cross-file dependency graph, retrieves relevant context via Structural RAG, validates AI findings deterministically against supplied source/diff evidence, and presents everything in a synchronized three-panel developer review workspace.

---

## Problem Statement & Solution

- **Problem**: Diff-only AI code reviews miss cross-file bugs (mismatched function signatures, missing authorization helpers, unguarded inventory/transaction semantics), hallucinate unverified line references, and waste bandwidth re-downloading unchanged repository files.
- **Solution**: GitBuddy indexes repository commits incrementally, resolves Python import/call dependencies in PostgreSQL, retrieves depth-bounded context via BFS (`retrieve_repository_context()`), validates Gemini findings against exact supplied lines (`validate_finding_evidence()`), and surfaces root cause, impact, cross-file evidence, and fix suggestions in a three-panel React workspace.

See [BRAIN.md](BRAIN.md) for the source map, contracts, and verification commands.

## Main Features & Architecture

- **System Architecture**: React 18 + Vite SPA (`frontend/`) talking to a Django 5 / DRF API (`backend/`), backed by PostgreSQL (primary database), Redis + Celery worker/Beat (async webhook & indexing jobs), and `gemini-3.5-flash` (configured Gemini model with heuristic fallback).
- **Repository Indexing & Dependency Graph**: Path/size/secret filtering (`file_filter.py`), built-in `ast` Python parsing (`python_ast.py`), cross-file import/call resolution + BFS (`dependencies.py`), identical-commit complete index reuse, and level-by-level `bulk_create` ORM persistence (`indexing.py`).
- **Structural RAG & Evidence Validation**: Commit-pinned context retrieval (`context_retrieval.py`), structured Gemini findings (`gemini.py`), deterministic verification (`source_verified`, `diff_verified`, `partially_supported`, `unsupported`, `not_applicable`), and opt-in GitHub inline PR comments (`ENABLE_GITHUB_INLINE_COMMENTS=false` by default).
- **Developer Workspace**: Directory-grouped file navigator + repository context files, unified `Diff` / `Source` / `Suggested Fix` code panel, cross-file evidence jumping, finding search/filters/sort, developer resolution status (`open`, `addressed`, `dismissed`, `needs_discussion`), and finding-aware AI chat.
- **Technology Stack**: Python 3.11+, Django 5, Django REST Framework, PostgreSQL, Redis, Celery, React 18, Vite, plain CSS custom properties (`light` / `dark` / `system` themes). No external vector DB or ML framework dependencies.

---

## Prerequisites

- **Python**: 3.11 or newer
- **Node.js**: 18 or newer
- **Gemini API Key**: from [Google AI Studio](https://aistudio.google.com/)
- **GitHub credentials**: OAuth for private interactive access, or a repository-specific server token for an operator-managed webhook.

---

## Docker Setup (Recommended)

- **Docker Engine / Docker Desktop** with Compose v2+

1. Copy the root environment template and set `POSTGRES_PASSWORD`:
   ```bash
   cp .env.example .env
   ```
2. Copy `backend/.env.example` to `backend/.env` if not already present, and configure `SECRET_KEY`, `GEMINI_API_KEY`, and any GitHub OAuth/webhook variables.
3. Build and start all five services (`frontend`, `backend`, `db`, `redis`, `worker`):
   ```bash
   docker compose up --build
   ```
4. Open **http://localhost:5173** in your browser. The backend readiness endpoint is at `http://localhost:8000/health/ready/`.

| Service | Image / Build | Internal Address | Host Port |
|---|---|---|---|
| `frontend` | `./frontend` (`node:22.15.0-alpine3.21`) | `frontend:5173` | `127.0.0.1:5173` |
| `backend` | `./backend` (`gitbuddy-django:dev`) | `backend:8000` | `127.0.0.1:8000` |
| `worker` | `gitbuddy-django:dev` (Celery + Beat) | — | None |
| `db` | `postgres:17.6-alpine` | `db:5432` | None (internal only) |
| `redis` | `redis:7.4.5-alpine` | `redis:6379` | None (internal only) |

Useful Docker commands:
- Stop services (preserving `pgdata`): `docker compose down`
- View logs: `docker compose logs -f backend worker`
- Run Django checks/tests in container: `docker compose exec -T backend python manage.py test reviews`

For OAuth in Docker, keep `VITE_API_URL=http://localhost:8000/api` (browser-accessible) and `GITHUB_REDIRECT_URI=http://localhost:5173/auth/callback`. For ngrok webhooks, set `CURRENT_TUNNEL_URL` in `backend/.env` and forward traffic to `http://localhost:8000`.

To migrate an existing SQLite database to PostgreSQL without modifying `backend/db.sqlite3`, use `python manage.py sqlite_transfer` as documented in [database operations](docs/DATABASE.md).

---

## Backend Setup (Non-Docker)

### Windows (PowerShell)

```powershell
cd backend
py -3 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Open `backend\.env` and configure your keys:
```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash
ENABLE_DEMO_LOGIN=true
# Generate a unique SECRET_KEY before migrating existing data.
DB_ENGINE=sqlite
```

Then run the migrations and start the Django server:

```powershell
python manage.py migrate
python manage.py runserver
```

The API will be available at `http://localhost:8000/api`.

### macOS / Linux

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set a unique SECRET_KEY and configure Gemini or the local demo in the environment file, then run the following commands.

```bash
python manage.py migrate
python manage.py runserver
```

---

## Frontend Setup

Open a second terminal window:

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** in your browser.

---

## Authentication and webhooks

GitHub login requires GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET and a registered GITHUB_REDIRECT_URI. Configure the frontend and API on same-site origins. For local demo login set DEBUG=True and ENABLE_DEMO_LOGIN=true. Each login creates a fresh demo workspace. After signing in, the Django portal is available on the API host at /portal/.

Configure `CURRENT_TUNNEL_URL` with the public HTTPS base URL and `GITHUB_WEBHOOK_SECRET` with a strong master secret. Workspace owners and admins signed in through GitHub OAuth can install webhooks from the Repositories page; the application derives a per-repository HMAC-SHA256 signing secret for each `RepositoryHook` installation and executes background PR reviews using that installer's encrypted OAuth token. Configure `ALLOWED_HOSTS` and `CORS_ALLOWED_ORIGINS` for your deployment. Disable `DEBUG` outside local development.

Migration 0004 encrypts existing OAuth tokens using key material derived from SECRET_KEY. Back up the database and its key before migrating. See [database operations](docs/DATABASE.md).

## Switching to MySQL (Optional)

1. Create a MySQL database (e.g. `code_review_ai`).
2. In `backend/.env`, set:
   ```env
   DB_ENGINE=mysql
   DB_NAME=code_review_ai
   DB_USER=root
   DB_PASSWORD=your_mysql_password
   DB_HOST=127.0.0.1
   DB_PORT=3306
   ```
3. Run migrations and restart:
   ```bash
   python manage.py migrate
   python manage.py runserver
   ```

---

## Troubleshooting

- **CORS Error**: Ensure frontend runs at `http://localhost:5173` and backend runs at `http://localhost:8000`.
- GitHub access errors may indicate missing repository permission or exhausted quota. Interactive PR access uses the GitHub login identity.
- Gemini quota or response failures produce a labeled heuristic review. Issue chat returns a service error if Gemini is unavailable.
- **Phase 4 Advanced Review Workspace**: Open any review to inspect directory-grouped changed files and repository context files, switch between `Diff` (old + new line numbers), commit-pinned `Source`, and `Suggested Fix` views, jump to cross-file supporting evidence and back, filter/sort findings, track developer resolution status (`open`, `addressed`, `dismissed`, `needs_discussion`), and ask finding-aware AI follow-up questions.
- **Phase 5A Evaluation & Benchmarking**: Run `python manage.py benchmark_gitbuddy --runs 5` inside `backend/` (uses an isolated ephemeral test database by default; add `--live-gemini` to run live Diff-only vs Structural RAG evaluation when `GEMINI_API_KEY` is valid). Reports are written to `docs/benchmarks/benchmark_report.md` and `docs/benchmarks/benchmark_report.json`.
- **Phase 6A Centralized API Key Management & AI Usage Tracking**: Supports multiple server-side Gemini credentials (`GEMINI_API_KEY`, `GEMINI_API_KEY_2`, ...), Redis atomic Round Robin (`api_key_manager.py`), shared `quota_group` cooldowns, bounded retries, and sanitized per-attempt `AIUsageLog` tracking.
- **Phase 6B AI Usage & Monitoring Dashboard**: Visit **AI Usage** in the sidebar (and the **Today's AI Usage** card on Overview) to inspect logical operations vs. actual API attempts, daily request charts, provider-reported token consumption, model latency, filtered/paginated sanitized activity, and admin-only credential health.
