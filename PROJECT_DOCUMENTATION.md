# GitBuddy CodeReview AI - Complete Project Documentation

## 1. Project Overview

**GitBuddy CodeReview AI** is a full-stack application that uses Google Gemini to review source code and GitHub Pull Request diffs. It identifies bugs, security vulnerabilities, and missing error handling, stores findings in a database, and presents them through a React dashboard.

The project provides:

- Direct source-code review
- Pull Request diff review
- GitHub OAuth login
- Demo login for local testing
- Organization/workspace isolation
- Review history and dashboard metrics
- Per-finding feedback
- Context-aware AI chat for each finding
- GitHub webhook automation
- Automatic review comments on Pull Requests
- One-click repository webhook management
- A server-rendered Django portal for quick audits
- SQLite by default and optional MySQL

The product is intended for developers and teams that want an AI-assisted first-pass code review before human review.

---

## 2. Main Technologies

### Frontend

| Technology | Purpose |
|---|---|
| React 18 | UI components and state management |
| Vite 6 | Development server and production bundling |
| JavaScript (JSX) | Application source |
| CSS | Glassmorphism interface and responsive layout |
| Fetch API | Communication with Django REST API |
| Browser `localStorage` | API token and active organization persistence |

### Backend

| Technology | Purpose |
|---|---|
| Python 3.11+ | Backend runtime |
| Django 5.2 | Web framework and ORM |
| Django REST Framework | JSON API |
| django-cors-headers | Local frontend/backend CORS |
| python-dotenv | `.env` configuration |
| Google Gen AI SDK | Gemini review and chat calls |
| Requests | GitHub and external HTTP calls |
| SQLite | Default database |
| MySQL | Optional production-style database |

### External Services

| Service | Purpose |
|---|---|
| Google Gemini API | Code review, issue analysis, and issue chat |
| GitHub REST API | Repository discovery, PR file access, OAuth, and webhooks |
| GitHub OAuth | Authenticated user and repository identity |
| ngrok | Public HTTPS tunnel for local GitHub webhooks |

---

## 3. Repository Structure

```text
Git-Buddy-Ai/
|-- start_dev.py                 # Windows-oriented full-stack startup automation
|-- README.md                    # Short setup and usage guide
|-- PROJECT_DOCUMENTATION.md     # This complete project guide
|-- backend/
|   |-- manage.py
|   |-- db.sqlite3               # Default SQLite database
|   |-- requirements.txt
|   |-- .env.example
|   |-- config/
|   |   |-- settings.py          # Django and database configuration
|   |   |-- urls.py              # Root routes
|   |   |-- wsgi.py
|   |   `-- __init__.py
|   `-- reviews/
|       |-- models.py            # Review, Issue, Organization, and auth models
|       |-- views.py             # API and Django portal behavior
|       |-- serializers.py       # API response shapes
|       |-- auth.py              # Bearer token auth and tenant resolution
|       |-- urls.py              # `/api/...` routes
|       |-- migrations/          # Database schema evolution
|       |-- services/
|       |   |-- gemini.py        # Gemini review/chat implementation
|       |   `-- github.py        # GitHub API and PR helpers
|       `-- templates/
|           `-- reviews/
|               |-- base.html
|               `-- portal.html
`-- frontend/
    |-- package.json
    |-- package-lock.json
    |-- vite.config.js
    `-- src/
        |-- main.jsx
        |-- App.jsx
        |-- api.js               # Central API client
        |-- styles.css
        |-- context/
        |   `-- AuthContext.jsx
        |-- pages/
        |   |-- LandingPage.jsx
        |   |-- DashboardPage.jsx
        |   |-- ReviewPage.jsx
        |   |-- HistoryPage.jsx
        |   `-- SettingsPage.jsx
        `-- components/
            |-- AIChatDrawer.jsx
            |-- CodePanel.jsx
            |-- DiffViewer.jsx
            |-- IssueCard.jsx
            |-- OrgSwitcher.jsx
            `-- Background.jsx
```

Generated dependencies and local environments such as `frontend/node_modules`, `backend/venv`, and `.venv` exist in the workspace but should not be committed.

---

## 4. System Architecture

```mermaid
flowchart LR
    U[User Browser] --> FE[React 18 / Vite SPA]
    FE -->|HTTP JSON + Bearer Token| API[Django REST API]
    FE -->|OAuth Redirect| GH_AUTH[GitHub OAuth]
    GH_AUTH -->|Authorization Code| API
    API --> DB[(SQLite or MySQL)]
    API --> GEM[Google Gemini API]
    API --> GH[GitHub REST API]
    GH -->|Pull Request webhook| TUNNEL[ngrok public HTTPS tunnel]
    TUNNEL --> API
    API -->|Review comment| GH
    API --> PORTAL[Django Server-Rendered Portal]
```

The system has two backend delivery styles:

1. **React SPA + Django REST API**: the primary application experience.
2. **Django template portal**: a server-rendered quick-review page available at `/` and `/portal/`.

---

## 5. Request Flow

### 5.1 Direct Code Review

```mermaid
sequenceDiagram
    actor User
    participant React
    participant Django
    participant Gemini
    participant Database

    User->>React: Paste code and select language
    React->>Django: POST /api/reviews/
    Django->>Django: Validate code and language
    Django->>Gemini: Send numbered source code
    Gemini-->>Django: JSON summary and findings
    Django->>Django: Filter low-confidence/invalid findings
    Django->>Database: Create Review and Issue records
    Django-->>React: Serialized review and findings
    React-->>User: Render issue cards and code context
```

Validation and limits include:

- Code is required.
- Code is limited to 15,000 characters.
- Language is required and limited to 30 characters.
- Findings require confidence of at least 80.
- Severity must be `high`, `medium`, or `low`.
- A finding line outside the source range is changed to file-level.
- Required finding text fields must be strings.

### 5.2 Pull Request Review

```mermaid
sequenceDiagram
    actor User
    participant React
    participant Django
    participant GitHub
    participant Gemini
    participant Database

    User->>React: Enter public GitHub PR URL
    React->>Django: POST /api/reviews/from-pr/
    Django->>GitHub: Get PR changed files
    GitHub-->>Django: File patches
    Django->>Django: Skip binary/generated/oversized files
    Django->>Gemini: Review each file patch
    Gemini-->>Django: Per-file summary and findings
    Django->>Database: Create PR Review and file findings
    Django-->>React: Review plus patches
    React-->>User: Render diff and grouped findings
```

PR review behavior:

- The URL must use `https://github.com/owner/repository/pull/number`.
- GitHub file patches are fetched from the first two API pages.
- At most 8 reviewable files are processed.
- Each patch is limited to 8,000 characters.
- Lines longer than 500 characters cause a file to be skipped.
- Known generated/dependency/binary files and lock files are skipped.
- Gemini is asked to comment only on added diff lines.

### 5.3 GitHub Webhook Review

```mermaid
sequenceDiagram
    participant GitHub
    participant Tunnel
    participant Django
    participant Gemini
    participant Database

    GitHub->>Tunnel: pull_request opened/synchronize/reopened
    Tunnel->>Django: POST /api/webhooks/github/
    Django->>Django: Verify signature if secret is configured
    Django->>GitHub: Fetch PR file patches
    Django->>Gemini: Review diffs
    Gemini-->>Django: Summaries and findings
    Django->>Database: Store review and findings
    Django->>GitHub: Post formatted markdown review comment
```

Only `opened`, `synchronize`, and `reopened` pull-request actions trigger review. `ping` is accepted as a webhook health check. Other GitHub events are ignored.

If `GITHUB_WEBHOOK_SECRET` is set, the webhook verifies `X-Hub-Signature-256` using HMAC-SHA256.

---

## 6. Authentication and Multi-Workspace Model

### Authentication

The frontend obtains a custom application token after GitHub OAuth or demo login. The token is:

- Generated as a 64-character hexadecimal key.
- Stored in `localStorage` as `codereview_token`.
- Sent in the `Authorization: Bearer <token>` header.
- Resolved by `reviews.auth.TokenAuth`.

There is no server-side session expiration field on `ApiToken`; it remains valid until removed or the database/user state changes.

### GitHub OAuth

1. The frontend requests `/api/auth/github/url/`.
2. The server constructs a GitHub authorization URL.
3. GitHub redirects back to `/auth/callback` on the frontend.
4. The frontend exchanges the temporary code through `/api/auth/github/callback/`.
5. Django exchanges the code for a GitHub access token.
6. Django loads the GitHub profile.
7. Django creates or updates a Django `User` and `UserProfile`.
8. Django creates an API token and returns organizations plus the active workspace.

OAuth requests use the scopes `read:user,user:email,repo`.

### Demo Login

Demo login creates or reuses a local Django user and workspace. It is intended for local demonstrations and does not require an OAuth application.

### Organizations

An organization is a workspace/team used to isolate reviews:

- `Organization`: team/workspace metadata.
- `OrganizationMember`: user membership and role.
- Roles: `owner`, `admin`, `member`.
- `UserProfile`: GitHub identity and OAuth token.
- `ApiToken`: application bearer token.
- `Review`: may belong to an organization and have a creator.

The frontend stores the selected organization ID as `codereview_org_id`. API requests send it as `X-Organization-Id`.

Tenant resolution:

1. Use the organization supplied by `X-Organization-Id` if the authenticated user is a member.
2. Otherwise use the user's first organization membership.
3. Create a personal team for an authenticated user if necessary.
4. Fall back to the first organization or the `Personal Workspace`.

---

## 7. Data Model

```mermaid
erDiagram
    USER ||--o| USER_PROFILE : has
    USER ||--o{ API_TOKEN : owns
    USER ||--o{ ORGANIZATION_MEMBER : joins
    ORGANIZATION ||--o{ ORGANIZATION_MEMBER : contains
    ORGANIZATION ||--o{ REVIEW : owns
    USER ||--o{ REVIEW : creates
    REVIEW ||--o{ ISSUE : contains

    USER_PROFILE {
        int id
        string github_id
        string github_username
        string avatar_url
        text github_token
        datetime created_at
    }

    API_TOKEN {
        string key PK
        int user_id
        datetime created_at
    }

    ORGANIZATION {
        int id
        string name
        string slug
        datetime created_at
    }

    ORGANIZATION_MEMBER {
        int id
        int organization_id
        int user_id
        string role
        datetime joined_at
    }

    REVIEW {
        int id
        int organization_id
        int created_by_id
        text code
        string language
        text summary
        string source
        string pr_url
        datetime created_at
    }

    ISSUE {
        int id
        int review_id
        string file
        int line
        string severity
        string category
        text problem
        text why_it_matters
        text suggested_fix
        int confidence
        string feedback
    }
```

### Review Sources

- `code`: direct source snippet
- `pr`: GitHub Pull Request

### Issue Feedback

Each issue can have:

- `up`: helpful
- `down`: not helpful
- blank: no feedback submitted

---

## 8. Backend API

All SPA endpoints are rooted at `/api/`.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/auth/github/url/` | Get GitHub OAuth authorization URL |
| `POST` | `/api/auth/github/callback/` | Exchange OAuth code and log in |
| `POST` | `/api/auth/demo-login/` | Demo login |
| `GET` | `/api/auth/me/` | Return current user and workspaces |
| `GET/POST` | `/api/organizations/` | List or create workspaces |
| `GET` | `/api/repos/` | List GitHub repositories and webhook status |
| `POST` | `/api/repos/webhook/toggle/` | Create, update, or delete a repository webhook |
| `GET` | `/api/stats/` | Dashboard KPIs and recent reviews |
| `GET/POST` | `/api/reviews/` | List or create direct code reviews |
| `POST` | `/api/reviews/from-pr/` | Create a Pull Request review |
| `GET` | `/api/reviews/<id>/` | Fetch full review details and patches |
| `POST` | `/api/issues/<id>/feedback/` | Submit helpful/unhelpful feedback |
| `POST` | `/api/issues/<id>/chat/` | Ask Gemini about an issue |
| `POST` | `/api/webhooks/github/` | Receive GitHub webhook events |
| `GET/POST` | `/` or `/portal/` | Server-rendered Django quick audit portal |

The backend also exposes `/webhooks/github/` directly in the root URL configuration.

---

## 9. Gemini AI Integration

Gemini is accessed by `backend/reviews/services/gemini.py`.

### Direct Review Prompt

The source is sent with line numbers. Gemini is instructed to:

- Report real bugs, security issues, and missing error handling.
- Skip style-only findings.
- Use confidence 80 or higher.
- Return line numbers.
- Return an empty issue list for clean code.
- Use beginner-friendly explanations.

### PR Diff Review Prompt

Unified diff content is sent by file name. Gemini is instructed to:

- Review added lines only.
- Skip unchanged and deleted lines.
- Count new-file line numbers.
- Ignore style-only suggestions.
- Return a JSON summary and issue list.

### Structured Output

Gemini response schema contains:

- `summary`
- `issues`
- `line`
- `severity`
- `category`
- `problem`
- `why_it_matters`
- `suggested_fix`
- `confidence`

### Model Fallback

Gemini model selection tries:

1. `GEMINI_MODEL`
2. `gemini-2.5-flash`
3. `gemini-2.0-flash`
4. `gemini-1.5-flash`

Two attempts are made for some retryable failures. If all model calls fail, a local heuristic fallback is used for:

- SQL string concatenation
- Hardcoded credentials/secrets
- Potential division by a possible zero

The fallback makes the application fail gracefully but is intentionally much narrower than Gemini review.

### Issue Chat

The issue chat endpoint sends:

- Finding file
- Line number
- Severity
- Category
- Problem
- Why it matters
- Suggested fix
- The recent conversation history

Gemini can explain the issue, create unit tests, suggest fixes, or discuss impact.

---

## 10. GitHub Integration

### Repository and PR Access

GitHub requests use:

- The authenticated user's OAuth token when available
- `GITHUB_TOKEN` as fallback
- GitHub REST API version `2022-11-28`

OAuth login and repository access require appropriate GitHub repository permissions.

### Webhook Management

The backend can:

- Detect an existing webhook containing `/webhooks/github`
- Update it to the current public tunnel URL
- Create a webhook for `pull_request` and `push` events
- Delete a webhook

The public destination preference is:

1. `CURRENT_TUNNEL_URL` saved in `.env`
2. The current Django request URL
3. `http://localhost:8000/api/webhooks/github/`

### Webhook Security

Webhook signature verification is optional and enabled when `GITHUB_WEBHOOK_SECRET` is configured. It uses the raw request body and constant-time comparison.

GitHub webhook comment posting uses the issue-comment API, not a formal PR review API.

---

## 11. Frontend Behavior

### Application Shell

`App.jsx` owns:

- Active tab
- Loaded review
- Review open count
- Main navigation
- Login/logout state

It renders the landing page for unauthenticated users and the authenticated workspace otherwise.

### Main Pages

| Page | Responsibility |
|---|---|
| Landing | GitHub login and demo login |
| Dashboard | Health score, KPIs, category breakdown, and recent reviews |
| Audit Workspace | Direct code review or Pull Request review |
| History | Search/filter and reopen previous reviews |
| Integrations | GitHub repository discovery and webhook toggles |
| Django Portal | Server-rendered quick code audit |

### Components

- `CodePanel`: code editor, language/PR mode, submit controls
- `DiffViewer`: unified PR patches and issue line highlighting
- `IssueCard`: severity and finding details
- `AIChatDrawer`: issue-specific conversation
- `OrgSwitcher`: workspace selection and creation
- `Background`: visual page background

### Frontend State

Authentication state is centralized in `AuthContext.jsx`.

Persistent browser state:

- `codereview_token`
- `codereview_org_id`

The dashboard and history pages poll the backend every four seconds while mounted.

---

## 12. Dashboard Metrics

The dashboard calculates:

| Metric | Formula/Behavior |
|---|---|
| Total reviews | Reviews in the active organization |
| Code reviews | Reviews with source `code` |
| PR reviews | Reviews with source `pr` |
| Total issues | Findings in the active organization |
| High issues | Findings with severity `high` |
| Medium issues | Findings with severity `medium` |
| Low issues | Findings with severity `low` |
| Health score | `100 - (high × 10) - (medium × 4) - (low × 1)` |

Health is clamped from 35 to 99 when reviews exist and is 100 when no reviews exist. Category counts show the top five finding categories.

---

## 13. Environment Configuration

Create `backend/.env` from `backend/.env.example`.

```env
SECRET_KEY=change-me-to-a-long-random-string
DEBUG=True
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash

GITHUB_TOKEN=github_personal_access_token
GITHUB_REPO=owner/repository
GITHUB_WEBHOOK_ID=
GITHUB_WEBHOOK_SECRET=

GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=

NGROK_PATH=C:\path\to\ngrok.exe
CURRENT_TUNNEL_URL=

DB_ENGINE=sqlite
DB_NAME=code_review_ai
DB_USER=root
DB_PASSWORD=
DB_HOST=127.0.0.1
DB_PORT=3306
```

### Variable Meaning

| Variable | Required | Purpose |
|---|---:|---|
| `SECRET_KEY` | Yes in deployed environments | Django cryptographic secret |
| `DEBUG` | No | Django debug mode |
| `GEMINI_API_KEY` | Yes for real AI reviews | Google Gemini authentication |
| `GEMINI_MODEL` | No | Preferred Gemini model |
| `GITHUB_TOKEN` | PR/private repo/webhook comments | GitHub API and comments |
| `GITHUB_REPO` | For startup automation | Repository to configure |
| `GITHUB_WEBHOOK_ID` | No | Existing webhook ID |
| `GITHUB_WEBHOOK_SECRET` | Recommended | HMAC webhook validation |
| `GITHUB_CLIENT_ID` | GitHub login | OAuth app client ID |
| `GITHUB_CLIENT_SECRET` | GitHub login | OAuth app secret |
| `NGROK_PATH` | For Windows automation | Custom ngrok executable path |
| `DB_ENGINE` | No | `sqlite` or `mysql` |

`frontend/src/api.js` may use `VITE_API_URL`; otherwise it defaults to `http://localhost:8000/api`.

---

## 14. Local Development Setup

### Backend

Windows PowerShell:

```powershell
cd backend
py -3 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py runserver
```

macOS/Linux:

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

Backend URL: `http://localhost:8000`

### Frontend

Open a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Frontend URL: `http://localhost:5173`

### Build Frontend

```bash
cd frontend
npm run build
npm run preview
```

### Django Portal

Open:

- `http://localhost:8000/`
- `http://localhost:8000/portal/`

The portal is a secondary interface and performs direct Gemini source reviews through server-rendered Django.

---

## 15. Automated Full-Stack Startup

On Windows, `start_dev.py` attempts to:

1. Validate `GITHUB_TOKEN` and `GITHUB_REPO`.
2. Locate ngrok.
3. Start ngrok on port 8000.
4. Discover an HTTPS public URL.
5. Create or update the repository webhook.
6. Save `CURRENT_TUNNEL_URL`.
7. Start Django on port 8000.
8. Start Vite on port 5173.

Run:

```powershell
python start_dev.py
```

Press `Ctrl+C` to terminate the processes. The script is Windows-focused because it uses `taskkill`, `CREATE_NEW_CONSOLE`, and a backend virtual-environment path.

---

## 16. Optional MySQL Setup

Set the database variables in `backend/.env`:

```env
DB_ENGINE=mysql
DB_NAME=code_review_ai
DB_USER=root
DB_PASSWORD=your_password
DB_HOST=127.0.0.1
DB_PORT=3306
```

Then run:

```bash
python manage.py migrate
python manage.py runserver
```

SQLite remains the default.

---

## 17. GitHub Webhook Setup

For manual setup:

1. Start the backend.
2. Expose port 8000 with ngrok or another HTTPS tunnel.
3. Add a GitHub webhook at `https://your-tunnel/api/webhooks/github/`.
4. Set content type to `application/json`.
5. Select only Pull requests, or use the Integrations UI.
6. Configure `GITHUB_WEBHOOK_SECRET` and the matching webhook secret if signature verification is required.
7. Ensure the GitHub token has permission to post issue comments and manage webhooks.

The Integrations page can list repositories, display active webhook status, and toggle webhook installation.

---

## 18. Security Considerations

This project includes several local-development and application-security features, but it should be reviewed before public deployment:

- Use a strong unique Django `SECRET_KEY`.
- Keep Gemini and GitHub secrets in `.env`, never in source control.
- Enable and validate `GITHUB_WEBHOOK_SECRET`.
- Restrict CORS and `ALLOWED_HOSTS` in production.
- Use HTTPS for deployment and webhook delivery.
- Use a production database rather than the checked-in SQLite file.
- Ensure GitHub OAuth callback and frontend URLs match the OAuth app.
- Store GitHub OAuth tokens securely; this project stores them as plaintext in `UserProfile.github_token`.
- Protect API tokens and database backups.
- `REST_FRAMEWORK` currently sets anonymous API permission to `AllowAny`, while sensitive behavior relies on authentication and tenant resolution.
- Some views do not explicitly verify that an issue/review belongs to the active tenant.
- GitHub and Gemini data should be treated according to applicable privacy/security policy.

---

## 19. Known Operational Limits

- Public PR review is supported; private repositories require a token and permissions.
- GitHub unauthenticated limits are lower than authenticated limits.
- Gemini quota and availability can cause failures or fallback behavior.
- PR review processes up to 8 files and 8,000 characters per patch.
- Direct code review is limited to 15,000 characters.
- AI findings can be false positives or false negatives.
- The dashboard polls every four seconds.
- History and dashboard data are organization-scoped in normal API usage.
- The repository contains no Docker configuration or CI workflow in the current tree.
- No dedicated automated test suite was found in the repository.
- `GITHUB_REPO` and startup webhook automation are local-development aids.

---

## 20. Troubleshooting

### CORS Error

- Verify the frontend is at `http://localhost:5173`.
- Verify the backend is at `http://localhost:8000`.
- Confirm `CORS_ALLOWED_ORIGINS` includes the frontend origin.

### Backend Not Reachable

- Check `python manage.py runserver`.
- Verify port 8000 is available.
- In the browser, open `http://localhost:8000/api/stats/`.

### Invalid Gemini API Key

- Set `GEMINI_API_KEY` in `backend/.env`.
- Restart Django after changing environment variables.

### Gemini 429 or 503

- Wait for quota capacity.
- Change `GEMINI_MODEL`.
- The fallback heuristic may generate limited findings.

### GitHub 403 or Rate Limit

- Configure `GITHUB_TOKEN`.
- Ensure it has the required repository scope.
- For private repositories, verify repository access.

### GitHub PR 404

- Confirm the URL and repository exist.
- Confirm private-repository access.
- Confirm the OAuth or personal token has permission.

### Webhook Not Triggering

- Confirm ngrok is running.
- Confirm `CURRENT_TUNNEL_URL` is current.
- Confirm GitHub's webhook is active and subscribed to Pull requests.
- Check Django logs and GitHub webhook delivery logs.
- Set `GITHUB_WEBHOOK_SECRET` consistently on both sides.

### OAuth Login Not Working

- Register the GitHub OAuth app.
- Set `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.
- Match the callback URL to `http://localhost:5173/auth/callback`.
- Use demo login for a quick local alternative.

---

## 21. Deployment Checklist

Before deploying outside local development:

1. Set `DEBUG=False`.
2. Set a strong Django `SECRET_KEY`.
3. Replace wildcard host and CORS settings with real domains.
4. Move from SQLite to MySQL or another managed database.
5. Put environment secrets in a secret manager or hosting environment.
6. Serve the frontend through HTTPS.
7. Configure `VITE_API_URL` to the public backend URL.
8. Configure GitHub OAuth callbacks for the public frontend.
9. Configure a persistent public webhook URL.
10. Set `GITHUB_WEBHOOK_SECRET`.
11. Run migrations.
12. Build the frontend with `npm run build`.
13. Use a production WSGI server for Django.
14. Add automated tests for auth, tenant isolation, review parsing, GitHub parsing, and webhook signatures.
15. Add logging, rate limiting, monitoring, backups, and secret rotation.

---

## 22. Suggested Developer Workflow

1. Start the backend and run migrations.
2. Start the frontend.
3. Use demo login to test the UI.
4. Submit the sample buggy code or create a direct review.
5. Verify issues, severity, line numbers, feedback, and AI chat.
6. Create a test PR or configure a repository webhook.
7. Verify the review is stored under the correct organization.
8. Verify the markdown comment appears in GitHub.
9. Switch workspaces and confirm history/metrics remain isolated.
10. Test MySQL only after successful SQLite behavior.

---

## 23. Summary

GitBuddy CodeReview AI is a React + Django full-stack code-review application that combines:

- A modern dashboard frontend
- A Django REST backend
- Gemini-generated findings
- GitHub OAuth and repository integration
- Pull Request webhook automation
- Organization/workspace tenant isolation
- Persistent reviews and findings
- Interactive issue chat
- SQLite/MySQL database support

The architecture is modular: React handles interaction, Django handles data and integrations, Gemini performs AI analysis, GitHub supplies repository and PR context, and the database preserves review history.
