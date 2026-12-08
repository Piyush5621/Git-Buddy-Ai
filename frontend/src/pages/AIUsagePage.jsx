import { useCallback, useEffect, useState } from "react";
import { getAICredentials, getAIUsage, getAIUsageActivity, getReview } from "../api";
import { EmptyState, ErrorState, LoadingPanel, PageHeader } from "../components/ui";

const REQUEST_TYPE_LABELS = {
  standalone_review: "Standalone Review",
  diff_only_review: "Diff-Only Review",
  repository_aware_review: "Repository-Aware Review",
  ai_chat: "AI Chat",
  benchmark: "Benchmark",
  diagnostic: "Diagnostic",
};

const STATUS_BADGES = {
  success: "badge-success",
  rate_limited: "badge-warning",
  transient_error: "badge-warning",
  timeout: "badge-warning",
  interrupted: "badge-warning",
  auth_failed: "badge-critical",
  permission_denied: "badge-critical",
  model_unavailable: "badge-critical",
  invalid_response: "badge-critical",
  unavailable: "badge-critical",
};

const HEALTH_BADGES = {
  available: "badge-success",
  cooldown: "badge-warning",
  unknown: "",
  disabled: "",
  invalid: "badge-critical",
};

function fmtNum(val) {
  if (val === null || val === undefined) return "Unavailable";
  return Number(val).toLocaleString();
}

function fmtPct(val) {
  if (val === null || val === undefined) return "N/A";
  return `${(val * 100).toFixed(1)}%`;
}

function fmtWhen(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function AIUsagePage({ onOpenReview }) {
  const [period, setPeriod] = useState("7d");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [summary, setSummary] = useState(null);
  const [activity, setActivity] = useState({ total: 0, limit: 10, offset: 0, items: [] });
  const [credentials, setCredentials] = useState(null);
  const [credError, setCredError] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [lastUpdated, setLastUpdated] = useState(null);

  const [filterType, setFilterType] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [filterModel, setFilterModel] = useState("");
  const [offset, setOffset] = useState(0);
  const [openingId, setOpeningId] = useState(null);
  const pageSize = 10;

  const dateParams = useCallback(() => {
    const p = { period };
    if (period === "custom" && customStart && customEnd) {
      p.start = customStart;
      p.end = customEnd;
    }
    return p;
  }, [period, customStart, customEnd]);

  const loadAll = useCallback(async () => {
    if (period === "custom" && (!customStart || !customEnd)) {
      return;
    }
    setLoading(true);
    setError("");
    const dp = dateParams();
    try {
      const [sumData, actData] = await Promise.all([
        getAIUsage(dp),
        getAIUsageActivity({
          ...dp,
          request_type: filterType,
          status: filterStatus,
          model: filterModel,
          limit: pageSize,
          offset,
        }),
      ]);
      setSummary(sumData);
      setActivity(actData);
      setLastUpdated(new Date().toLocaleTimeString());

      if (sumData.is_platform_admin) {
        try {
          const credData = await getAICredentials(dp);
          setCredentials(credData.credentials || []);
          setCredError("");
        } catch (err) {
          setCredentials(null);
          setCredError(err.message || "Administrator credential telemetry unavailable.");
        }
      } else {
        setCredentials(null);
        setCredError("");
      }
    } catch (err) {
      setError(err.message || "Failed to load AI usage metrics.");
    } finally {
      setLoading(false);
    }
  }, [period, customStart, customEnd, dateParams, filterType, filterStatus, filterModel, offset]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  async function handleInspectReview(reviewId) {
    setOpeningId(reviewId);
    try {
      const review = await getReview(reviewId);
      onOpenReview(review);
    } catch (err) {
      setError(err.message || "Unable to open review.");
    } finally {
      setOpeningId(null);
    }
  }

  function clearFilters() {
    setFilterType("");
    setFilterStatus("");
    setFilterModel("");
    setOffset(0);
  }

  if (loading && !summary) {
    return <LoadingPanel message="Loading AI usage and monitoring metrics…" />;
  }

  if (error && !summary) {
    return (
      <ErrorState
        title="Unable to load AI usage"
        message={error}
        onRetry={loadAll}
      />
    );
  }

  const byDate = summary?.by_date || [];
  const maxDayAttempts = Math.max(1, ...byDate.map((d) => d.attempts || 0));
  const byType = summary?.by_request_type || [];
  const byModel = summary?.by_model || [];
  const hasFilters = Boolean(filterType || filterStatus || filterModel);
  const maxCredAttempts = Math.max(1, ...(credentials || []).map((c) => c.total_attempts || 0));

  return (
    <div className="ai-usage-view">
      <PageHeader
        title="AI Usage & Monitoring"
        subtitle="Track your AI consumption, activity and performance."
        actions={
          <div className="usage-toolbar">
            <select
              className="select"
              aria-label="Usage period"
              value={period}
              onChange={(e) => {
                setPeriod(e.target.value);
                setOffset(0);
              }}
            >
              <option value="today">Today</option>
              <option value="7d">Last 7 days</option>
              <option value="30d">Last 30 days</option>
              <option value="custom">Custom range</option>
            </select>
            {period === "custom" && (
              <div className="usage-custom-dates">
                <input
                  type="date"
                  className="input"
                  aria-label="Start date"
                  value={customStart}
                  onChange={(e) => {
                    setCustomStart(e.target.value);
                    setOffset(0);
                  }}
                />
                <input
                  type="date"
                  className="input"
                  aria-label="End date"
                  value={customEnd}
                  onChange={(e) => {
                    setCustomEnd(e.target.value);
                    setOffset(0);
                  }}
                />
              </div>
            )}
            <button type="button" className="btn btn-secondary" onClick={loadAll} disabled={loading}>
              {loading ? "Refreshing…" : "Refresh"}
            </button>
            {lastUpdated && (
              <span className="muted usage-updated">Updated {lastUpdated}</span>
            )}
          </div>
        }
      />

      {error && (
        <div className="alert alert-error" role="alert" style={{ marginBottom: "var(--space-4)" }}>
          {error}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card" title="User-facing reviews, chats, and benchmarks; a multi-file PR review counts as 1 logical operation.">
          <div className="kpi-top">
            <span className="kpi-label">Logical AI Operations</span>
            <span className="badge">Operations</span>
          </div>
          <div className="kpi-val">{summary?.total_logical_operations ?? 0}</div>
          <span className="kpi-sub">Multi-file PRs count as 1 logical review</span>
        </div>

        <div className="kpi-card" title="Individual Gemini SDK generation attempts, including per-file calls and retries.">
          <div className="kpi-top">
            <span className="kpi-label">Actual API Requests</span>
            <span className="badge">
              {summary?.retry_attempts ?? 0} retries
            </span>
          </div>
          <div className="kpi-val">{summary?.total_api_attempts ?? 0}</div>
          <span className="kpi-sub">
            {summary?.successful_attempts ?? 0} succeeded · {summary?.failed_attempts ?? 0} failed
          </span>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Total Known Tokens</span>
            <span className="badge">{summary?.cost_estimate?.label || "Cost estimate unavailable"}</span>
          </div>
          <div className="kpi-val">{fmtNum(summary?.total_tokens)}</div>
          <span className="kpi-sub">
            {summary?.attempts_missing_token_metadata > 0
              ? `${summary.attempts_missing_token_metadata} attempt(s) missing token metadata`
              : "Provider-reported token metadata"}
          </span>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Success Rate & Latency</span>
            <span className={`badge ${summary?.success_rate !== null && summary?.success_rate < 0.8 ? "badge-warning" : "badge-success"}`}>
              {fmtPct(summary?.success_rate)}
            </span>
          </div>
          <div className="kpi-val">
            {summary?.avg_latency_ms != null ? `${summary.avg_latency_ms} ms` : "N/A"}
          </div>
          <span className="kpi-sub">Average SDK response latency</span>
        </div>
      </div>

      <div className="analytics-grid">
        <section className="card">
          <div className="card-header-row">
            <div>
              <h2 className="card-headline">Daily Request Activity</h2>
              <p className="card-subtext">Actual Gemini API attempts grouped by day and category</p>
            </div>
            <div className="usage-legend">
              <span className="legend-dot is-reviews">Reviews</span>
              <span className="legend-dot is-chat">AI Chat</span>
              {summary?.is_platform_admin && <span className="legend-dot is-bench">Benchmarks</span>}
            </div>
          </div>

          {byDate.length === 0 ? (
            <EmptyState
              title="No AI activity in this period"
              description="Recorded Gemini reviews and AI chat attempts will appear here."
            />
          ) : (
            <div className="usage-chart" role="img" aria-label="Daily AI request activity chart">
              {byDate.map((day) => {
                const total = day.attempts || 0;
                const revH = Math.round(((day.reviews || 0) / maxDayAttempts) * 100);
                const chatH = Math.round(((day.ai_chat || 0) / maxDayAttempts) * 100);
                const benchH = Math.round((((day.benchmarks || 0) + (day.diagnostics || 0)) / maxDayAttempts) * 100);
                return (
                  <div key={day.date} className="usage-bar-col" title={`${day.date}: ${total} attempts (${day.reviews} reviews, ${day.ai_chat} chat)`}>
                    <div className="usage-bar-stack">
                      {benchH > 0 && <div className="usage-seg is-bench" style={{ height: `${Math.max(benchH, 4)}%` }} />}
                      {chatH > 0 && <div className="usage-seg is-chat" style={{ height: `${Math.max(chatH, 4)}%` }} />}
                      {revH > 0 && <div className="usage-seg is-reviews" style={{ height: `${Math.max(revH, 4)}%` }} />}
                    </div>
                    <span className="usage-bar-count">{total}</span>
                    <span className="usage-bar-date">{(day.date || "").slice(5)}</span>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="card">
          <h2 className="card-headline">Token Consumption</h2>
          <p className="card-subtext">
            Provider-reported token counts (cached tokens are reported separately and not added twice)
          </p>

          {summary?.total_api_attempts === 0 ? (
            <EmptyState
              title="No token consumption recorded"
              description="Run a code review, PR review, or AI chat question to record token usage."
            />
          ) : (
            <div className="token-grid">
              <div className="token-stat">
                <span className="muted">Input Tokens</span>
                <strong>{fmtNum(summary?.input_tokens)}</strong>
              </div>
              <div className="token-stat">
                <span className="muted">Output Tokens</span>
                <strong>{fmtNum(summary?.output_tokens)}</strong>
              </div>
              <div className="token-stat">
                <span className="muted">Thinking Tokens</span>
                <strong>{fmtNum(summary?.thinking_tokens)}</strong>
              </div>
              <div className="token-stat">
                <span className="muted">Cached Tokens</span>
                <strong>{fmtNum(summary?.cached_tokens)}</strong>
              </div>
              <div className="token-stat is-total">
                <span className="muted">Provider-Reported Total</span>
                <strong>{fmtNum(summary?.total_tokens)}</strong>
              </div>
              <div className="token-stat">
                <span className="muted">Estimated Cost</span>
                <strong>{summary?.cost_estimate?.label || "Cost estimate unavailable"}</strong>
              </div>
            </div>
          )}
        </section>
      </div>

      <div className="analytics-grid" style={{ marginTop: "var(--space-4)" }}>
        <section className="card">
          <h2 className="card-headline">Request Type Distribution</h2>
          <p className="card-subtext">Usage grouped by workflow category</p>
          {byType.length === 0 ? (
            <p className="muted">No requests recorded for the selected dates.</p>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Category</th>
                    <th>Attempts</th>
                    <th>Succeeded</th>
                    <th>Known Tokens</th>
                  </tr>
                </thead>
                <tbody>
                  {byType.map((row) => (
                    <tr key={row.request_type}>
                      <td>{REQUEST_TYPE_LABELS[row.request_type] || row.request_type}</td>
                      <td>{row.attempts}</td>
                      <td>{row.successful}</td>
                      <td>{fmtNum(row.total_tokens)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card">
          <h2 className="card-headline">Model Usage</h2>
          <p className="card-subtext">Actual Gemini models executed in this period</p>
          {byModel.length === 0 ? (
            <p className="muted">No model executions recorded for the selected dates.</p>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Requests</th>
                    <th>Success Rate</th>
                    <th>Known Tokens</th>
                    <th>Avg Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {byModel.map((m) => (
                    <tr key={m.model_name}>
                      <td><code>{m.model_name}</code></td>
                      <td>{m.attempts}</td>
                      <td>{fmtPct(m.success_rate)}</td>
                      <td>{fmtNum(m.total_tokens)}</td>
                      <td>{m.avg_latency_ms != null ? `${m.avg_latency_ms} ms` : "N/A"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      <section className="card" style={{ marginTop: "var(--space-4)" }}>
        <div className="card-header-row">
          <div>
            <h2 className="card-headline">Recent AI Activity</h2>
            <p className="card-subtext">Sanitized attempt telemetry (no prompts or repository source stored)</p>
          </div>
          <div className="usage-filters">
            <select
              className="select"
              aria-label="Filter by request type"
              value={filterType}
              onChange={(e) => {
                setFilterType(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All request types</option>
              <option value="standalone_review">Standalone Review</option>
              <option value="diff_only_review">Diff-Only Review</option>
              <option value="repository_aware_review">Repository-Aware Review</option>
              <option value="ai_chat">AI Chat</option>
              {summary?.is_platform_admin && <option value="benchmark">Benchmark</option>}
              {summary?.is_platform_admin && <option value="diagnostic">Diagnostic</option>}
            </select>

            <select
              className="select"
              aria-label="Filter by status"
              value={filterStatus}
              onChange={(e) => {
                setFilterStatus(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All statuses</option>
              <option value="success">Success</option>
              <option value="rate_limited">Rate Limited</option>
              <option value="auth_failed">Auth Failed</option>
              <option value="timeout">Timeout</option>
              <option value="transient_error">Transient Error</option>
              <option value="model_unavailable">Model Unavailable</option>
              <option value="unavailable">Unavailable</option>
            </select>

            <input
              type="text"
              className="input"
              aria-label="Filter by model"
              placeholder="Filter model…"
              value={filterModel}
              onChange={(e) => {
                setFilterModel(e.target.value);
                setOffset(0);
              }}
            />

            {hasFilters && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={clearFilters}>
                Clear filters
              </button>
            )}
          </div>
        </div>

        {activity.items.length === 0 ? (
          <EmptyState
            title={hasFilters ? "No matching AI activity" : "No AI requests recorded"}
            description={
              hasFilters
                ? "Try clearing filters or selecting a wider date range."
                : "Run a review or ask AI chat about a finding to see request logs."
            }
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Request Type</th>
                    <th>Model</th>
                    <th>Tokens</th>
                    <th>Latency</th>
                    <th>Attempt</th>
                    <th>Status</th>
                    <th>Date &amp; Time</th>
                    <th>Review</th>
                  </tr>
                </thead>
                <tbody>
                  {activity.items.map((item) => (
                    <tr key={item.attempt_id}>
                      <td>{REQUEST_TYPE_LABELS[item.request_type] || item.request_type}</td>
                      <td><code>{item.model_name}</code></td>
                      <td>{fmtNum(item.total_tokens)}</td>
                      <td>{item.latency_ms != null ? `${item.latency_ms} ms` : "N/A"}</td>
                      <td>#{item.attempt_number}</td>
                      <td>
                        <span className={`badge ${STATUS_BADGES[item.status] || ""}`}>
                          {item.status}
                        </span>
                        {item.error_code && (
                          <span className="muted" style={{ marginLeft: "6px", fontSize: "0.75rem" }}>
                            ({item.error_code})
                          </span>
                        )}
                      </td>
                      <td className="muted">{fmtWhen(item.created_at)}</td>
                      <td>
                        {item.review_id ? (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={openingId === item.review_id}
                            onClick={() => handleInspectReview(item.review_id)}
                          >
                            {openingId === item.review_id ? "Opening…" : `Review #${item.review_id}`}
                          </button>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="usage-pagination">
              <span className="muted">
                Showing {activity.offset + 1}–{Math.min(activity.offset + activity.items.length, activity.total)} of {activity.total}
              </span>
              <div style={{ display: "flex", gap: "8px" }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={offset <= 0}
                  onClick={() => setOffset(Math.max(0, offset - pageSize))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={offset + pageSize >= activity.total}
                  onClick={() => setOffset(offset + pageSize)}
                >
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </section>

      {summary?.is_platform_admin && (
        <section className="card admin-credentials-panel" style={{ marginTop: "var(--space-4)" }}>
          <h2 className="card-headline">Administrator API Credential Health</h2>
          <p className="card-subtext">
            Read-only credential telemetry. Credentials sharing the same Google project share provider quotas; health-aware selection, retries, and concurrency can produce unequal distribution.
          </p>

          {credError ? (
            <ErrorState title="Credential telemetry unavailable" message={credError} onRetry={loadAll} />
          ) : !credentials || credentials.length === 0 ? (
            <EmptyState
              title="No Gemini credentials configured"
              description="Configure GEMINI_API_KEY in the backend server environment."
            />
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Credential</th>
                    <th>Quota Group</th>
                    <th>Status</th>
                    <th>Requests</th>
                    <th>Success Rate</th>
                    <th>Known Tokens</th>
                    <th>Last Used</th>
                    <th>Cooldown / Error</th>
                  </tr>
                </thead>
                <tbody>
                  {credentials.map((cred) => {
                    const barPct = Math.round(((cred.total_attempts || 0) / maxCredAttempts) * 100);
                    return (
                      <tr key={cred.key_id}>
                        <td>
                          <strong>{cred.label}</strong>{" "}
                          <span className="muted">({cred.key_id})</span>
                        </td>
                        <td><code>{cred.quota_group}</code></td>
                        <td>
                          <span className={`badge ${HEALTH_BADGES[cred.health_status] || ""}`}>
                            {cred.health_status}
                          </span>
                        </td>
                        <td>
                          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                            <span>{cred.total_attempts}</span>
                            <div className="cat-track" style={{ width: "64px" }}>
                              <div className="cat-fill" style={{ width: `${Math.max(barPct, cred.total_attempts ? 8 : 0)}%` }} />
                            </div>
                          </div>
                        </td>
                        <td>{fmtPct(cred.success_rate)}</td>
                        <td>{fmtNum(cred.total_tokens)}</td>
                        <td className="muted">{fmtWhen(cred.last_used_at)}</td>
                        <td className="muted">
                          {cred.cooldown_until ? `Until ${fmtWhen(cred.cooldown_until)}` : cred.last_error_category || "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
