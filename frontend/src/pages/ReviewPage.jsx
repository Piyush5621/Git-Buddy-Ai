import { useEffect, useMemo, useState } from "react";
import { createPRReview, createReview, getReviewSource } from "../api";
import AIChatDrawer from "../components/AIChatDrawer";
import CodePanel from "../components/CodePanel";
import IssueCard from "../components/IssueCard";
import { EmptyState, ErrorState, PageHeader, StatusBadge } from "../components/ui";

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 };

const SAMPLE_BUGGY_CODE = `def get_user_records(db_connection, username, role_filter):
    cursor = db_connection.cursor()

    # Query without parameterized input
    query = "SELECT * FROM users WHERE username = '" + username + "' AND role = '" + role_filter + "'"
    cursor.execute(query)
    results = cursor.fetchall()

    # Unhandled division if total points is zero
    stats = cursor.execute("SELECT score, total FROM user_metrics WHERE username = %s", [username]).fetchone()
    ratio = stats[0] / stats[1]

    return {"results": results, "ratio": ratio}
`;

function ContextModeBadge({ mode }) {
  const map = {
    repository_aware: { label: "Repository-Aware", cls: "badge-success" },
    diff_only: { label: "Diff-Only", cls: "" },
    standalone: { label: "Standalone Code", cls: "" },
  };
  const meta = map[mode] || map.standalone;
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}

function groupFilesByDirectory(items) {
  const dirs = new Map();
  items.forEach((item) => {
    const slash = item.filename.lastIndexOf("/");
    const dir = slash > 0 ? item.filename.slice(0, slash) : ".";
    if (!dirs.has(dir)) dirs.set(dir, []);
    dirs.get(dir).push(item);
  });
  return Array.from(dirs.entries());
}

export default function ReviewPage({ loadedReview, openCount, sampleDraft = false }) {
  const [mode, setMode] = useState("code");
  const [code, setCode] = useState(sampleDraft
    ? "// Orders of $50 or more should ship free.\nfunction shippingFee(total) {\n  return total > 50 ? 0 : 5;\n}"
    : "");
  const [language, setLanguage] = useState(sampleDraft ? "JavaScript" : "Python");
  const [prUrl, setPrUrl] = useState("");
  const [review, setReview] = useState(null);
  const [patches, setPatches] = useState(null);
  const [status, setStatus] = useState("idle");
  const [error, setError] = useState("");

  // Synchronized workspace state
  const [activeIssueId, setActiveIssueId] = useState(null);
  const [activeFile, setActiveFile] = useState(null);
  const [viewerMode, setViewerMode] = useState("diff");
  const [activeEvidence, setActiveEvidence] = useState(null);
  const [sourceCache, setSourceCache] = useState({});
  const [sourceLoading, setSourceLoading] = useState(false);

  // Navigator & mobile state
  const [fileSearch, setFileSearch] = useState("");
  const [dirCollapsed, setDirCollapsed] = useState({});
  const [navCollapsed, setNavCollapsed] = useState(false);
  const [mobilePanel, setMobilePanel] = useState("findings");

  // Finding filters & sort
  const [findingSearch, setFindingSearch] = useState("");
  const [filterSeverity, setFilterSeverity] = useState("all");
  const [filterCategory, setFilterCategory] = useState("all");
  const [filterValidation, setFilterValidation] = useState("all");
  const [filterReviewStatus, setFilterReviewStatus] = useState("all");
  const [scopeToFile, setScopeToFile] = useState(false);
  const [sortBy, setSortBy] = useState("severity");

  const [chatIssue, setChatIssue] = useState(null);

  useEffect(() => {
    if (!loadedReview) return;
    setReview(loadedReview);
    if (loadedReview.source === "pr") {
      setMode("pr");
      setPrUrl(loadedReview.pr_url || "");
      setCode("");
      setViewerMode("diff");
    } else {
      setMode("code");
      setCode(loadedReview.code || "");
      setLanguage(loadedReview.language || "Other");
      setViewerMode("source");
    }
    setPatches(loadedReview.patches || null);
    if (loadedReview.patches && Object.keys(loadedReview.patches).length > 0) {
      setActiveFile(Object.keys(loadedReview.patches)[0]);
    } else {
      setActiveFile(null);
    }
    setActiveIssueId(null);
    setActiveEvidence(null);
    setSourceCache({});
    setStatus("success");
    setError("");
  }, [loadedReview, openCount]);

  // Fetch commit-pinned source when switching to Source mode for a PR file
  useEffect(() => {
    if (
      !review ||
      review.source !== "pr" ||
      viewerMode !== "source" ||
      activeEvidence ||
      !activeFile
    ) {
      return;
    }
    if (Object.prototype.hasOwnProperty.call(sourceCache, activeFile)) return;
    let cancelled = false;
    setSourceLoading(true);
    getReviewSource(review.id, activeFile)
      .then((res) => {
        if (!cancelled) {
          setSourceCache((prev) => ({ ...prev, [activeFile]: res }));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setSourceCache((prev) => ({ ...prev, [activeFile]: null }));
        }
      })
      .finally(() => {
        if (!cancelled) setSourceLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [review, viewerMode, activeEvidence, activeFile, sourceCache]);

  const issues = useMemo(() => (review ? review.issues || [] : []), [review]);
  const activeIssue = issues.find((issue) => issue.id === activeIssueId) || null;

  const highCount = issues.filter((i) => i.severity === "high").length;
  const medCount = issues.filter((i) => i.severity === "medium").length;
  const lowCount = issues.filter((i) => i.severity === "low").length;

  // Developer review progress
  const progress = useMemo(() => {
    const total = issues.length;
    const open = issues.filter((i) => (i.review_status || "open") === "open").length;
    const addressed = issues.filter((i) => i.review_status === "addressed").length;
    const dismissed = issues.filter((i) => i.review_status === "dismissed").length;
    const discussion = issues.filter((i) => i.review_status === "needs_discussion").length;
    const pct = total === 0 ? 0 : Math.round(((addressed + dismissed) / total) * 100);
    return { total, open, addressed, dismissed, discussion, pct };
  }, [issues]);

  const categories = useMemo(
    () => Array.from(new Set(issues.map((i) => i.category).filter(Boolean))).sort(),
    [issues]
  );

  // File lists for navigator
  const changedFiles = useMemo(() => {
    if (!review || review.source !== "pr") return [];
    const map = new Map();
    Object.keys(review.context_metadata?.files || {}).forEach((name) => map.set(name, []));
    Object.keys(patches || {}).forEach((name) => map.set(name, []));
    issues.forEach((issue) => {
      const key = issue.file || "General";
      if (!patches && !map.has(key)) map.set(key, []);
      map.get(key)?.push(issue);
    });
    const q = fileSearch.trim().toLowerCase();
    return Array.from(map.entries())
      .filter(([filename]) => !q || filename.toLowerCase().includes(q))
      .map(([filename, fileIssues]) => ({
        filename,
        count: fileIssues.length,
        details: review.context_metadata?.files?.[filename],
        hasPatch: Boolean(patches && patches[filename]),
      }));
  }, [review, patches, issues, fileSearch]);

  const contextFiles = useMemo(() => {
    if (!review || review.source !== "pr") return [];
    const patchSet = new Set(Object.keys(patches || {}));
    const seen = new Set();
    const refs = (review.context_metadata && review.context_metadata.context_references) || [];
    const q = fileSearch.trim().toLowerCase();
    const list = [];
    refs.forEach((r) => {
      if (!r.file || patchSet.has(r.file) || seen.has(r.file)) return;
      seen.add(r.file);
      if (!q || r.file.toLowerCase().includes(q)) {
        list.push({ filename: r.file, reason: r.reason });
      }
    });
    return list;
  }, [review, patches, fileSearch]);

  const filteredIssues = useMemo(() => {
    const q = findingSearch.trim().toLowerCase();
    const list = issues.filter((i) => {
      if (scopeToFile && activeFile && (i.file || "General") !== activeFile) return false;
      if (filterSeverity !== "all" && i.severity !== filterSeverity) return false;
      if (filterCategory !== "all" && i.category !== filterCategory) return false;
      if (filterValidation !== "all" && (i.validation_status || "not_applicable") !== filterValidation) {
        return false;
      }
      if (filterReviewStatus !== "all" && (i.review_status || "open") !== filterReviewStatus) {
        return false;
      }
      if (!q) return true;
      return (
        (i.title || "").toLowerCase().includes(q) ||
        (i.problem || "").toLowerCase().includes(q) ||
        (i.file || "").toLowerCase().includes(q)
      );
    });

    return [...list].sort((a, b) => {
      if (sortBy === "location") {
        const cmp = (a.file || "").localeCompare(b.file || "");
        if (cmp !== 0) return cmp;
        return (a.line || 0) - (b.line || 0);
      }
      const sevDiff = (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9);
      if (sevDiff !== 0) return sevDiff;
      return (a.line || 0) - (b.line || 0);
    });
  }, [
    issues,
    scopeToFile,
    activeFile,
    filterSeverity,
    filterCategory,
    filterValidation,
    filterReviewStatus,
    findingSearch,
    sortBy,
  ]);

  function resetFindingFilters() {
    setFindingSearch("");
    setFilterSeverity("all");
    setFilterCategory("all");
    setFilterValidation("all");
    setFilterReviewStatus("all");
    setScopeToFile(false);
  }

  function handleSelectIssue(issue) {
    setActiveIssueId(issue.id);
    setActiveEvidence(null);
    if (review?.source === "pr") setMobilePanel("code");
    if (issue.file) {
      setActiveFile(issue.file);
    }
    if (review?.source === "pr") {
      if (issue.file && patches && patches[issue.file]) {
        setViewerMode("diff");
      } else {
        setViewerMode("source");
      }
    } else {
      setViewerMode("source");
    }
  }

  function handleInspectEvidence(ev) {
    if (!ev || !ev.file) return;
    setActiveEvidence(ev);
    setViewerMode("source");
    setMobilePanel("code");
  }

  function handleBackFromEvidence() {
    setActiveEvidence(null);
    if (review?.source === "pr") {
      setViewerMode("diff");
    }
  }

  async function handleSubmitCode() {
    if (!code.trim() || status === "loading") return;
    setStatus("loading");
    setError("");
    setActiveIssueId(null);
    setActiveEvidence(null);
    try {
      const created = await createReview(code, language);
      setReview(created);
      setPatches(null);
      setViewerMode("source");
      setStatus("success");
    } catch (err) {
      setStatus("error");
      setError(err.message || "Something went wrong.");
    }
  }

  async function handleSubmitPR() {
    if (status === "loading") return;
    const trimmed = prUrl.trim();
    const match = trimmed.match(/^https:\/\/github\.com\/[^/]+\/[^/]+\/pull\/\d+\/?$/);
    if (!match) {
      setStatus("error");
      setError("Please enter a valid GitHub pull request URL (e.g. https://github.com/owner/repo/pull/123).");
      return;
    }

    setStatus("loading");
    setError("");
    setActiveIssueId(null);
    setActiveEvidence(null);
    setSourceCache({});
    try {
      const created = await createPRReview(trimmed);
      setReview(created);
      setPatches(created.patches || null);
      if (created.patches && Object.keys(created.patches).length > 0) {
        setActiveFile(Object.keys(created.patches)[0]);
      }
      setViewerMode("diff");
      setStatus("success");
    } catch (err) {
      setStatus("error");
      setError(err.message || "Failed to review PR.");
    }
  }

  function handleStartNew() {
    setReview(null);
    setPatches(null);
    setChatIssue(null);
    setStatus("idle");
    setError("");
    setActiveIssueId(null);
    setActiveFile(null);
    setActiveEvidence(null);
    setSourceCache({});
  }

  function handleTryExample() {
    setMode("code");
    setCode(SAMPLE_BUGGY_CODE);
    setLanguage("Python");
    setStatus("idle");
    setError("");
  }

  function updateIssueInState(updated) {
    setReview((current) => {
      if (!current) return current;
      return {
        ...current,
        issues: current.issues.map((issue) => (issue.id === updated.id ? { ...issue, ...updated } : issue)),
      };
    });
  }

  const readOnly = status === "success" && review !== null;

  if (!readOnly) {
    return (
      <div className="review-page">
        <PageHeader
          title="New Review"
          subtitle="Submit a code snippet (up to 15,000 characters) or inspect a GitHub Pull Request."
        />

        <div className="review-create-grid">
          <CodePanel
            mode={mode}
            onModeChange={(newMode) => {
              setMode(newMode);
              setError("");
              if (status === "error") setStatus("idle");
            }}
            code={code}
            language={language}
            onLanguageChange={setLanguage}
            onCodeChange={setCode}
            prUrl={prUrl}
            onPrUrlChange={setPrUrl}
            readOnly={false}
            reviewSource={mode}
            patches={null}
            activeFile={null}
            onFileChange={() => {}}
            issues={[]}
            activeLine={null}
            loading={status === "loading"}
            onSubmitCode={handleSubmitCode}
            onSubmitPR={handleSubmitPR}
            onNewReview={handleStartNew}
            onLoadSample={handleTryExample}
          />

          <aside aria-label="Review Status">
            {status === "idle" && (
              <EmptyState
                title="Ready for inspection"
                description="Paste source code on the left or switch to GitHub PR mode. Findings will appear in a three-panel review workspace."
                action={
                  <button type="button" className="btn btn-secondary" onClick={handleTryExample}>
                    Load Sample Snippet
                  </button>
                }
              />
            )}

            {status === "loading" && (
              <div className="skeleton-grid" aria-busy="true">
                <div className="card">
                  <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                    <div className="loading-spinner" aria-hidden="true" />
                    <span style={{ fontWeight: 500 }}>Analyzing changes…</span>
                  </div>
                  <p className="muted" style={{ marginTop: "8px", fontSize: "0.75rem" }}>
                    This typically takes 5–20 seconds depending on provider latency.
                  </p>
                </div>
                <div className="skeleton-card">
                  <div className="skeleton-line" style={{ width: "35%" }} />
                  <div className="skeleton-line" style={{ width: "90%" }} />
                  <div className="skeleton-line" style={{ width: "65%" }} />
                </div>
              </div>
            )}

            {status === "error" && (
              <ErrorState
                title="Review could not complete"
                message={error}
                onRetry={mode === "pr" ? handleSubmitPR : handleSubmitCode}
              />
            )}
          </aside>
        </div>
      </div>
    );
  }

  const centerLine = activeEvidence
    ? activeEvidence.start_line
    : activeIssue
    ? activeIssue.line
    : null;
  const centerEndLine = activeEvidence
    ? activeEvidence.end_line
    : activeIssue
    ? activeIssue.end_line || activeIssue.line
    : null;

  const groupedChanged = groupFilesByDirectory(changedFiles);

  return (
    <div className="review-page">
      <PageHeader
        title={
          review.source === "pr"
            ? `PR Review · ${(review.pr_url || "").replace("https://github.com/", "")}`
            : `Code Review · ${review.language || "Snippet"}`
        }
        subtitle={
          review.source === "pr"
            ? [review.context_metadata?.pr?.title, review.context_metadata?.pr?.author && "@" + review.context_metadata.pr.author,
               review.context_metadata?.pr?.head_branch && [review.context_metadata.pr.head_branch, review.context_metadata.pr.base_branch].join(" → "),
               review.context_metadata?.pr?.trigger === "webhook" ? "Automatic GitHub webhook" : review.context_metadata?.pr?.trigger === "manual" ? "Manual" : "",
               review.created_at && new Date(review.created_at).toLocaleString()].filter(Boolean).join(" · ")
            : "Submitted source snippet and findings."
        }
        actions={
          <>
            <ContextModeBadge mode={review.context_mode || (review.source === "pr" ? "diff_only" : "standalone")} />
            <StatusBadge status={review.status} />
            {review.commit_sha && <code className="badge">{review.commit_sha.slice(0, 7)}</code>}
            {review.pr_url && (
              <a href={review.pr_url} target="_blank" rel="noopener noreferrer" className="btn btn-secondary btn-sm">
                Open on GitHub
              </a>
            )}
            <button type="button" className="btn btn-primary btn-sm" onClick={handleStartNew}>
              + New Review
            </button>
          </>
        }
      />

      {review.source === "pr" && <p>
        {review.context_metadata?.pr?.changed_files ?? Object.keys(review.context_metadata?.files || patches || {}).length} changed files
        {review.context_metadata?.pr?.additions != null && ` (+${review.context_metadata.pr.additions} / -${review.context_metadata.pr.deletions})`}
        {" | "}{Object.keys(patches || {}).length} patches reviewed | {issues.length} findings
        {" ("}{["high", "medium", "low"].map(s => issues.filter(i => i.severity === s).length + " " + s).join(", ")}{")"}
        {" | "}{new Set((review.context_metadata?.context_references || []).map(r => r.file)).size} context files
      </p>}
      {/* Mobile panel switcher */}
      <div className="mobile-panel-switcher" role="tablist" aria-label="Workspace Panels">
        <button
          type="button"
          role="tab"
          aria-selected={mobilePanel === "files"}
          className={`filter-tab ${mobilePanel === "files" ? "is-active" : ""}`}
          onClick={() => setMobilePanel("files")}
        >
          Files
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePanel === "code"}
          className={`filter-tab ${mobilePanel === "code" ? "is-active" : ""}`}
          onClick={() => setMobilePanel("code")}
        >
          Code
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePanel === "findings"}
          className={`filter-tab ${mobilePanel === "findings" ? "is-active" : ""}`}
          onClick={() => setMobilePanel("findings")}
        >
          Findings ({filteredIssues.length})
        </button>
      </div>

      <div className={`review-workspace-grid ${navCollapsed ? "is-nav-collapsed" : ""}`}>
        {/* Left Panel: File Navigator */}
        <aside
          className={`panel workspace-panel-files ${mobilePanel === "files" ? "is-mobile-active" : ""}`}
          aria-label="Reviewed Files"
        >
          <div className="panel-head">
            {!navCollapsed && (
              <span style={{ fontWeight: 600, fontSize: "0.8125rem" }}>
                {review.source === "pr" ? `Files (${changedFiles.length})` : "Reviewed Input"}
              </span>
            )}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setNavCollapsed((c) => !c)}
              aria-label={navCollapsed ? "Expand file navigator" : "Collapse file navigator"}
            >
              {navCollapsed ? "»" : "«"}
            </button>
          </div>

          {!navCollapsed && (
            <>
              {review.source === "pr" ? (
                <div className="files-nav-list">
                  <input
                    type="text"
                    className="input"
                    style={{ marginBottom: "6px", height: "30px" }}
                    placeholder="Filter files…"
                    aria-label="Filter reviewed files"
                    value={fileSearch}
                    onChange={(e) => setFileSearch(e.target.value)}
                  />

                  <span className="detail-label" style={{ padding: "4px 4px 2px" }}>
                    Changed Files
                  </span>
                  {groupedChanged.length === 0 ? (
                    <p className="muted" style={{ padding: "6px", fontSize: "0.75rem" }}>
                      No matching changed files.
                    </p>
                  ) : (
                    groupedChanged.map(([dir, items]) => {
                      const isDirCollapsed = Boolean(dirCollapsed[dir]);
                      return (
                        <div key={dir} style={{ marginBottom: "4px" }}>
                          {dir !== "." && (
                            <button
                              type="button"
                              className="file-nav-item"
                              style={{ fontWeight: 600, color: "var(--text-secondary)" }}
                              onClick={() => setDirCollapsed((p) => ({ ...p, [dir]: !p[dir] }))}
                              aria-expanded={!isDirCollapsed}
                            >
                              <span className="file-nav-name">{isDirCollapsed ? "▸" : "▾"} {dir}</span>
                            </button>
                          )}
                          {!isDirCollapsed &&
                            items.map((item) => (
                              <button
                                key={item.filename}
                                type="button"
                                className={`file-nav-item ${activeFile === item.filename && !activeEvidence ? "is-active" : ""}`}
                                onClick={() => {
                                  setActiveFile(item.filename);
                                  setActiveEvidence(null);
                                  setActiveIssueId(null);
                                  if (item.hasPatch) setViewerMode("diff");
                                  setMobilePanel("code");
                                }}
                                title={item.filename}
                              >
                                <span className="file-nav-name">
                                  {dir === "." ? item.filename : item.filename.slice(dir.length + 1)}
                                </span>
                                {item.details?.status && <small>{item.details.status} +{item.details.additions} −{item.details.deletions}{item.details.truncated ? " (partial)" : ""} {item.details.omitted?.replaceAll("_", " ")}</small>}
                                <span className={`badge ${item.count > 0 ? "badge-warning" : ""}`}>
                                  {item.count}
                                </span>
                              </button>
                            ))}
                        </div>
                      );
                    })
                  )}

                  {contextFiles.length > 0 && (
                    <>
                      <span className="detail-label" style={{ padding: "8px 4px 2px" }}>
                        Repository Context ({contextFiles.length})
                      </span>
                      {contextFiles.map((cf) => (
                        <button
                          key={cf.filename}
                          type="button"
                          className={`file-nav-item ${activeFile === cf.filename && !activeEvidence ? "is-active" : ""}`}
                          onClick={() => {
                            setActiveFile(cf.filename);
                            setActiveEvidence(null);
                            setViewerMode("source");
                            setMobilePanel("code");
                          }}
                          title={cf.reason}
                        >
                          <span className="file-nav-name">{cf.filename}</span>
                          <span className="badge">ctx</span>
                        </button>
                      ))}
                    </>
                  )}
                </div>
              ) : (
                <div className="panel-body" style={{ display: "grid", gap: "8px", fontSize: "0.8125rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span className="muted">Language</span>
                    <span>{review.language || "Code"}</span>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span className="muted">Lines</span>
                    <span>{(review.code || "").split("\n").length}</span>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span className="muted">Findings</span>
                    <span>{issues.length}</span>
                  </div>
                </div>
              )}
            </>
          )}
        </aside>

        {/* Center Panel: Unified Code Viewer */}
        <div className={`workspace-panel-code ${mobilePanel === "code" ? "is-mobile-active" : ""}`}>
          <CodePanel
            mode={mode}
            onModeChange={setMode}
            code={review.code || ""}
            language={review.language || ""}
            onLanguageChange={setLanguage}
            onCodeChange={setCode}
            prUrl={review.pr_url || ""}
            onPrUrlChange={setPrUrl}
            readOnly={true}
            reviewSource={review.source}
            commitSha={review.commit_sha}
            patches={patches}
            activeFile={activeFile}
            onFileChange={(file) => {
              setActiveFile(file);
              setActiveEvidence(null);
              setActiveIssueId(null);
            }}
            issues={activeFile ? issues.filter((i) => (i.file || "General") === activeFile) : issues}
            activeIssue={activeIssue}
            activeLine={centerLine}
            activeEndLine={centerEndLine}
            viewerMode={viewerMode}
            onViewerModeChange={setViewerMode}
            sourceData={activeFile ? sourceCache[activeFile] : null}
            sourceLoading={sourceLoading}
            activeEvidence={activeEvidence}
            onBackFromEvidence={handleBackFromEvidence}
            loading={false}
            onSubmitCode={handleSubmitCode}
            onSubmitPR={handleSubmitPR}
            onNewReview={handleStartNew}
          />
        </div>

        {/* Right Panel: Findings, Progress & Filters */}
        <section
          className={`panel workspace-panel-findings ${mobilePanel === "findings" ? "is-mobile-active" : ""}`}
          aria-label="Review Findings"
        >
          <div className="panel-head">
            <span style={{ fontWeight: 600, fontSize: "0.8125rem" }}>
              Findings ({filteredIssues.length} / {issues.length})
            </span>
            <div style={{ display: "flex", gap: "4px", alignItems: "center" }}>
              <span className="badge badge-critical">{highCount} High</span>
              <span className="badge badge-warning">{medCount} Med</span>
              <span className="badge">{lowCount} Low</span>
            </div>
          </div>

          <div className="results-scroll">
            {(review.status === "partial" || review.status === "heuristic") && (
              <div className="coverage-notice">
                {review.status === "heuristic"
                  ? "Heuristic fallback checks ran because Gemini was unavailable. Findings cover limited local patterns."
                  : "Partial coverage: patch limits, filters, or validation reduced the analyzed scope."}
              </div>
            )}

            {/* Developer Review Progress */}
            <div className="card card-compact" style={{ display: "grid", gap: "8px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="detail-label" style={{ marginBottom: 0 }}>
                  Review Completion ({progress.pct}%)
                </span>
                <span className="muted" style={{ fontSize: "0.7rem" }}>
                  Not bug-fix verification
                </span>
              </div>
              <div className="index-progress-track">
                <div className="index-progress-fill" style={{ width: `${progress.pct}%` }} />
              </div>
              <div className="muted" style={{ display: "flex", gap: "10px", flexWrap: "wrap", fontSize: "0.75rem" }}>
                <span>Open: <strong>{progress.open}</strong></span>
                <span>Addressed: <strong>{progress.addressed}</strong></span>
                <span>Dismissed: <strong>{progress.dismissed}</strong></span>
                <span>Discussion: <strong>{progress.discussion}</strong></span>
              </div>
            </div>

            {review.source === "pr" && review.context_metadata && (
              <div className="card card-compact" style={{ display: "grid", gap: "6px", fontSize: "0.75rem" }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                  <span className="detail-label" style={{ marginBottom: 0 }}>Context &amp; Retrieval</span>
                  <ContextModeBadge mode={review.context_mode || "diff_only"} />
                </div>
                {review.context_metadata.context_included ? (
                  <div className="muted" style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
                    <span>Files: <strong>{review.context_metadata.statistics?.selected_files ?? 0}</strong></span>
                    <span>Snippets: <strong>{review.context_metadata.statistics?.selected_snippets ?? 0}</strong></span>
                    <span>Chars: <strong>{review.context_metadata.statistics?.total_chars ?? 0}</strong></span>
                  </div>
                ) : (
                  <p className="muted">
                    {review.context_metadata.fallback_reason
                      ? `Diff-only review (${review.context_metadata.fallback_reason.replace(/_/g, " ")}).`
                      : "Diff-only review."}
                  </p>
                )}
              </div>
            )}

            <div className="card card-compact">
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                <span className="detail-label" style={{ marginBottom: 0 }}>Review Summary</span>
                <StatusBadge status={review.status} />
              </div>
              <p className="summary-body" style={{ fontSize: "0.8125rem", whiteSpace: "pre-line" }}>
                {review.summary || "Summary unavailable."}
              </p>
            </div>

            {/* Search, Filters & Sort */}
            {issues.length > 0 && (
              <div className="card card-compact" style={{ display: "grid", gap: "8px" }}>
                <input
                  type="text"
                  className="input"
                  placeholder="Search findings by title, problem, or file…"
                  aria-label="Search findings"
                  value={findingSearch}
                  onChange={(e) => setFindingSearch(e.target.value)}
                />
                <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "6px" }}>
                  <select aria-label="Filter by severity" className="select" value={filterSeverity} onChange={(e) => setFilterSeverity(e.target.value)}>
                    <option value="all">All severities</option>
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Low</option>
                  </select>
                  <select aria-label="Filter by category" className="select" value={filterCategory} onChange={(e) => setFilterCategory(e.target.value)}>
                    <option value="all">All categories</option>
                    {categories.map((cat) => (
                      <option key={cat} value={cat}>{cat}</option>
                    ))}
                  </select>
                  <select aria-label="Filter by validation status" className="select" value={filterValidation} onChange={(e) => setFilterValidation(e.target.value)}>
                    <option value="all">All validation</option>
                    <option value="source_verified">Source Verified</option>
                    <option value="partially_supported">Partially Supported</option>
                    <option value="unsupported">Unsupported</option>
                    <option value="not_applicable">Not Applicable</option>
                  </select>
                  <select aria-label="Filter by review status" className="select" value={filterReviewStatus} onChange={(e) => setFilterReviewStatus(e.target.value)}>
                    <option value="all">All review statuses</option>
                    <option value="open">Open</option>
                    <option value="addressed">Addressed</option>
                    <option value="dismissed">Dismissed</option>
                    <option value="needs_discussion">Needs discussion</option>
                  </select>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap", fontSize: "0.75rem" }}>
                  {review.source === "pr" && activeFile && (
                    <label style={{ display: "inline-flex", alignItems: "center", gap: "6px", cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={scopeToFile}
                        onChange={(e) => setScopeToFile(e.target.checked)}
                      />
                      <span>Current file only</span>
                    </label>
                  )}
                  <select aria-label="Sort findings" className="select" style={{ height: "28px" }} value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
                    <option value="severity">Sort: Severity</option>
                    <option value="location">Sort: File &amp; Line</option>
                  </select>
                </div>
              </div>
            )}

            {filteredIssues.length === 0 ? (
              <EmptyState
                title={issues.length === 0 ? "No findings recorded" : "No matching findings"}
                description={
                  issues.length === 0
                    ? "No issues were recorded for the analyzed input."
                    : "Adjust your search or filter criteria to inspect findings."
                }
                action={
                  issues.length > 0 && (
                    <button type="button" className="btn btn-secondary btn-sm" onClick={resetFindingFilters}>
                      Reset Filters
                    </button>
                  )
                }
              />
            ) : (
              filteredIssues.map((issue) => (
                <IssueCard
                  key={issue.id}
                  issue={issue}
                  selected={issue.id === activeIssueId}
                  onSelect={handleSelectIssue}
                  onFeedback={updateIssueInState}
                  onStatusChange={updateIssueInState}
                  onOpenChat={setChatIssue}
                  onInspectEvidence={handleInspectEvidence}
                />
              ))
            )}
          </div>
        </section>
      </div>

      {chatIssue && (
        <AIChatDrawer
          key={chatIssue.id}
          issue={chatIssue}
          onClose={() => setChatIssue(null)}
        />
      )}
    </div>
  );
}
