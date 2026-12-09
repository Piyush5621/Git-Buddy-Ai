"""Run against a fresh Vite production build using CHROME_BIN or installed Chrome."""
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
CHROME = os.getenv("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("chromium") or str(
    Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe"
)
FIXTURE = """
const testingCallback = location.pathname === "/auth/callback";
const orgs = [{id:1,name:"First",role:"owner",member_count:1},{id:2,name:"Second",role:"owner",member_count:1}];
const issue1 = {id:10,file:"",line:2,severity:"high",category:"Security",problem:"Hardcoded secret",why_it_matters:"Exposes credentials",suggested_fix:"Use env var",original_source:"token = 'workspace_one_source'",proposed_replacement:"token = os.getenv('TOKEN')",confidence:92,feedback:"",review_status:"open",validation_status:"source_verified"};
const review = {id:4,source:"code",code:"x = 1\\ntoken = 'workspace_one_source'",language:"Python",
                summary:"First workspace findings",status:"heuristic",issues:[issue1],issue_count:1};
const prReview = {id:5,source:"pr",pr_url:"https://github.com/org/repo/pull/12",language:"PR",
                  summary:"PR review summary",status:"ai",
                  patches:{"a.py":"@@ -1,1 +1,2 @@\\n x = 1\\n+y = 2","b.py":"@@ -1,1 +1,2 @@\\n a = 1\\n+b = 2"},
                  issues:[{id:11,file:"a.py",line:2,severity:"medium",category:"Bug",problem:"Check y",why_it_matters:"Edge case",suggested_fix:"Validate y",confidence:85,feedback:"",review_status:"open",validation_status:"diff_verified"}],
                  issue_count:1};
let currentIssueFeedback = "";
let currentIssueStatus = "open";
window.fetch = async (url, options = {}) => {
  const path = new URL(url).pathname;
  const method = (options.method || "GET").toUpperCase();
  const first = options.headers && options.headers["X-Organization-Id"] === "1";
  if (path.endsWith("/auth/github/url/")) return Response.json({client_id_configured:true,
    url:location.href + "#github-account-picker"});
  if (path.endsWith("/auth/github/callback/")) {
    const body = JSON.parse(options.body);
    if (options.credentials !== "include" || body.code !== "test-code" || body.state !== "test-state") throw Error("Invalid OAuth exchange");
    return Response.json({user:{id:2,username:"github-user"},token:"github-session",organizations:orgs,active_organization:orgs[0]});
  }
  if (path.endsWith("/demo-login/") && method === "GET") return Response.json({enabled:true});
  if (path.endsWith("/demo-login/")) return Response.json({user:{id:1,username:"demo",profile:{github_id:"101",github_username:"demo"}},token:"t",
      organizations:orgs,active_organization:orgs[0]});
  if (path.endsWith("/repos/")) return Response.json({
    repositories:[{id:77,name:"demo-repo",full_name:"acme/demo-repo",owner:"acme",private:false,language:"Python",html_url:"https://github.com/acme/demo-repo",default_branch:"main",webhook_active:true,indexing_status:"complete",last_indexed_commit:"abc1234"}],
    webhook_url:"http://localhost:8000/api/webhooks/github/", total_count:1
  });
  if (path.endsWith("/repos/acme/demo-repo/pulls/")) return Response.json({
    pulls:[{number:12,title:"Review changes",state:"open"}],
    deliveries:[{number:12,stage:"completed",review_id:5,commit:"abc1234",reviewed_at:"2026-01-01",findings:1,high:0,medium:1,low:0}]
  });
  if (path.endsWith("/repos/acme/demo-repo/index/status/")) return Response.json({
    repository:{id:1,full_name:"acme/demo-repo",indexing_status:"complete",last_indexed_commit:"abc1234",active_index:{id:1,commit_sha:"abc1234",branch:"main",status:"complete",eligible_files:2,parsed_python_files:1,text_indexed_files:1,skipped_files:0,failed_files:0,function_count:1,class_count:1}},
    latest_job:{id:"job-1",status:"completed",progress_percent:100}
  });
  if (path.endsWith("/repos/acme/demo-repo/files/")) return Response.json({
    total:1,limit:25,offset:0,
    files:[{id:9,path:"app.py",extension:".py",language:"python",size_bytes:120,line_count:8,parse_status:"parsed",parse_error:"",symbol_count:2}]
  });
  if (path.endsWith("/repos/acme/demo-repo/files/9/symbols/")) return Response.json({
    id:9,path:"app.py",language:"python",size_bytes:120,line_count:8,parse_status:"parsed",parse_error:"",
    ast_metadata:{imports:[{kind:"import",module:"os",alias:null,line:1}],calls:[{callee:"greet",line:7}]},
    symbols:[{id:1,name:"Service",qualified_name:"Service",symbol_type:"class",start_line:3,end_line:8,signature:"",metadata:{decorators:[]}},{id:2,name:"greet",qualified_name:"Service.greet",symbol_type:"method",start_line:4,end_line:6,signature:"(self, name: str)",metadata:{decorators:[]}}],
    dependencies:[{file_id:10,path:"utils.py",import_name:"utils.helper",source_line:1,symbol_references:[]}],
    used_by:[],
    related_files:[{file_id:10,path:"utils.py",language:"python",parse_status:"parsed",depth:1}],
    depth:1
  });
  if (path.endsWith("/repos/acme/demo-repo/context/preview/")) return Response.json({
    repository:"acme/demo-repo",commit_sha:"abc1234",status:"ready",changed_files:["app.py"],
    context:[{file:"app.py",symbol:"Service.greet",start_line:4,end_line:6,priority:1,reason:"Changed symbol",source:"def greet(self, name: str):\\n    return name",truncated:false}],
    statistics:{selected_files:1,selected_snippets:1,total_lines:2,total_chars:42,truncated_snippets:0,omitted_snippets:0,duration_ms:1.2}
  });
  if (path.endsWith("/stats/")) return Response.json({
    total_reviews: first ? 2 : 0, total_issues: first ? 2 : 0,
    high_issues: first ? 1 : 0, medium_issues: first ? 1 : 0, low_issues: 0,
    pr_reviews: first ? 1 : 0, code_reviews: first ? 1 : 0, health_score: first ? 85 : 100,
    categories: first ? [{category:"Security",count:1},{category:"Bug",count:1}] : [],
    recent_reviews: first ? [review, prReview] : [], model_name:"gemini-3.5-flash", github_token_configured:false,
    ai_usage_today: first ? {total_logical_operations:2, total_api_attempts:3, total_tokens:1500, success_rate:1.0} : {total_logical_operations:0, total_api_attempts:0, total_tokens:null, success_rate:null}
  });
  if (path.endsWith("/ai/usage/")) return Response.json({
    period:"7d", is_platform_admin:first,
    total_logical_operations: first ? 2 : 0, total_api_attempts: first ? 3 : 0,
    successful_attempts: first ? 3 : 0, failed_attempts:0, interrupted_attempts:0, retry_attempts:0,
    success_rate: first ? 1.0 : null, attempts_with_token_metadata: first ? 3 : 0, attempts_missing_token_metadata:0,
    input_tokens: first ? 900 : null, output_tokens: first ? 400 : null, thinking_tokens: first ? 200 : null,
    cached_tokens:null, total_tokens: first ? 1500 : null, avg_latency_ms: first ? 420.5 : null,
    cost_estimate:{available:false, label:"Cost estimate unavailable"},
    by_date: first ? [{date:"2026-12-08", attempts:3, successful:3, reviews:2, ai_chat:1, benchmarks:0, diagnostics:0, total_tokens:1500}] : [],
    by_request_type: first ? [{request_type:"diff_only_review", attempts:2, successful:2, total_tokens:1100}] : [],
    by_model: first ? [{model_name:"gemini-3.5-flash", attempts:3, successful:3, success_rate:1.0, total_tokens:1500, avg_latency_ms:420.5}] : [],
  });
  if (path.endsWith("/ai/usage/activity/")) return Response.json({
    total: first ? 1 : 0, limit:10, offset:0,
    items: first ? [{attempt_id:"att-1", operation_id:"op-1", request_type:"diff_only_review", model_name:"gemini-3.5-flash", total_tokens:1100, latency_ms:410, attempt_number:1, status:"success", error_code:"", review_id:5, issue_id:null, created_at:"2026-12-08T12:00:00Z"}] : []
  });
  if (path.endsWith("/ai/usage/credentials/")) return Response.json({
    credentials:[{key_id:"primary", label:"Primary", quota_group:"default", is_active:true, health_status:"available", total_attempts:3, successful_attempts:3, failed_attempts:0, success_rate:1.0, total_tokens:1500, last_used_at:"2026-12-08T12:00:00Z", cooldown_until:null, last_error_category:""}]
  });
  if (path.endsWith("/reviews/") && method === "GET") return Response.json(first ? [review, prReview] : []);
  if (path.endsWith("/reviews/") && method === "POST") return Response.json(review, {status:201});
  if (path.endsWith("/reviews/from-pr/") && method === "POST") return Response.json(prReview, {status:201});
  if (first && path.endsWith("/reviews/4/")) return Response.json({...review, issues:[{...issue1, feedback:currentIssueFeedback, review_status:currentIssueStatus}]});
  if (first && path.endsWith("/reviews/5/")) return Response.json(prReview);
  if (first && path.endsWith("/reviews/5/source/")) return Response.json({file:"a.py",commit_sha:"abc1234",complete:true,start_line:1,end_line:2,source:"x = 1\\ny = 2"});
  if (path.endsWith("/issues/10/feedback/")) {
    const body = JSON.parse(options.body || "{}");
    currentIssueFeedback = body.feedback;
    return Response.json({...issue1, feedback:currentIssueFeedback, review_status:currentIssueStatus});
  }
  if (path.endsWith("/issues/10/status/")) {
    const body = JSON.parse(options.body || "{}");
    currentIssueStatus = body.review_status;
    return Response.json({...issue1, feedback:currentIssueFeedback, review_status:currentIssueStatus});
  }
  if (path.endsWith("/issues/10/chat/")) return Response.json({response:"Use environment variables instead."});
  if (path.endsWith("/logout/")) return new Response(null,{status:204});
  throw Error("Unexpected request " + method + " " + path);
};
async function until(selector) {
  for (let i=0; i<120; i++) {
    const node = document.querySelector(selector);
    if (node) return node;
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  throw Error("Missing " + selector);
}
window.addEventListener("load", async () => {
  try {
    if (location.search.includes("oauth_smoke")) {
      (await until(".welcome-primary")).click();
      await new Promise(resolve => setTimeout(resolve, 100));
      if (location.hash !== "#github-account-picker") throw Error("GitHub sign-in did not redirect");
      document.body.dataset.result = "passed";
      return;
    }
    if (testingCallback) {
      await until(".dashboard-view");
      if (location.search || !localStorage.getItem("codereview_token")) throw Error("Callback did not establish session");
      document.body.dataset.result = "passed";
      return;
    }
    // 1. Landing headline & theme switching
    const title = await until(".landing-hero-title");
    if (!title.textContent.includes("See the evidence.")) {
      throw Error("Missing landing headline");
    }
    const themeBtns = document.querySelectorAll(".theme-seg-btn");
    themeBtns[1].click();
    await new Promise(r => setTimeout(r, 50));
    if (document.documentElement.dataset.theme !== "dark") throw Error("Dark theme not applied");
    themeBtns[0].click();
    await new Promise(r => setTimeout(r, 50));
    if (document.documentElement.dataset.theme !== "light") throw Error("Light theme not applied");

    const sample = await until(".sample-run");
    sample.click();
    await until(".sample-cases .fail");
    sample.click();
    await until(".line-fixed");
    if (document.querySelectorAll(".sample-cases .pass").length !== 3) throw Error("Sample fix verification failed");
    sample.click();
    // 2. Demo login -> Dashboard (including compact Today's AI Usage summary)
    (await until(".btn-demo-pill")).click();
    const editor = await until("textarea");
    if (!editor.value.includes("shippingFee")) throw Error("Walkthrough draft missing");
    document.querySelector('[data-nav="dashboard"]').click();
    await until(".dashboard-view");
    await until(".dashboard-ai-summary");

    // 2b. AI Usage & Monitoring page + period change + admin panel
    (await until('[data-nav="ai-usage"]')).click();
    await until(".ai-usage-view");
    await until(".admin-credentials-panel");
    const periodSel = await until('select[aria-label="Usage period"]');
    periodSel.value = "30d";
    periodSel.dispatchEvent(new Event("change", {bubbles: true}));
    await new Promise(r => setTimeout(r, 40));

    // 3. Repositories page + Index Explorer
    (await until('[data-nav="repositories"]')).click();
    await until(".repositories-view");
    const exploreBtn = Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "Explore");
    if (!exploreBtn) throw Error("Missing Explore button");
    exploreBtn.click();
    await until(".explorer-grid");
    const fileItem = await until(".explorer-grid .file-nav-item");
    fileItem.click();
    await until(".symbol-row");
    const previewBtn = Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "Preview Context");
    if (!previewBtn) throw Error("Missing Preview Context button");
    previewBtn.click();
    await until(".ctx-preview-results");

    // 4. Reviews creation: mode switch preserves code, submit code, 3-panel workspace, feedback & AI chat
    (await until('[data-nav="review"]')).click();
    const textarea = await until("#code-input");
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set;
    setter.call(textarea, "token = 'workspace_one_source'");
    textarea.dispatchEvent(new Event("input", {bubbles: true}));
    document.querySelectorAll('[role="tab"]')[1].click();
    await until("#pr-url-input");
    document.querySelectorAll('[role="tab"]')[0].click();
    if ((await until("#code-input")).value !== "token = 'workspace_one_source'") {
      throw Error("Code lost on mode switch");
    }
    document.querySelector(".panel-footer .btn-primary").click();
    await until(".review-workspace-grid");
    (await until(".issue-card")).click();
    (await until('.thumb[aria-label="Helpful"]')).click();
    await until('.thumb[aria-label="Helpful"][aria-pressed="true"]');
    const statusSel = await until(".issue-status-select");
    statusSel.value = "addressed";
    statusSel.dispatchEvent(new Event("change", {bubbles: true}));
    await new Promise(r => setTimeout(r, 60));
    if (!document.body.textContent.includes("Review Completion (100%)")) {
      throw Error("Review completion did not update to 100%");
    }
    const suggestedBtn = Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "Suggested Fix");
    if (!suggestedBtn) throw Error("Missing Suggested Fix viewer tab");
    suggestedBtn.click();
    await new Promise(r => setTimeout(r, 40));
    if (!document.body.textContent.includes("After (Proposed Replacement)")) {
      throw Error("Suggested Fix view did not render");
    }
    if (window.innerWidth <= 960) {
      const panels = document.querySelectorAll(".mobile-panel-switcher button");
      if (panels.length !== 3) throw Error("Missing mobile panel switcher");
      panels[0].click();
      await new Promise(r => setTimeout(r, 30));
      panels[2].click();
      await new Promise(r => setTimeout(r, 30));
    }
    (await until(".btn-ask-ai")).click();
    await until('[role="dialog"]');
    const chatInput = await until("#chat-question-input");
    const inputSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    inputSetter.call(chatInput, "Why is this risky?");
    chatInput.dispatchEvent(new Event("input", {bubbles: true}));
    document.querySelector(".chat-input-form .btn-primary").click();
    await until(".chat-message-row.is-user");
    document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));

    // 5. History -> PR review file selection
    (await until('[data-nav="history"]')).click();
    (await until(".history-card")).click();
    await until(".tab-pane:not(.is-hidden) .review-workspace-grid .summary-body");

    (await until('[data-nav="repositories"]')).click();
    await until(".repository-table, .panel-body table, table");
    Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "Pull requests").click();
    (await until('section[aria-label="Repository pull requests"] article button')).click();
    (await until(".tab-pane:not(.is-hidden) .issue-card")).click();
    const selectedLine = await until(".diff-line.is-highlighted");
    if (!selectedLine.textContent.includes("y = 2")) throw Error("Finding selected the wrong diff line");

    // 6. Settings page
    (await until('[data-nav="settings"]')).click();
    await until(".settings-view");

    // 7. Workspace switch clears previous review state
    document.querySelector(".org-switcher-btn").click();
    (await until(".org-item-btn:not(.is-active)")).click();
    await until(".dashboard-view");
    (await until('[data-nav="history"]')).click();
    await until(".history-empty");

    // 8. Logout
    (await until(".user-menu-btn")).click();
    (await until(".user-logout-btn")).click();
    await until(".btn-demo-pill");
    if (localStorage.getItem("codereview_token")) throw Error("Session persisted");

    // 9. Viewport horizontal overflow check
    if (document.documentElement.scrollWidth > window.innerWidth) {
      throw Error("Horizontal overflow: " + document.documentElement.scrollWidth + " > " + window.innerWidth);
    }
    document.body.dataset.result = "passed";
  } catch (error) { document.body.dataset.result = error.message; }
});
"""

with TemporaryDirectory() as temporary:
    directory = Path(temporary)
    site = directory / "site"
    shutil.copytree(ROOT / "dist", site)
    index = site / "index.html"
    index.write_text(index.read_text(encoding="utf8").replace("<head>", "<head><script>" + FIXTURE + "</script>"), encoding="utf8")

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/auth/callback?"):
                self.path = "/index.html"
            super().do_GET()

        def end_headers(self):
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
            super().end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(site))) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for width, height, query in [(1440,900,"?oauth_smoke"), (1280,900,"auth/callback?code=test-code&state=test-state"), (1440,900,""), (1024,768,""), (768,1024,""), (390,844,"")]:
                result = subprocess.run([
                    CHROME, "--headless", "--disable-gpu", "--no-first-run",
                    "--disable-background-networking",
                    f"--window-size={width},{height}",
                    "--user-data-dir=" + str(directory / f"profile_{width}_{bool(query)}"),
                    "--dump-dom", "--virtual-time-budget=15000", f"http://127.0.0.1:{server.server_port}/{query}"
                ], capture_output=True, timeout=45, check=True)
                if b'data-result="passed"' not in result.stdout:
                    result_attribute = re.search(rb'<body[^>]*>', result.stdout)
                    raise AssertionError(f"Failed at {width}x{height}: " + str(result_attribute.group() if result_attribute else "No browser result"))
        finally:
            server.shutdown()
    print("Browser passed Phase 1 smoke suite across 1440, 1024, 768, and 390px viewports.")
