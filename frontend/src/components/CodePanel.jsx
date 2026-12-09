import { useEffect, useMemo, useRef, useState } from "react";
import DiffViewer from "./DiffViewer";

const LANGUAGES = ["Python", "JavaScript", "Java", "C++", "PHP", "Other"];
const LINE_HEIGHT = 23;

function severityByLine(issues) {
  const rank = { high: 3, medium: 2, low: 1 };
  const map = {};
  (issues || []).forEach((issue) => {
    if (!issue.line) return;
    const current = map[issue.line];
    if (!current || rank[issue.severity] > rank[current]) {
      map[issue.line] = issue.severity;
    }
  });
  return map;
}

export default function CodePanel({
  mode,
  onModeChange,
  code,
  language,
  onLanguageChange,
  onCodeChange,
  prUrl,
  onPrUrlChange,
  readOnly,
  reviewSource,
  commitSha,
  patches,
  activeFile,
  onFileChange,
  issues,
  activeIssue,
  activeLine,
  activeEndLine,
  viewerMode = "diff",
  onViewerModeChange,
  sourceData,
  sourceLoading,
  activeEvidence,
  onBackFromEvidence,
  loading,
  onSubmitCode,
  onSubmitPR,
  onNewReview,
  onLoadSample,
}) {
  const scrollRef = useRef(null);
  const lineRefs = useRef({});
  const [copiedFix, setCopiedFix] = useState(false);

  const displayLines = useMemo(() => {
    if (readOnly && activeEvidence && activeEvidence.quoted_source) {
      const start = activeEvidence.start_line || 1;
      return activeEvidence.quoted_source.split("\n").map((text, idx) => ({
        number: start + idx,
        text,
      }));
    }
    if (readOnly && reviewSource === "pr" && sourceData && sourceData.source) {
      const start = sourceData.start_line || 1;
      return sourceData.source.split("\n").map((text, idx) => ({
        number: start + idx,
        text,
      }));
    }
    return (code || "").split("\n").map((text, idx) => ({
      number: idx + 1,
      text,
    }));
  }, [readOnly, activeEvidence, reviewSource, sourceData, code]);

  const longest = displayLines.reduce((max, item) => Math.max(max, item.text.length), 20);
  const highlights = useMemo(() => severityByLine(issues), [issues]);
  const endLine = activeEndLine && activeEndLine >= activeLine ? activeEndLine : activeLine;

  useEffect(() => {
    const row = lineRefs.current[activeLine];
    if (!row) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    row.scrollIntoView({
      behavior: reduceMotion ? "auto" : "smooth",
      block: "center",
    });
  }, [activeLine, activeEndLine, viewerMode, activeFile, activeEvidence]);

  async function handleCopyFix(text) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedFix(true);
      setTimeout(() => setCopiedFix(false), 1500);
    } catch {
    }
  }

  if (readOnly) {
    const patchKeys = patches ? Object.keys(patches) : [];
    const currentFilename =
      (activeEvidence && activeEvidence.file) ||
      activeFile ||
      patchKeys[0] ||
      (reviewSource === "code" ? language || "Snippet" : "File");
    const currentPatch = (patches && patches[currentFilename]) || "";
    const effectiveMode =
      reviewSource === "code" && viewerMode === "diff" ? "source" : viewerMode;

    return (
      <section className="panel" aria-label="Code Viewer">
        <div className="panel-head" style={{ flexWrap: "wrap", gap: "8px" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0, flexWrap: "wrap" }}>
            <code style={{ fontWeight: 600, fontSize: "0.8125rem" }}>{currentFilename}</code>
            {commitSha && <code className="badge">{commitSha.slice(0, 7)}</code>}
            {activeEvidence && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={onBackFromEvidence}>
                ← Back to primary finding
              </button>
            )}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
            <div className="filter-tabs" role="tablist" aria-label="Code viewer mode">
              {reviewSource === "pr" && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveMode === "diff"}
                  className={`filter-tab ${effectiveMode === "diff" ? "is-active" : ""}`}
                  onClick={() => onViewerModeChange && onViewerModeChange("diff")}
                >
                  Diff
                </button>
              )}
              <button
                type="button"
                role="tab"
                aria-selected={effectiveMode === "source"}
                className={`filter-tab ${effectiveMode === "source" ? "is-active" : ""}`}
                onClick={() => onViewerModeChange && onViewerModeChange("source")}
              >
                Source
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={effectiveMode === "fix"}
                className={`filter-tab ${effectiveMode === "fix" ? "is-active" : ""}`}
                onClick={() => onViewerModeChange && onViewerModeChange("fix")}
              >
                Suggested Fix
              </button>
            </div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onNewReview}>
              New Review
            </button>
          </div>
        </div>

        {effectiveMode === "diff" && reviewSource === "pr" && (
          <div className="code-scroll-container">
            {currentPatch ? (
              <DiffViewer
                filename={currentFilename}
                patch={currentPatch}
                activeLine={activeLine}
                activeEndLine={activeEndLine}
                issues={issues}
              />
            ) : (
              <div style={{ padding: "24px" }}>
                <p className="muted">
                  A PR patch is unavailable for this file. Switch to Source mode to inspect retrieved context if indexed.
                </p>
              </div>
            )}
          </div>
        )}

        {effectiveMode === "source" && (
          <div className="code-scroll-container" ref={scrollRef}>
            {activeEvidence && (
              <div className="coverage-notice" style={{ margin: "10px 12px" }}>
                Partial snippet ({activeEvidence.file}:{activeEvidence.start_line}–{activeEvidence.end_line}) · {activeEvidence.explanation || "Supporting evidence"} {commitSha && <code>@{commitSha.slice(0, 7)}</code>}
              </div>
            )}
            {!activeEvidence && reviewSource === "pr" && sourceData && (
              <div style={{ padding: "8px 12px", borderBottom: "1px solid var(--border)", fontSize: "0.75rem" }} className="muted">
                {sourceData.complete
                  ? `Complete reviewed source @ ${commitSha ? commitSha.slice(0, 7) : "commit"}`
                  : "Partial source snippet from reviewed context"}
              </div>
            )}
            {sourceLoading ? (
              <div style={{ padding: "24px" }}>
                <p className="muted">Loading commit-pinned source…</p>
              </div>
            ) : reviewSource === "pr" && !activeEvidence && (!sourceData || !sourceData.source) ? (
              <div style={{ padding: "24px" }}>
                <p className="muted">
                  Complete source is unavailable for this file at the reviewed commit. Inspect the Diff tab or select a retrieved context snippet.
                </p>
              </div>
            ) : (
              <div className="code-block" style={{ minWidth: `${longest + 8}ch` }}>
                {displayLines.map(({ number, text }) => {
                  const severity = !activeEvidence ? highlights[number] : null;
                  const inRange =
                    activeLine && number >= activeLine && number <= endLine;
                  const className = [
                    "code-line",
                    severity ? `sev-${severity}` : "",
                    inRange ? "is-active" : "",
                  ]
                    .filter(Boolean)
                    .join(" ");
                  return (
                    <div
                      key={number}
                      className={className}
                      ref={(node) => {
                        if (number === activeLine) lineRefs.current[number] = node;
                      }}
                    >
                      <span className="ln">{number}</span>
                      <code className="code-text">{text || " "}</code>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {effectiveMode === "fix" && (
          <div className="panel-body" style={{ display: "grid", gap: "12px", maxHeight: "70vh", overflowY: "auto" }}>
            {!activeIssue ? (
              <p className="muted">
                Select a finding on the right to inspect its before-and-after code suggestion.
              </p>
            ) : (
              <>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                  <strong style={{ fontSize: "0.875rem" }}>{activeIssue.title || activeIssue.problem}</strong>
                  <span className="badge badge-warning">Not runtime-tested</span>
                </div>

                {activeIssue.original_source && (
                  <div>
                    <span className="detail-label">Before (Validated Source)</span>
                    <pre className="fix">{activeIssue.original_source}</pre>
                  </div>
                )}

                <div>
                  <div className="fix-header">
                    <span className="detail-label" style={{ marginBottom: 0 }}>
                      {activeIssue.proposed_replacement ? "After (Proposed Replacement)" : "Suggested Fix"}
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => handleCopyFix(activeIssue.proposed_replacement || activeIssue.suggested_fix)}
                    >
                      {copiedFix ? "Copied" : "Copy"}
                    </button>
                  </div>
                  <pre className="fix">{activeIssue.proposed_replacement || activeIssue.suggested_fix}</pre>
                </div>

                {activeIssue.fix_explanation && (
                  <div>
                    <span className="detail-label">Fix Explanation</span>
                    <p className="muted" style={{ fontSize: "0.8125rem" }}>{activeIssue.fix_explanation}</p>
                  </div>
                )}

                {activeIssue.assumptions && (
                  <div>
                    <span className="detail-label">Assumptions &amp; Limitations</span>
                    <p className="muted" style={{ fontSize: "0.8125rem" }}>{activeIssue.assumptions}</p>
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </section>
    );
  }

  const lines = (code || "").split("\n");
  return (
    <section className="panel" aria-label="Code Input">
      <div className="panel-head">
        <div className="filter-tabs" role="tablist" aria-label="Review Input Mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "code"}
            className={`filter-tab ${mode === "code" ? "is-active" : ""}`}
            onClick={() => onModeChange("code")}
            disabled={loading}
          >
            Direct Code
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "pr"}
            className={`filter-tab ${mode === "pr" ? "is-active" : ""}`}
            onClick={() => onModeChange("pr")}
            disabled={loading}
          >
            GitHub PR
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          {mode === "code" && (
            <>
              {onLoadSample && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={onLoadSample}
                  disabled={loading}
                >
                  Load Sample
                </button>
              )}
              <label htmlFor="language-select" className="sr-only">
                Language
              </label>
              <select
                id="language-select"
                className="select"
                value={language}
                disabled={loading}
                onChange={(e) => onLanguageChange(e.target.value)}
              >
                {LANGUAGES.map((lang) => (
                  <option key={lang} value={lang}>
                    {lang}
                  </option>
                ))}
              </select>
            </>
          )}
        </div>
      </div>

      {mode === "pr" ? (
        <div className="pr-input-container">
          <form
            className="pr-box"
            onSubmit={(e) => {
              e.preventDefault();
              onSubmitPR();
            }}
          >
            <label htmlFor="pr-url-input" style={{ fontWeight: 600, fontSize: "0.875rem" }}>
              GitHub Pull Request URL
            </label>
            <input
              id="pr-url-input"
              type="url"
              className="input"
              placeholder="https://github.com/owner/repo/pull/123"
              value={prUrl}
              disabled={loading}
              onChange={(e) => onPrUrlChange(e.target.value)}
            />
            <p className="muted" style={{ fontSize: "0.75rem" }}>
              Supports public repositories or private repositories accessible to your signed-in GitHub account.
            </p>
            <div>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={loading || !prUrl.trim()}
              >
                {loading ? "Reviewing Pull Request…" : "Review Pull Request"}
              </button>
            </div>
          </form>
        </div>
      ) : (
        <>
          <div className="code-scroll-container" ref={scrollRef}>
            <div className="editor-grid" style={{ minWidth: `${longest + 8}ch` }}>
              <div className="gutter" aria-hidden="true">
                {lines.map((_, index) => (
                  <span className="ln" key={index + 1}>
                    {index + 1}
                  </span>
                ))}
              </div>
              <label className="sr-only" htmlFor="code-input">
                Code to review
              </label>
              <textarea
                id="code-input"
                value={code}
                wrap="off"
                spellCheck={false}
                disabled={loading}
                placeholder="Paste your code here..."
                style={{ height: Math.max(lines.length, 18) * LINE_HEIGHT }}
                onChange={(e) => onCodeChange(e.target.value)}
              />
            </div>
          </div>

          <div className="panel-footer">
            <span className="muted" style={{ fontSize: "0.75rem" }}>
              {code.length.toLocaleString()} / 15,000 characters
            </span>
            <button
              type="button"
              className="btn btn-primary"
              onClick={onSubmitCode}
              disabled={loading || !code.trim() || code.length > 15000}
            >
              {loading ? "Reviewing…" : "Review Code"}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
