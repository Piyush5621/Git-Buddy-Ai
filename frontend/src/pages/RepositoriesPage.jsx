import { useEffect, useMemo, useRef, useState } from "react";
import {
  getIndexingJob,
  getRepositoryFileSymbols,
  getRepositoryIndexStatus,
  listRepositoryFiles,
  listUserRepos,
  listRepositoryPulls,
  getReview,
  previewRepositoryContext,
  startRepositoryIndex,
  toggleRepoWebhook,
} from "../api";
import { EmptyState, ErrorState, LoadingPanel, PageHeader } from "../components/ui";
import { useAuth } from "../context/AuthContext";

function IndexStatusBadge({ status }) {
  const key = (status || "idle").toLowerCase();
  const map = {
    idle: { label: "Not Indexed", cls: "" },
    queued: { label: "Queued", cls: "badge-accent" },
    building: { label: "Indexing…", cls: "badge-accent" },
    running: { label: "Indexing…", cls: "badge-accent" },
    complete: { label: "Indexed", cls: "badge-success" },
    completed: { label: "Indexed", cls: "badge-success" },
    partial: { label: "Partial Index", cls: "badge-warning" },
    failed: { label: "Failed", cls: "badge-critical" },
  };
  const meta = map[key] || map.idle;
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}

function ParseStatusBadge({ status }) {
  const map = {
    parsed: { label: "Python AST", cls: "badge-accent" },
    text_only: { label: "Text Only", cls: "" },
    skipped: { label: "Skipped", cls: "badge-warning" },
    error: { label: "Parse Error", cls: "badge-critical" },
  };
  const meta = map[status] || map.text_only;
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}

export default function RepositoriesPage({ onOpenReview }) {
  const { user, loginWithGitHub } = useAuth();
  const [repos, setRepos] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [togglingId, setTogglingId] = useState(null);
  const [startingIndexId, setStartingIndexId] = useState(null);
  const [notice, setNotice] = useState("");

  const [pullRepo, setPullRepo] = useState("");
  const [pulls, setPulls] = useState([]);
  const [deliveries, setDeliveries] = useState([]);
  const [pullError, setPullError] = useState("");
  const [pullLoading, setPullLoading] = useState(false);
  useEffect(() => {
    if (!pullRepo) return;
    let active = true;
    let timer;
    let remaining = 60;
    setPulls([]);
    setDeliveries([]);
    setPullError("");
    setPullLoading(true);
    async function refresh(initial) {
      try {
        const data = await listRepositoryPulls(pullRepo, initial);
        if (!active) return;
        if (initial) setPulls(data.pulls || []);
        setDeliveries(data.deliveries);
        if (data.github_error) setPullError(data.github_error);
      } catch (err) {
        if (active) setPullError(err.message);
      } finally {
        if (active) {
          setPullLoading(false);
          if (--remaining > 0) timer = setTimeout(() => refresh(false), 10000);
        }
      }
    }
    refresh(true);
    return () => { active = false; clearTimeout(timer); };
  }, [pullRepo]);

  // Selected repository index explorer state
  const [selectedRepo, setSelectedRepo] = useState(null);
  const [indexState, setIndexState] = useState(null);
  const [indexLoading, setIndexLoading] = useState(false);
  const [indexError, setIndexError] = useState("");

  const [filesData, setFilesData] = useState({ total: 0, limit: 25, offset: 0, files: [] });
  const [fileSearch, setFileSearch] = useState("");
  const [fileStatusFilter, setFileStatusFilter] = useState("");
  const [filesLoading, setFilesLoading] = useState(false);

  const [selectedFile, setSelectedFile] = useState(null);
  const [fileDetail, setFileDetail] = useState(null);
  const [bfsDepth, setBfsDepth] = useState(1);
  const [symbolLoading, setSymbolLoading] = useState(false);

  const [ctxStartLine, setCtxStartLine] = useState("");
  const [ctxEndLine, setCtxEndLine] = useState("");
  const [ctxLoading, setCtxLoading] = useState(false);
  const [ctxPreview, setCtxPreview] = useState(null);
  const [ctxError, setCtxError] = useState("");

  const selectedRepoKeyRef = useRef("");

  useEffect(() => {
    if (user?.profile?.github_id) {
      loadRepos();
    }
  }, [user]);

  async function loadRepos() {
    setLoading(true);
    setError("");
    try {
      const data = await listUserRepos();
      setRepos(data.repositories || []);
    } catch (err) {
      setError(err.message || "Failed to load GitHub repositories.");
    } finally {
      setLoading(false);
    }
  }

  async function handleToggleWebhook(repo) {
    const enable = !repo.webhook_active;
    setTogglingId(repo.id);
    setError("");
    setNotice("");
    try {
      const res = await toggleRepoWebhook(repo.owner, repo.name, enable, repo.webhook_id);
      setRepos((prev) =>
        prev.map((r) =>
          r.id === repo.id ? { ...r, webhook_active: enable, webhook_id: res.webhook_id || null } : r
        )
      );
      setNotice(
        enable
          ? `Webhook enabled for ${repo.full_name}. Pull requests will trigger asynchronous reviews.`
          : `Webhook removed from ${repo.full_name}.`
      );
    } catch (err) {
      setError(err.message || "Failed to update repository webhook.");
    } finally {
      setTogglingId(null);
    }
  }

  async function loadFiles(owner, name, offset = 0, searchVal = fileSearch, statusVal = fileStatusFilter) {
    const targetKey = `${owner}/${name}`.toLowerCase();
    setFilesLoading(true);
    try {
      const res = await listRepositoryFiles(owner, name, {
        search: searchVal,
        parse_status: statusVal,
        limit: 25,
        offset,
      });
      if (selectedRepoKeyRef.current !== targetKey) return;
      setFilesData(res);
    } catch {
    } finally {
      if (selectedRepoKeyRef.current === targetKey) {
        setFilesLoading(false);
      }
    }
  }

  async function openExplorer(repo) {
    const key = repo.full_name.toLowerCase();
    selectedRepoKeyRef.current = key;
    setSelectedRepo(repo);
    setSelectedFile(null);
    setFileDetail(null);
    setIndexError("");
    setIndexLoading(true);
    try {
      const statusRes = await getRepositoryIndexStatus(repo.owner, repo.name);
      if (selectedRepoKeyRef.current !== key) return;
      setIndexState(statusRes);
      if (statusRes.repository?.active_index) {
        await loadFiles(repo.owner, repo.name, 0, "", "");
      } else {
        setFilesData({ total: 0, limit: 25, offset: 0, files: [] });
      }
    } catch (err) {
      if (selectedRepoKeyRef.current === key) {
        setIndexError(err.message || "Unable to load index status.");
        setIndexState(null);
      }
    } finally {
      if (selectedRepoKeyRef.current === key) {
        setIndexLoading(false);
      }
    }
  }

  async function handleStartIndex(repo) {
    setStartingIndexId(repo.id);
    setError("");
    setNotice("");
    setIndexError("");
    try {
      const res = await startRepositoryIndex(repo.owner, repo.name);
      const nextStatus = res.repository?.indexing_status || "queued";
      setRepos((prev) =>
        prev.map((r) => (r.id === repo.id ? { ...r, indexing_status: nextStatus } : r))
      );
      selectedRepoKeyRef.current = repo.full_name.toLowerCase();
      setSelectedRepo(repo);
      setIndexState({ repository: res.repository, latest_job: res.job });
      setNotice(
        res.already_active
          ? `Indexing is already in progress for ${repo.full_name}.`
          : `Queued repository indexing for ${repo.full_name}.`
      );
    } catch (err) {
      setError(err.message || "Failed to start repository indexing.");
    } finally {
      setStartingIndexId(null);
    }
  }

  async function handleSelectFile(fileOrId, nextDepth = bfsDepth) {
    if (!selectedRepo) return;
    const key = selectedRepo.full_name.toLowerCase();
    const fileId = typeof fileOrId === "object" ? fileOrId.id : fileOrId;
    setSelectedFile(typeof fileOrId === "object" ? fileOrId : { id: fileId });
    setSymbolLoading(true);
    setCtxPreview(null);
    setCtxError("");
    setCtxStartLine("");
    setCtxEndLine("");
    try {
      const detail = await getRepositoryFileSymbols(
        selectedRepo.owner,
        selectedRepo.name,
        fileId,
        nextDepth
      );
      if (selectedRepoKeyRef.current !== key) return;
      setFileDetail(detail);
    } catch (err) {
      if (selectedRepoKeyRef.current === key) {
        setIndexError(err.message || "Failed to load file symbols.");
      }
    } finally {
      if (selectedRepoKeyRef.current === key) {
        setSymbolLoading(false);
      }
    }
  }

  async function handlePreviewContext(e) {
    e.preventDefault();
    if (!selectedRepo || !fileDetail) return;
    setCtxLoading(true);
    setCtxError("");
    try {
      const payload = {
        file_id: fileDetail.id,
        commit_sha: activeIndex?.commit_sha || undefined,
        max_depth: bfsDepth,
      };
      if (ctxStartLine.trim()) {
        payload.start_line = Number(ctxStartLine);
        payload.end_line = Number(ctxEndLine.trim() || ctxStartLine);
      }
      const res = await previewRepositoryContext(selectedRepo.owner, selectedRepo.name, payload);
      setCtxPreview(res);
    } catch (err) {
      setCtxError(err.message || "Failed to retrieve repository context.");
      setCtxPreview(null);
    } finally {
      setCtxLoading(false);
    }
  }

  // Bounded status polling only while an indexing job is queued or running
  const activeJobId =
    indexState?.latest_job && ["queued", "running"].includes(indexState.latest_job.status)
      ? indexState.latest_job.id
      : null;

  useEffect(() => {
    if (!activeJobId || !selectedRepo) return;
    const key = selectedRepo.full_name.toLowerCase();
    const timer = setInterval(async () => {
      try {
        const job = await getIndexingJob(activeJobId);
        if (selectedRepoKeyRef.current !== key) return;
        setIndexState((prev) => (prev ? { ...prev, latest_job: job } : prev));
        if (!["queued", "running"].includes(job.status)) {
          const fresh = await getRepositoryIndexStatus(selectedRepo.owner, selectedRepo.name);
          if (selectedRepoKeyRef.current !== key) return;
          setIndexState(fresh);
          setRepos((prev) =>
            prev.map((r) =>
              r.full_name.toLowerCase() === key
                ? {
                    ...r,
                    indexing_status: fresh.repository?.indexing_status || job.status,
                    last_indexed_commit: fresh.repository?.last_indexed_commit || "",
                  }
                : r
            )
          );
          if (fresh.repository?.active_index) {
            await loadFiles(selectedRepo.owner, selectedRepo.name, 0, fileSearch, fileStatusFilter);
          }
        }
      } catch {
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [activeJobId, selectedRepo, fileSearch, fileStatusFilter]);

  const filteredRepos = useMemo(() => {
    const q = search.trim().toLowerCase();
    return repos.filter((r) => {
      if (filter === "active" && !r.webhook_active) return false;
      if (filter === "inactive" && r.webhook_active) return false;
      if (!q) return true;
      return (
        r.full_name.toLowerCase().includes(q) ||
        (r.description && r.description.toLowerCase().includes(q)) ||
        (r.language && r.language.toLowerCase().includes(q))
      );
    });
  }, [repos, search, filter]);

  const activeCount = repos.filter((r) => r.webhook_active).length;
  const activeIndex = indexState?.repository?.active_index || null;
  const latestJob = indexState?.latest_job || null;

  return (
    <div className="repositories-view">
      <PageHeader
        title="Repositories"
        subtitle="Manage GitHub webhooks and inspect Python AST repository indexes."
        actions={
          user?.profile?.github_id && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={loadRepos}
              disabled={loading}
            >
              {loading ? "Refreshing…" : "Refresh"}
            </button>
          )
        }
      />

      {notice && (
        <div className="toast-banner" role="status">
          {notice}
        </div>
      )}

      {!user?.profile?.github_id ? (
        <EmptyState
          title="Connect GitHub to manage and index repositories"
          description="You are currently in a local demo session. Sign in with GitHub OAuth to discover accessible repositories, install webhooks, and build Python AST indexes."
          action={
            <button type="button" className="btn btn-primary" onClick={loginWithGitHub}>
              Sign in with GitHub
            </button>
          }
        />
      ) : loading ? (
        <LoadingPanel message="Fetching accessible repositories from GitHub…" />
      ) : error && repos.length === 0 ? (
        <ErrorState title="Unable to load repositories" message={error} onRetry={loadRepos} />
      ) : (
        <>
          {error && (
            <div className="landing-error-notice" role="alert" style={{ marginBottom: "16px" }}>
              {error}
            </div>
          )}

          <div className="toolbar">
            <div className="filter-tabs" role="tablist" aria-label="Repository webhook filter">
              <button
                type="button"
                role="tab"
                aria-selected={filter === "all"}
                className={`filter-tab ${filter === "all" ? "is-active" : ""}`}
                onClick={() => setFilter("all")}
              >
                All ({repos.length})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={filter === "active"}
                className={`filter-tab ${filter === "active" ? "is-active" : ""}`}
                onClick={() => setFilter("active")}
              >
                Webhook Active ({activeCount})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={filter === "inactive"}
                className={`filter-tab ${filter === "inactive" ? "is-active" : ""}`}
                onClick={() => setFilter("inactive")}
              >
                Not Configured ({repos.length - activeCount})
              </button>
            </div>

            <div className="search-field">
              <label htmlFor="repo-search" className="sr-only">
                Search repositories
              </label>
              <input
                id="repo-search"
                type="text"
                className="input"
                placeholder="Search by repository or language…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              {search && (
                <button
                  type="button"
                  className="search-clear-btn"
                  onClick={() => setSearch("")}
                  aria-label="Clear search"
                >
                  ✕
                </button>
              )}
            </div>
          </div>

          {filteredRepos.length === 0 ? (
            <EmptyState
              title="No matching repositories"
              description={
                search
                  ? `No accessible repositories matched "${search}".`
                  : "No repositories match the selected filter."
              }
            />
          ) : (
            <section className="card" style={{ marginBottom: "20px" }}>
              <div className="table-responsive">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Repository</th>
                      <th>Visibility</th>
                      <th>Language</th>
                      <th>Webhook</th>
                      <th>Index Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRepos.map((repo) => {
                      const isToggling = togglingId === repo.id;
                      const isStarting = startingIndexId === repo.id;
                      const isBusy = ["queued", "building", "running"].includes(repo.indexing_status);
                      return (
                        <tr key={repo.id}>
                          <td>
                            <div style={{ fontWeight: 600 }}>
                              <a href={repo.html_url} target="_blank" rel="noopener noreferrer">
                                {repo.full_name}
                              </a>
                            </div>
                            <div className="muted" style={{ fontSize: "0.75rem" }}>
                              {repo.owner} · {repo.default_branch}
                            </div>
                          </td>
                          <td>
                            <span className="badge">{repo.private ? "Private" : "Public"}</span>
                          </td>
                          <td className="muted">{repo.language || "—"}</td>
                          <td>
                            <span className={`badge ${repo.webhook_active ? "badge-success" : ""}`}>
                              {repo.startup_managed
                                ? "Server-managed"
                                : repo.webhook_active
                                ? "Configured"
                                : "Not configured"}
                            </span>
                          </td>
                          <td>
                            <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                              <IndexStatusBadge status={repo.indexing_status} />
                              {repo.last_indexed_commit && (
                                <code style={{ fontSize: "0.7rem" }}>
                                  {repo.last_indexed_commit.slice(0, 7)}
                                </code>
                              )}
                            </div>
                          </td>
                          <td>
                            <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                onClick={() => handleStartIndex(repo)}
                                disabled={isStarting || isBusy}
                              >
                                {isStarting
                                  ? "Starting…"
                                  : isBusy
                                  ? "Indexing…"
                                  : repo.last_indexed_commit
                                  ? "Re-index"
                                  : "Index Repository"}
                              </button>
                              {repo.webhook_active && <button type="button" className="btn btn-secondary btn-sm"
                                onClick={() => setPullRepo(repo.full_name)}>Pull requests</button>}
                              {repo.indexing_status && repo.indexing_status !== "idle" && (
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => openExplorer(repo)}
                                >
                                  Explore
                                </button>
                              )}
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleToggleWebhook(repo)}
                                disabled={isToggling || repo.startup_managed}
                              >
                                {repo.startup_managed
                                  ? "Managed"
                                  : isToggling
                                  ? "Updating…"
                                  : repo.webhook_active
                                  ? "Disable Hook"
                                  : "Enable Hook"}
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {pullRepo && <section className="card" aria-label="Repository pull requests">
            <h2>Pull requests · {pullRepo}</h2>
            {pullLoading && <p>Loading pull requests...</p>}
            {pullError && <p role="alert">{pullError}</p>}
            {!pullLoading && !pullError && !pulls.length && !deliveries.length && <p>No pull requests found.</p>}
            {[...new Set([...deliveries.map(d => d.number), ...pulls.map(pr => pr.number)])].map(number => {
              const revisions = deliveries.filter(d => d.number === number);
              const pr = pulls.find(p => p.number === number) || revisions[0];
              return <article className="panel-body" key={number}>
                <a href={`https://github.com/${pullRepo}/pull/${number}`} target="_blank" rel="noreferrer">#{number} {pr.title} ↗</a>
                <p>{[pr.state, pr.author && "@" + pr.author, pr.head_branch && pr.head_branch + " → " + pr.base_branch].filter(Boolean).join(" · ")}</p>
                {!revisions.length && <p>No automatic review delivery recorded.</p>}
                {revisions.map((d, index) => <div key={index}>
                  <strong>{(d.stage || "running").replaceAll("_", " ")}</strong> {d.reason && d.reason !== "waiting_for_index" && " · " + d.reason}
                  {d.review_id && <> · {d.review_status} · <code>{d.commit.slice(0, 7)}</code> · {new Date(d.reviewed_at).toLocaleString()} · {d.findings} findings ({d.high} high, {d.medium} medium, {d.low} low)
                    {" "}<button className="btn btn-secondary btn-sm" onClick={async () => {
                      try { onOpenReview(await getReview(d.review_id)); } catch (err) { setPullError(err.message); }
                    }}>Inspect review</button></>}
                  {d.reason === "comment_access_denied" && <p>Reconnect GitHub with permission to comment on this repository.</p>}
                  {d.reason === "comment_unconfirmed" && <p>Check the PR conversation for the GitBuddy comment.</p>}
                </div>)}
              </article>;
            })}
          </section>}

          {selectedRepo && (
            <section className="card" aria-label="Repository Index Explorer">
              <div className="page-header" style={{ marginBottom: "16px" }}>
                <div>
                  <h2 className="card-headline">
                    Index Explorer · {selectedRepo.full_name}
                  </h2>
                  <p className="card-subtext">
                    {activeIndex
                      ? `Commit ${activeIndex.commit_sha.slice(0, 7)} (${activeIndex.branch}) · ${
                          activeIndex.status === "partial"
                            ? "Partial coverage (file limits, tree truncation, or parse errors applied)"
                            : "Complete within configured eligibility policy"
                        }`
                      : "No completed index published yet."}
                  </p>
                </div>
                <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                  {activeIndex && <IndexStatusBadge status={activeIndex.status} />}
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => {
                      selectedRepoKeyRef.current = "";
                      setSelectedRepo(null);
                      setIndexState(null);
                    }}
                  >
                    Close
                  </button>
                </div>
              </div>

              {indexLoading ? (
                <LoadingPanel message="Loading repository index status…" />
              ) : (
                <>
                  {indexError && (
                    <div className="landing-error-notice" role="alert" style={{ marginBottom: "12px" }}>
                      {indexError}
                    </div>
                  )}

                  {latestJob && ["queued", "running"].includes(latestJob.status) && (
                    <div className="card card-compact" style={{ marginBottom: "16px", background: "var(--bg)" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: "6px" }}>
                        <span style={{ fontWeight: 600 }}>
                          {latestJob.status === "queued" ? "Queued for worker…" : "Indexing repository…"}
                        </span>
                        <span className="muted">
                          {latestJob.processed_files} / {latestJob.eligible_files || "?"} files ({latestJob.progress_percent}%)
                        </span>
                      </div>
                      <div className="index-progress-track">
                        <div
                          className="index-progress-fill"
                          style={{ width: `${latestJob.progress_percent}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {latestJob && latestJob.status === "failed" && (
                    <div className="landing-error-notice" role="alert" style={{ marginBottom: "16px" }}>
                      Latest indexing job failed: {latestJob.error_message || "Unknown error"}.
                      {activeIndex ? " Previous usable index remains active." : ""}
                    </div>
                  )}

                  {activeIndex && (
                    <>
                      <div className="explorer-stats-row">
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Eligible Files</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>{activeIndex.eligible_files}</div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Python Parsed</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>{activeIndex.parsed_python_files}</div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Text Only</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>{activeIndex.text_indexed_files}</div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Functions</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>{activeIndex.function_count}</div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Classes</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>{activeIndex.class_count}</div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Skipped / Failed</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>
                            {activeIndex.skipped_files} / {activeIndex.failed_files}
                          </div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Dependencies</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>
                            {activeIndex.resolved_dependencies ?? 0}
                          </div>
                        </div>
                        <div className="explorer-stat-box">
                          <div className="kpi-label">Unresolved Imports</div>
                          <div style={{ fontWeight: 600, fontSize: "1.1rem" }}>
                            {activeIndex.unresolved_imports ?? 0}
                          </div>
                        </div>
                      </div>

                      <div
                        className="card card-compact"
                        style={{
                          marginBottom: "16px",
                          background: "var(--bg)",
                          display: "flex",
                          gap: "16px",
                          flexWrap: "wrap",
                          fontSize: "0.75rem",
                        }}
                      >
                        <span>Total eligible: <strong>{activeIndex.eligible_files}</strong></span>
                        <span>New files: <strong>{activeIndex.new_files ?? 0}</strong></span>
                        <span>Modified files: <strong>{activeIndex.modified_files ?? 0}</strong></span>
                        <span>Unchanged reused: <strong>{activeIndex.unchanged_reused_files ?? 0}</strong></span>
                        <span>Deleted files: <strong>{activeIndex.deleted_files ?? 0}</strong></span>
                        <span>Files downloaded: <strong>{activeIndex.files_downloaded ?? 0}</strong></span>
                      </div>

                      <div className="explorer-grid">
                        <div className="panel">
                          <div className="panel-head" style={{ gap: "8px", flexWrap: "wrap" }}>
                            <input
                              type="text"
                              className="input"
                              style={{ flex: 1, minWidth: "140px" }}
                              placeholder="Filter file path…"
                              aria-label="Filter indexed file paths"
                              value={fileSearch}
                              onChange={(e) => {
                                const val = e.target.value;
                                setFileSearch(val);
                                loadFiles(selectedRepo.owner, selectedRepo.name, 0, val, fileStatusFilter);
                              }}
                            />
                            <select
                              className="select"
                              aria-label="Filter by parse status"
                              value={fileStatusFilter}
                              onChange={(e) => {
                                const val = e.target.value;
                                setFileStatusFilter(val);
                                loadFiles(selectedRepo.owner, selectedRepo.name, 0, fileSearch, val);
                              }}
                            >
                              <option value="">All files</option>
                              <option value="parsed">Python AST</option>
                              <option value="text_only">Text Only</option>
                              <option value="error">Parse Error</option>
                            </select>
                          </div>

                          <div className="files-nav-list">
                            {filesLoading ? (
                              <p className="muted" style={{ padding: "12px" }}>Loading files…</p>
                            ) : filesData.files.length === 0 ? (
                              <p className="muted" style={{ padding: "12px" }}>No matching indexed files.</p>
                            ) : (
                              filesData.files.map((f) => (
                                <button
                                  key={f.id}
                                  type="button"
                                  className={`file-nav-item ${selectedFile?.id === f.id ? "is-active" : ""}`}
                                  onClick={() => handleSelectFile(f)}
                                >
                                  <span className="file-nav-name" title={f.path}>{f.path}</span>
                                  <span style={{ display: "inline-flex", gap: "4px", alignItems: "center" }}>
                                    <ParseStatusBadge status={f.parse_status} />
                                    {f.symbol_count > 0 && <span className="badge">{f.symbol_count}</span>}
                                  </span>
                                </button>
                              ))
                            )}
                          </div>

                          {filesData.total > filesData.limit && (
                            <div className="panel-footer">
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={filesData.offset === 0}
                                onClick={() =>
                                  loadFiles(
                                    selectedRepo.owner,
                                    selectedRepo.name,
                                    Math.max(0, filesData.offset - filesData.limit),
                                    fileSearch,
                                    fileStatusFilter
                                  )
                                }
                              >
                                Prev
                              </button>
                              <span className="muted" style={{ fontSize: "0.75rem" }}>
                                {filesData.offset + 1}–{Math.min(filesData.offset + filesData.limit, filesData.total)} of {filesData.total}
                              </span>
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={filesData.offset + filesData.limit >= filesData.total}
                                onClick={() =>
                                  loadFiles(
                                    selectedRepo.owner,
                                    selectedRepo.name,
                                    filesData.offset + filesData.limit,
                                    fileSearch,
                                    fileStatusFilter
                                  )
                                }
                              >
                                Next
                              </button>
                            </div>
                          )}
                        </div>

                        <div className="panel">
                          <div className="panel-head">
                            <span style={{ fontWeight: 600, fontSize: "0.8125rem", fontFamily: "var(--font-mono)" }}>
                              {fileDetail ? fileDetail.path : "Select a file to inspect symbols"}
                            </span>
                            {fileDetail && <ParseStatusBadge status={fileDetail.parse_status} />}
                          </div>

                          {symbolLoading ? (
                            <div className="panel-body">
                              <p className="muted">Loading extracted symbols…</p>
                            </div>
                          ) : !fileDetail ? (
                            <div className="panel-body">
                              <p className="muted">
                                Choose an indexed file on the left to inspect its language metadata, Python AST symbols, imports, and call expressions.
                              </p>
                            </div>
                          ) : (
                            <div style={{ maxHeight: "60vh", overflowY: "auto" }}>
                              <div className="panel-body" style={{ borderBottom: "1px solid var(--border)", display: "flex", gap: "12px", flexWrap: "wrap", fontSize: "0.75rem" }}>
                                <span>Language: <strong>{fileDetail.language || "text"}</strong></span>
                                <span>Lines: <strong>{fileDetail.line_count}</strong></span>
                                <span>Size: <strong>{fileDetail.size_bytes.toLocaleString()} B</strong></span>
                                {fileDetail.ast_metadata?.imports && (
                                  <span>Imports: <strong>{fileDetail.ast_metadata.imports.length}</strong></span>
                                )}
                                {fileDetail.ast_metadata?.calls && (
                                  <span>Calls: <strong>{fileDetail.ast_metadata.calls.length}</strong></span>
                                )}
                              </div>

                              {fileDetail.parse_error && (
                                <div className="coverage-notice" style={{ margin: "12px" }}>
                                  {fileDetail.parse_error}
                                </div>
                              )}

                              {fileDetail.symbols && fileDetail.symbols.length > 0 ? (
                                <div>
                                  {fileDetail.symbols.map((sym) => (
                                    <div key={sym.id} className="symbol-row">
                                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                                        <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                                          <span className="badge badge-accent">{sym.symbol_type}</span>
                                          <code style={{ fontWeight: 600 }}>{sym.qualified_name}</code>
                                        </div>
                                        <span className="muted" style={{ fontSize: "0.75rem", fontFamily: "var(--font-mono)" }}>
                                          L{sym.start_line}–L{sym.end_line}
                                        </span>
                                      </div>
                                      {sym.signature && (
                                        <code className="muted" style={{ fontSize: "0.75rem" }}>
                                          {sym.signature}
                                        </code>
                                      )}
                                      {sym.metadata?.decorators?.length > 0 && (
                                        <div className="muted" style={{ fontSize: "0.7rem" }}>
                                          Decorators: {sym.metadata.decorators.map((d) => `@${d}`).join(", ")}
                                        </div>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              ) : (
                                <div className="panel-body">
                                  <p className="muted">
                                    {fileDetail.parse_status === "text_only"
                                      ? "Indexed as text only. Structural AST parsing applies only to Python files."
                                      : "No Python functions or classes found in this file."}
                                  </p>
                                </div>
                              )}

                              {fileDetail.parse_status === "parsed" && (
                                <div className="panel-body" style={{ borderTop: "1px solid var(--border)", display: "grid", gap: "14px" }}>
                                  <div>
                                    <span className="detail-label">Dependencies ({(fileDetail.dependencies || []).length})</span>
                                    {fileDetail.dependencies && fileDetail.dependencies.length > 0 ? (
                                      <div style={{ display: "grid", gap: "6px" }}>
                                        {fileDetail.dependencies.map((dep, i) => (
                                          <div key={i} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap", fontSize: "0.75rem" }}>
                                            <button
                                              type="button"
                                              className="btn btn-ghost btn-sm"
                                              style={{ padding: "0 6px", fontFamily: "var(--font-mono)" }}
                                              onClick={() => handleSelectFile(dep.file_id)}
                                            >
                                              {dep.path}
                                            </button>
                                            <span className="muted">
                                              via <code>{dep.import_name}</code> (L{dep.source_line})
                                              {dep.symbol_references?.length > 0
                                                ? ` · ${dep.symbol_references.map((r) => `${r.caller}→${r.target_symbol}`).join(", ")}`
                                                : ""}
                                            </span>
                                          </div>
                                        ))}
                                      </div>
                                    ) : (
                                      <p className="muted" style={{ fontSize: "0.75rem" }}>No local repository imports resolved.</p>
                                    )}
                                  </div>

                                  <div>
                                    <span className="detail-label">Used By ({(fileDetail.used_by || []).length})</span>
                                    {fileDetail.used_by && fileDetail.used_by.length > 0 ? (
                                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                                        {fileDetail.used_by.map((dep, i) => (
                                          <button
                                            key={i}
                                            type="button"
                                            className="btn btn-secondary btn-sm"
                                            style={{ fontFamily: "var(--font-mono)" }}
                                            onClick={() => handleSelectFile(dep.file_id)}
                                          >
                                            {dep.path}
                                          </button>
                                        ))}
                                      </div>
                                    ) : (
                                      <p className="muted" style={{ fontSize: "0.75rem" }}>No indexed files import this file.</p>
                                    )}
                                  </div>

                                  <div>
                                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                                      <span className="detail-label" style={{ marginBottom: 0 }}>
                                        Related Files (BFS · {(fileDetail.related_files || []).length})
                                      </span>
                                      <select
                                        aria-label="BFS traversal depth"
                                        className="select"
                                        style={{ height: "26px", fontSize: "0.75rem" }}
                                        value={bfsDepth}
                                        onChange={(e) => {
                                          const nextD = Number(e.target.value);
                                          setBfsDepth(nextD);
                                          handleSelectFile(fileDetail.id, nextD);
                                        }}
                                      >
                                        <option value={1}>Depth 1</option>
                                        <option value={2}>Depth 2</option>
                                      </select>
                                    </div>
                                    {fileDetail.related_files && fileDetail.related_files.length > 0 ? (
                                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                                        {fileDetail.related_files.map((rf) => (
                                          <button
                                            key={rf.file_id}
                                            type="button"
                                            className="btn btn-secondary btn-sm"
                                            style={{ fontFamily: "var(--font-mono)" }}
                                            onClick={() => handleSelectFile(rf.file_id)}
                                          >
                                            {rf.path} (d={rf.depth})
                                          </button>
                                        ))}
                                      </div>
                                    ) : (
                                      <p className="muted" style={{ fontSize: "0.75rem" }}>No related files at depth {bfsDepth}.</p>
                                    )}
                                  </div>

                                  {fileDetail.ast_metadata?.imports?.length > 0 && (
                                    <div>
                                      <span className="detail-label">Extracted Imports ({fileDetail.ast_metadata.imports.length})</span>
                                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                                        {fileDetail.ast_metadata.imports.slice(0, 20).map((imp, idx) => (
                                          <code key={idx} className="badge">
                                            {imp.kind === "from"
                                              ? `${".".repeat(imp.level || 0)}${imp.module}`
                                              : imp.module}
                                          </code>
                                        ))}
                                      </div>
                                    </div>
                                  )}
                                </div>
                              )}

                              <div className="panel-body" style={{ borderTop: "1px solid var(--border)", display: "grid", gap: "12px" }}>
                                <div>
                                  <span className="detail-label">Context Preview (Structural RAG)</span>
                                  <p className="muted" style={{ fontSize: "0.75rem" }}>
                                    Retrieve prioritized code snippets for a symbol or line range without calling Gemini.
                                  </p>
                                </div>

                                <form onSubmit={handlePreviewContext} style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
                                  {fileDetail.symbols && fileDetail.symbols.length > 0 && (
                                    <select
                                      aria-label="Select symbol for context preview"
                                      className="select"
                                      defaultValue=""
                                      onChange={(e) => {
                                        const sym = fileDetail.symbols.find((s) => String(s.id) === e.target.value);
                                        if (sym) {
                                          setCtxStartLine(String(sym.start_line));
                                          setCtxEndLine(String(sym.end_line));
                                        }
                                      }}
                                    >
                                      <option value="">Select symbol (optional)…</option>
                                      {fileDetail.symbols.map((s) => (
                                        <option key={s.id} value={s.id}>
                                          {s.qualified_name} (L{s.start_line}–L{s.end_line})
                                        </option>
                                      ))}
                                    </select>
                                  )}
                                  <input
                                    type="number"
                                    min="1"
                                    className="input"
                                    style={{ width: "96px" }}
                                    placeholder="Start line"
                                    aria-label="Context start line"
                                    value={ctxStartLine}
                                    onChange={(e) => setCtxStartLine(e.target.value)}
                                  />
                                  <input
                                    type="number"
                                    min="1"
                                    className="input"
                                    style={{ width: "96px" }}
                                    placeholder="End line"
                                    aria-label="Context end line"
                                    value={ctxEndLine}
                                    onChange={(e) => setCtxEndLine(e.target.value)}
                                  />
                                  <button type="submit" className="btn btn-primary btn-sm" disabled={ctxLoading}>
                                    {ctxLoading ? "Retrieving…" : "Preview Context"}
                                  </button>
                                </form>

                                {ctxError && <p className="error-text" style={{ fontSize: "0.75rem" }}>{ctxError}</p>}

                                {ctxPreview && (
                                  <div className="ctx-preview-results" style={{ display: "grid", gap: "10px" }}>
                                    {(ctxPreview.status === "partial" || ctxPreview.status === "index_mismatch" || ctxPreview.status === "context_unavailable") && (
                                      <div className="coverage-notice">
                                        Context status: <strong>{ctxPreview.status}</strong> (commit {ctxPreview.commit_sha?.slice(0, 7) || "none"}).
                                      </div>
                                    )}
                                    <div style={{ display: "flex", gap: "12px", flexWrap: "wrap", fontSize: "0.75rem" }} className="muted">
                                      <span>Commit: <code>{ctxPreview.commit_sha?.slice(0, 7)}</code></span>
                                      <span>Files: <strong>{ctxPreview.statistics?.selected_files}</strong></span>
                                      <span>Snippets: <strong>{ctxPreview.statistics?.selected_snippets}</strong></span>
                                      <span>Lines: <strong>{ctxPreview.statistics?.total_lines}</strong></span>
                                      <span>Chars: <strong>{ctxPreview.statistics?.total_chars}</strong></span>
                                      <span>Omitted: <strong>{ctxPreview.statistics?.omitted_snippets}</strong></span>
                                      <span>Time: <strong>{ctxPreview.statistics?.duration_ms} ms</strong></span>
                                    </div>
                                    {(ctxPreview.context || []).map((snip, idx) => (
                                      <div key={idx} className="card card-compact" style={{ background: "var(--bg)", display: "grid", gap: "6px" }}>
                                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap", fontSize: "0.75rem" }}>
                                          <div style={{ display: "flex", gap: "6px", alignItems: "center", flexWrap: "wrap" }}>
                                            <span className="badge badge-accent">P{snip.priority}</span>
                                            <code style={{ fontWeight: 600 }}>{snip.file}:{snip.start_line}–{snip.end_line}</code>
                                            {snip.symbol && <span className="badge">{snip.symbol}</span>}
                                            {snip.truncated && <span className="badge badge-warning">Truncated</span>}
                                          </div>
                                          <span className="muted">{snip.reason}</span>
                                        </div>
                                        <pre className="fix">{snip.source}</pre>
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            </div>
                          )}
                        </div>
                      </div>
                    </>
                  )}
                </>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
