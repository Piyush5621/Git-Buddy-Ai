import { useCallback, useEffect, useState } from "react";
import { getDashboardStats, getReview } from "../api";
import { EmptyState, ErrorState, LoadingPanel, PageHeader, StatusBadge } from "../components/ui";

function formatWhen(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function DashboardPage({ onOpenReview, onNavigateToReview, onNavigateToAIUsage }) {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openingId, setOpeningId] = useState(null);

  const loadStats = useCallback(async (showSpinner = true) => {
    if (showSpinner) {
      setLoading(true);
      setError("");
    }
    try {
      const data = await getDashboardStats();
      setStats(data);
    } catch (err) {
      if (showSpinner) {
        setError(err.message || "Failed to load dashboard metrics.");
      }
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    async function init() {
      setLoading(true);
      setError("");
      try {
        const data = await getDashboardStats();
        if (active) setStats(data);
      } catch (err) {
        if (active) setError(err.message || "Failed to load dashboard metrics.");
      } finally {
        if (active) setLoading(false);
      }
    }
    init();
    const onFocus = () => {
      if (active) loadStats(false);
    };
    const timer = setInterval(() => { if (!document.hidden) onFocus(); }, 15000);
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(timer);
      active = false;
      window.removeEventListener("focus", onFocus);
    };
  }, [loadStats]);

  async function handleOpen(id) {
    setOpeningId(id);
    try {
      const review = await getReview(id);
      onOpenReview(review);
    } catch (err) {
      setError(err.message || "Failed to open review.");
      setOpeningId(null);
    }
  }

  if (loading) {
    return <LoadingPanel message="Loading workspace metrics…" />;
  }

  if (error || !stats) {
    return (
      <ErrorState
        title="Unable to load overview"
        message={error || "Dashboard metrics are unavailable."}
        onRetry={() => loadStats(true)}
      />
    );
  }

  const {
    total_reviews = 0,
    total_issues = 0,
    high_issues = 0,
    medium_issues = 0,
    low_issues = 0,
    pr_reviews = 0,
    code_reviews = 0,
    health_score = 100,
    categories = [],
    recent_reviews = [],
    model_name = "gemini-3.5-flash",
    github_token_configured = false,
    ai_usage_today = null,
  } = stats;

  const totalSev = high_issues + medium_issues + low_issues || 1;
  const highPct = Math.round((high_issues / totalSev) * 100);
  const medPct = Math.round((medium_issues / totalSev) * 100);
  const lowPct = Math.max(0, 100 - highPct - medPct);

  return (
    <div className="dashboard-view">
      <PageHeader
        title="Overview"
        subtitle="Workspace review activity, finding severity distribution, and recent inspections."
        actions={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => loadStats(true)}>
              Refresh
            </button>
            <button type="button" className="btn btn-primary" onClick={onNavigateToReview}>
              + New Review
            </button>
          </>
        }
      />

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Total Reviews</span>
            <span className="badge">{pr_reviews} PR · {code_reviews} Code</span>
          </div>
          <div className="kpi-val">{total_reviews}</div>
          <span className="kpi-sub">Workspace-scoped review records</span>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Total Findings</span>
            <span className={`badge ${high_issues > 0 ? "badge-critical" : ""}`}>
              {high_issues} High
            </span>
          </div>
          <div className="kpi-val">{total_issues}</div>
          <span className="kpi-sub">
            {high_issues} High · {medium_issues} Medium · {low_issues} Low
          </span>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Heuristic Score</span>
            <span className="badge">Heuristic</span>
          </div>
          <div className="kpi-val">{health_score}%</div>
          <span className="kpi-sub">Severity-weighted count of recorded findings</span>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Analysis Engine</span>
            <span className="badge badge-success">Configured</span>
          </div>
          <div className="kpi-val" style={{ fontSize: "1.05rem", fontFamily: "var(--font-mono)" }}>
            {model_name}
          </div>
          <span className="kpi-sub">
            GitHub OAuth: {github_token_configured ? "Connected" : "Not connected"}
          </span>
        </div>
      </div>

      {ai_usage_today && (
        <section className="card dashboard-ai-summary" style={{ marginBottom: "var(--space-4)" }}>
          <div className="card-header-row">
            <div>
              <h2 className="card-headline">Today&apos;s AI Usage</h2>
              <p className="card-subtext">
                {ai_usage_today.total_api_attempts} API request(s) ·{" "}
                {ai_usage_today.total_tokens != null
                  ? `${Number(ai_usage_today.total_tokens).toLocaleString()} known tokens`
                  : "Token metadata unavailable"}{" "}
                · Success rate:{" "}
                {ai_usage_today.success_rate != null
                  ? `${(ai_usage_today.success_rate * 100).toFixed(1)}%`
                  : "N/A"}
              </p>
            </div>
            {onNavigateToAIUsage && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={onNavigateToAIUsage}>
                View AI Usage →
              </button>
            )}
          </div>
        </section>
      )}

      <div className="analytics-grid">
        <section className="card">
          <h2 className="card-headline">Finding Categories</h2>
          <p className="card-subtext">Recorded findings grouped by category</p>
          <div className="category-bars">
            {categories.length > 0 ? (
              categories.map((cat) => {
                const pct = Math.round((cat.count / (total_issues || 1)) * 100);
                return (
                  <div key={cat.category} className="cat-row">
                    <div className="cat-info">
                      <span>{cat.category}</span>
                      <span className="muted">
                        {cat.count} ({pct}%)
                      </span>
                    </div>
                    <div className="cat-track">
                      <div className="cat-fill" style={{ width: `${Math.max(pct, 6)}%` }} />
                    </div>
                  </div>
                );
              })
            ) : (
              <p className="muted">No findings recorded in this workspace yet.</p>
            )}
          </div>
        </section>

        <section className="card">
          <h2 className="card-headline">Severity Distribution</h2>
          <p className="card-subtext">Breakdown across all recorded workspace findings</p>

          <div className="stacked-sev-bar" role="img" aria-label={`Severity distribution: ${high_issues} high, ${medium_issues} medium, ${low_issues} low`}>
            {high_issues > 0 && (
              <div className="seg-high" style={{ width: `${highPct}%` }} title={`High: ${high_issues}`} />
            )}
            {medium_issues > 0 && (
              <div className="seg-medium" style={{ width: `${medPct}%` }} title={`Medium: ${medium_issues}`} />
            )}
            {low_issues > 0 && (
              <div className="seg-low" style={{ width: `${lowPct}%` }} title={`Low: ${low_issues}`} />
            )}
          </div>

          <div className="sev-legend">
            <span className="legend-item">
              <span className="legend-dot dot-red" aria-hidden="true" /> High ({high_issues})
            </span>
            <span className="legend-item">
              <span className="legend-dot dot-yellow" aria-hidden="true" /> Medium ({medium_issues})
            </span>
            <span className="legend-item">
              <span className="legend-dot dot-green" aria-hidden="true" /> Low ({low_issues})
            </span>
          </div>
        </section>
      </div>

      {recent_reviews.length === 0 ? (
        <EmptyState
          title="No reviews in this workspace yet"
          description="Submit a code snippet or a public GitHub pull request URL to start your first review."
          action={
            <button type="button" className="btn btn-primary" onClick={onNavigateToReview}>
              Create First Review
            </button>
          }
        />
      ) : (
        <section className="card">
          <div style={{ marginBottom: "12px" }}>
            <h2 className="card-headline">Recent Review Activity</h2>
            <p className="card-subtext">Latest reviews from manual submissions and GitHub webhooks</p>
          </div>
          <div className="table-responsive">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Target</th>
                  <th>Provenance</th>
                  <th>Summary</th>
                  <th>Findings</th>
                  <th>Date</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {recent_reviews.map((rev) => (
                  <tr key={rev.id}>
                    <td>
                      <span className="badge">{rev.source === "pr" ? (rev.pr?.trigger === "webhook" ? "Automatic PR" : rev.pr?.trigger === "manual" ? "Manual PR" : "GitHub PR") : "Snippet"}</span>
                    </td>
                    <td>
                      {rev.pr_url ? (
                        <a href={rev.pr_url} target="_blank" rel="noopener noreferrer">
                          {rev.pr_url.replace("https://github.com/", "")} {rev.pr?.title}
                        </a>
                      ) : (
                        <span>{rev.language || "Code"}</span>
                      )}
                    </td>
                    <td>
                      <StatusBadge status={rev.status} />
                    </td>
                    <td className="summary-cell" title={rev.summary || ""}>
                      {rev.summary || "Summary unavailable."}
                    </td>
                    <td>
                      <span className={`badge ${rev.issue_count > 0 ? "badge-warning" : "badge-success"}`}>
                        {rev.issue_count}
                      </span>
                    </td>
                    <td className="muted">{formatWhen(rev.created_at)}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => handleOpen(rev.id)}
                        disabled={openingId === rev.id}
                      >
                        {openingId === rev.id ? "Opening…" : "Inspect"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
