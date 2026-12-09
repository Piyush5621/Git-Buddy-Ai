import { useState } from "react";
import { sendFeedback, updateIssueStatus } from "../api";
import { SeverityBadge } from "./ui";

function ValidationBadge({ status }) {
  const map = {
    source_verified: { label: "Source Verified", cls: "badge-success" },
    partially_supported: { label: "Partially Supported", cls: "badge-warning" },
    unsupported: { label: "Unsupported", cls: "badge-critical" },
    not_applicable: { label: "Not Applicable", cls: "" },
  };
  const meta = map[status] || map.not_applicable;
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}

export default function IssueCard({ issue, selected, onSelect, onFeedback, onStatusChange, onOpenChat, onInspectEvidence }) {
  const [saving, setSaving] = useState(false);
  const [savingStatus, setSavingStatus] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");

  const fixCode = issue.proposed_replacement || issue.suggested_fix;
  const reviewStatus = issue.review_status || "open";
  const reviewStatusLabels = {
    open: "Open",
    addressed: "Addressed",
    dismissed: "Dismissed",
    needs_discussion: "Needs discussion",
  };

  async function handleCopy(e) {
    e.stopPropagation();
    try {
      await navigator.clipboard.writeText(fixCode);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
    }
  }

  async function vote(e, feedback) {
    e.stopPropagation();
    onSelect(issue);
    if (saving || issue.feedback === feedback) return;
    setSaving(true);
    setError("");
    try {
      const updated = await sendFeedback(issue.id, feedback);
      onFeedback(updated);
    } catch (err) {
      setError(err.message || "Failed to save feedback.");
    } finally {
      setSaving(false);
    }
  }

  async function handleStatusChange(e) {
    e.stopPropagation();
    const nextStatus = e.target.value;
    if (savingStatus || nextStatus === (issue.review_status || "open")) return;
    setSavingStatus(true);
    setError("");
    try {
      const updated = await updateIssueStatus(issue.id, nextStatus);
      if (onStatusChange) onStatusChange(updated);
    } catch (err) {
      setError(err.message || "Failed to update status.");
    } finally {
      setSavingStatus(false);
    }
  }

  const lineLabel = issue.line
    ? issue.end_line && issue.end_line > issue.line
      ? `Lines ${issue.line}–${issue.end_line}`
      : `Line ${issue.line}`
    : "File-level";

  return (
    <article
      className={`issue-card issue-status-${reviewStatus}${selected ? " is-selected" : ""}`}
      onClick={() => onSelect(issue)}
    >
      <div className="issue-meta">
        <SeverityBadge severity={issue.severity} />
        <span className={`review-status-badge review-status-${reviewStatus}`}>
          {reviewStatusLabels[reviewStatus]}
        </span>
        <span className="badge">{issue.category}</span>
        {issue.file && <span className="badge" style={{ fontFamily: "var(--font-mono)" }}>{issue.file}</span>}
        <span className="badge">{lineLabel}</span>
        {issue.symbol_name && <code className="badge">{issue.symbol_name}</code>}
        {typeof issue.confidence === "number" && (
          <span className="muted" style={{ fontSize: "0.75rem", marginLeft: "auto" }}>
            {issue.confidence}% conf.
          </span>
        )}
      </div>

      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", alignItems: "center" }}>
        <ValidationBadge status={issue.validation_status} />
        <span className="badge">Not runtime-tested</span>
        {issue.github_comment_status && (
          <span className={`badge ${issue.github_comment_status === "posted" ? "badge-success" : issue.github_comment_status === "failed" ? "badge-critical" : ""}`}>
            GitHub inline: {issue.github_comment_status}
          </span>
        )}
      </div>

      <h3 className="problem">{issue.title || issue.problem}</h3>
      {issue.title && issue.problem !== issue.title && (
        <p className="muted" style={{ fontSize: "0.8125rem" }}>{issue.problem}</p>
      )}

      <div>
        <span className="detail-label">Why it matters</span>
        <p className="muted" style={{ fontSize: "0.8125rem" }}>{issue.why_it_matters}</p>
      </div>

      {(issue.root_cause || issue.potential_impact) && (
        <details onClick={(e) => e.stopPropagation()} style={{ fontSize: "0.8125rem" }}>
          <summary style={{ cursor: "pointer", fontWeight: 600, color: "var(--text-secondary)" }}>
            Root Cause &amp; Impact
          </summary>
          <div style={{ display: "grid", gap: "8px", marginTop: "8px" }}>
            {issue.root_cause && (
              <div>
                <span className="detail-label">Root cause</span>
                <p className="muted">{issue.root_cause}</p>
              </div>
            )}
            {issue.potential_impact && (
              <div>
                <span className="detail-label">Potential impact</span>
                <p className="muted">{issue.potential_impact}</p>
              </div>
            )}
          </div>
        </details>
      )}

      {Array.isArray(issue.supporting_evidence) && issue.supporting_evidence.length > 0 && (
        <details onClick={(e) => e.stopPropagation()} style={{ fontSize: "0.8125rem" }}>
          <summary style={{ cursor: "pointer", fontWeight: 600, color: "var(--text-secondary)" }}>
            Supporting Evidence ({issue.supporting_evidence.length})
          </summary>
          <div style={{ display: "grid", gap: "8px", marginTop: "8px" }}>
            {issue.supporting_evidence.map((ev, idx) => (
              <div
                key={idx}
                className="card card-compact"
                style={{ background: "var(--bg)", display: "grid", gap: "6px" }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ padding: "0 4px", fontFamily: "var(--font-mono)" }}
                    onClick={() => onInspectEvidence && onInspectEvidence(ev)}
                  >
                    {ev.file}:{ev.start_line}–{ev.end_line}
                  </button>
                  <span className={`badge ${ev.validation_status === "verified" ? "badge-success" : "badge-critical"}`}>
                    {ev.validation_status}
                  </span>
                </div>
                {ev.explanation && <p className="muted" style={{ fontSize: "0.75rem" }}>{ev.explanation}</p>}
                {ev.quoted_source && <pre className="fix">{ev.quoted_source}</pre>}
              </div>
            ))}
          </div>
        </details>
      )}

      <details open onClick={(e) => e.stopPropagation()} style={{ fontSize: "0.8125rem" }}>
        <summary style={{ cursor: "pointer", fontWeight: 600, color: "var(--text-secondary)" }}>
          Suggested Fix (Not runtime-tested)
        </summary>
        <div style={{ display: "grid", gap: "8px", marginTop: "8px" }}>
          {issue.original_source && (
            <div>
              <span className="detail-label">Before (Validated Source)</span>
              <pre className="fix">{issue.original_source}</pre>
            </div>
          )}
          <div>
            <div className="fix-header">
              <span className="detail-label" style={{ marginBottom: 0 }}>
                {issue.proposed_replacement ? "After (Proposed Replacement)" : "Suggested Fix"}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={handleCopy}
                aria-label="Copy suggested fix"
              >
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="fix">{fixCode}</pre>
          </div>
          {issue.fix_explanation && <p className="muted" style={{ fontSize: "0.75rem" }}>{issue.fix_explanation}</p>}
          {issue.assumptions && <p className="muted" style={{ fontSize: "0.75rem" }}>Assumptions: {issue.assumptions}</p>}
        </div>
      </details>

      <div className="card-bottom-actions">
        <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
          {onOpenChat && (
            <button
              type="button"
              className="btn btn-secondary btn-sm btn-ask-ai"
              onClick={(e) => {
                e.stopPropagation();
                onOpenChat(issue);
              }}
            >
              Ask AI
            </button>
          )}
          <select
            aria-label="Developer review status"
            className={`select issue-status-select review-status-select-${reviewStatus}`}
            style={{ height: "28px", fontSize: "0.75rem" }}
            value={issue.review_status || "open"}
            disabled={savingStatus}
            onClick={(e) => e.stopPropagation()}
            onChange={handleStatusChange}
          >
            <option value="open">Open</option>
            <option value="addressed">Addressed</option>
            <option value="dismissed">Dismissed</option>
            <option value="needs_discussion">Needs discussion</option>
          </select>
        </div>

        <div className="thumbs">
          <button
            type="button"
            className={`thumb ${issue.feedback === "up" ? "is-on" : ""}`}
            aria-label="Helpful"
            aria-pressed={issue.feedback === "up"}
            disabled={saving}
            onClick={(e) => vote(e, "up")}
            title="Helpful"
          >
            ▲
          </button>
          <button
            type="button"
            className={`thumb ${issue.feedback === "down" ? "is-on" : ""}`}
            aria-label="Not helpful"
            aria-pressed={issue.feedback === "down"}
            disabled={saving}
            onClick={(e) => vote(e, "down")}
            title="Not helpful"
          >
            ▼
          </button>
          {error && <span className="error-text" style={{ fontSize: "0.75rem" }}>{error}</span>}
        </div>
      </div>
    </article>
  );
}
