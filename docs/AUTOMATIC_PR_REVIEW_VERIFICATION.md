# Automatic PR review verification

## Live ShopFlow result

The ShopFlow repository has an active GitBuddy-managed webhook subscribed to pull requests. The configured destination matches GitHub, and Django accepts its hostname. GitHub sent the original opened event and received HTTP 404. A fresh ping requested through the installation owner's OAuth connection returned HTTP 204 from the GitHub dispatch API. GitHub's separately inspected delivery result was HTTP 404 with ERR_NGROK_3200. This identifies the offline ngrok endpoint as the first failing stage. The ping never reached Django. It triggered no review or model call.

The local PostgreSQL database had one connected repository and zero recorded PR deliveries. Compose had running backend, worker, Redis, PostgreSQL and frontend services. Worker logs showed Beat dispatch activity. The GitBuddy repository PR endpoint read the actual ShopFlow repository through the authorized workspace identity and returned one closed PR, #1. That endpoint check did not exercise a fresh browser OAuth login.

After local ngrok authentication, requesting the previous domain returned ERR_NGROK_320 because another account owns it. The installed agent started on the current account's domain at https://antirust-clerk-impure.ngrok-free.dev and forwarded to port 8000. The backend and worker loaded the updated callback URL. GitBuddy updated the existing ShopFlow hook through its authorized installation flow (HTTP 200). GitHub then sent a fresh signed ping and recorded HTTP 200 with pong. The workspace recorded zero new AI attempts during the ping.

## Changes

- Django models and migration 0012 retain signed PR metadata and the current worker stage. Existing records remain readable. The receiver acknowledges after the durable queue write. The worker uses the signed revision to reject superseded work and uses one stable usage operation ID across retries.
- GitHub file selection follows pagination up to the API limit or the existing review budget, keeps rename and change statistics, and marks omitted or shortened patches. Only selected patches are primary generation inputs. Existing AST indexing and dependency retrieval supply bounded context from a matching commit. PR metadata enters the prompt as untrusted input.
- A delivery can wait for its commit-specific index across multiple worker polls for up to three minutes from receipt. Waiting polls do not consume the generation retry budget. Failed or late indexes permit diff-only review. Fork PRs retain their diff-only behavior.
- The GitHub summary includes commit, provenance, context mode, coverage, severity counts and relevant evidence locations. Saved reviews survive comment access failures. Ambiguous comment responses still use read-only reconciliation.
- The authenticated repository PR endpoint exposes actual processing stages and recent revisions alongside a caller-authorized GitHub PR list. The repository screen links to the exact revision. Dashboard and History refresh while visible. Review displays its trigger, branches, author, stored patch and findings. Existing reviews may lack historical trigger or branch data.
- Implementation files include backend/reviews/{models,views,urls,serializers,tasks,tests}.py, services/{github,review,gemini}.py, migration 0012, frontend/src/{App.jsx,api.js}, components/CodePanel.jsx, pages/{RepositoriesPage,ReviewPage,DashboardPage,HistoryPage}.jsx and frontend/tests/browser-smoke.py. BRAIN.md, DATABASE.md and API_REFERENCE.md describe the updated contracts.

## Live Scenario 01 result

Opening [ShopFlow PR #2](https://github.com/Piyush5621/ShopFlow-testing-project-/pull/2) through the evaluator triggered GitBuddy automatically. GitHub recorded HTTP 202 for signed opened delivery 75daa22e-f389-11f1-86b8-b71b2fd4d1a0. The worker queued commit-specific indexing, resumed analysis and completed review #5. Both the PR and index used commit 2a689d1f3edddfe0c4f900a957ff465ab79c01f5, also used by the earlier PR #1.

The sole reviewed patch was reports/services.py, with seven added lines. GitBuddy retrieved the changed average_order_value function and nine supporting file references, including orders/models.py, inventory/models.py and the caller in reports/views.py. The repository-aware Gemini review reported one high-severity finding at line 25. With zero paid orders the division raises ZeroDivisionError. The finding also explains the cost of aggregating in Python and suggests Django Avg with an explicit empty-result case. Source evidence was verified. The proposed replacement was not executed.

GitHub returned [the published comment](https://github.com/Piyush5621/ShopFlow-testing-project-/pull/2#issuecomment-7540426717) on PR #2. Its body contained the reviewed SHA and the finding. GitBuddy recorded one logical operation and one successful gemini-3.5-flash attempt using provider key record 3, taking 29,884.44 ms. Provider usage was 3,083 input, 758 output and 1,091 thinking tokens, totaling 4,932 tokens.

An isolated Chrome session used the live local React and Django applications. The dashboard opened review #5, clicking its finding highlighted the added division and AI Usage showed 4,932 tokens. Verification used a temporary GitBuddy session for the matching authenticated GitHub CLI identity and revoked it afterward. Screenshots: [dashboard](shopflow-pr-2-dashboard.png), [review and highlighted diff](shopflow-pr-2-review.png), [AI Usage](shopflow-pr-2-usage.png).

## Saved presentation backup

[Open the offline backup](shopflow-pr-1-backup.html) or [view its screenshot](shopflow-pr-1-backup.png). The backup is an export of saved review #4 for [ShopFlow PR #1](https://github.com/Piyush5621/ShopFlow-testing-project-/pull/1), commit 2a689d1f3edddfe0c4f900a957ff465ab79c01f5. It contains one reviewed patch, reports/services.py, with one high-severity finding at line 25. Its source verification label describes textual evidence. GitBuddy recorded a successful diff-only gemini-3.5-flash attempt of 20,177.8 ms and 3,136 provider-reported total tokens. The export contains the stored finding, suggested fix and actual patch. There is no matching webhook receipt or verified automatic GitHub comment for this backup.

## Live run and pending evidence

1. Keep Docker running. From the GitBuddy project, check all five services with the first command below.
2. Use the registered ngrok account. Configure the replacement authtoken privately in local PowerShell. Start the tunnel in a separate terminal and leave it running.
3. Request a ping on the installed GitHub hook. Inspect the new GitHub delivery and require HTTP 200 and pong. An online indicator alone does not verify signature delivery.
4. Open the GitBuddy dashboard and show the ShopFlow repository webhook. Once the ping succeeds, obtain approval for one new PR and its Gemini usage. The checked Scenario 01 branch changes one file. Normal first-pass usage is one generation. The configured ceiling is two attempts per file per processing pass, with at most five worker attempts, giving a conservative upper bound of ten generation attempts for that one-file delivery.
5. Run the Scenario 01 command below once. Check the new PR and its signed delivery, worker stage, commit, saved findings, automatic PR comment and AI Usage. Open the exact revision in GitBuddy and click its finding to show its added line. Record the actual PR URL, SHA, evidence, tokens and screenshots.
6. After Scenario 01 succeeds, separately approve Scenario 04. It changes orders/services.py. Inspect which dependency snippets were actually retrieved and what Gemini actually reported.

~~~powershell
Set-Location E:\Projects\Git-Buddy-Ai
docker compose ps
$ngrok = Join-Path (Get-AppxPackage ngrok.ngrok).InstallLocation 'ngrok.exe'
& $ngrok http --url=https://antirust-clerk-impure.ngrok-free.dev 8000
~~~

In the evaluation terminal, after the corresponding approval:

~~~powershell
Set-Location E:\Projects\shopflow-evaluation
E:\Projects\Git-Buddy-Ai\backend\venv\Scripts\python.exe demo_pr.py --scenario 01
# Separate run after Scenario 01 succeeds and Scenario 04 is approved
E:\Projects\Git-Buddy-Ai\backend\venv\Scripts\python.exe demo_pr.py --scenario 04
~~~

The evaluator is pinned to piyush5621/shopflow-testing-project- and uses a fresh demo branch. Python and the GitHub CLI are installed. Scenario 01 is verified. Scenario 04 and further live runs require separate approval. The available usage rows do not establish a current Gemini timeout. The configured model and 45-second review deadline were retained. The requested PHASE_6A_REPORT.md is absent from this checkout; the 6A implementation and AI pipeline reference were inspected instead.

## Local regression verification

| Check | Actual result |
| --- | --- |
| Django review suite on SQLite | 53 passed |
| Django review suite on PostgreSQL in Compose | 53 passed |
| Django system check and migration drift check | No issues, no additional migrations |
| Frontend unit tests and production build | 3 passed, Vite build succeeded |
| Production build in headless Chrome | Passed OAuth fixture checks and desktop/mobile workflows, including repository PR selection and finding-to-added-line navigation |
| Local database migration | 0012 applied. Worker restarted with updated code |

Provider regression tests used isolated databases and removed live Gemini credentials from the test processes. Coverage includes signed events, all three actions, replay protection, fresh PR numbers sharing a head, synchronize revisions, stale heads, pagination, denied or uncertain comments, workspace isolation, bounded index waiting, fallbacks, and usage accounting. The browser regression uses controlled fixtures. The offline screenshot renders the separately verified, previously saved review.
