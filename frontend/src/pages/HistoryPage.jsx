import { useEffect, useMemo, useState } from "react";
import { getReview, listReviews } from "../api";
import { EmptyState, ErrorState, LoadingPanel, PageHeader, StatusBadge } from "../components/ui";

function formatWhen(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function HistoryPage({ onOpen }) {
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState("");
  const [openingId, setOpeningId] = useState(null);
  const [search, setSearch] = useState("");
  const [filterSource, setFilterSource] = useState("all");
  const [filterProvenance, setFilterProvenance] = useState("all");

  useEffect(() => {
    let cancelled = false;

    async function load(showSpinner = true) {
      if (showSpinner) {
        setStatus("loading");
        setError("");
      }
      try {
        const reviews = await listReviews();
        if (!cancelled) {
          setItems(reviews);
          setStatus("ready");
        }
      } catch (err) {
        if (!cancelled && showSpinner) {
          setStatus("error");
          setError(err.message || "Could not load history.");
        }
      }
    }

    load(true);
    const refresh = () => load(false);
    const timer = setInterval(() => { if (!document.hidden) refresh(); }, 15000);
    window.addEventListener("focus", refresh);

    return () => {
      clearInterval(timer);
      cancelled = true;
      window.removeEventListener("focus", refresh);
    };
  }, []);

  async function openItem(id) {
    setOpeningId(id);
    setError("");
    try {
      const review = await getReview(id);
      onOpen(review);
    } catch (err) {
      setError(err.message || "Could not open that review.");
      setOpeningId(null);
    }
  }

  const filteredItems = useMemo(() => {
    return items.filter((item) => {
      if (filterSource !== "all" && item.source !== filterSource) return false;
      if (filterProvenance !== "all" && (item.status || "unknown") !== filterProvenance) return false;
      if (!search.trim()) return true;
      const q = search.toLowerCase();
      return (
        (item.pr?.title || "").toLowerCase().includes(q) ||
        (item.summary || "").toLowerCase().includes(q) ||
        (item.pr_url || "").toLowerCase().includes(q) ||
        (item.language || "").toLowerCase().includes(q)
      );
    });
  }, [items, filterSource, filterProvenance, search]);

  const prCount = items.filter((i) => i.source === "pr").length;
  const codeCount = items.filter((i) => i.source === "code").length;

  return (
    <section aria-label="Review History">
      <PageHeader
        title="Review History"
        subtitle="Chronological workspace review log. Open any record to inspect its stored code, patches, and findings."
      />

      <div className="toolbar">
        <div className="filter-tabs" role="tablist" aria-label="Filter by source">
          <button
            type="button"
            role="tab"
            aria-selected={filterSource === "all"}
            className={`filter-tab ${filterSource === "all" ? "is-active" : ""}`}
            onClick={() => setFilterSource("all")}
          >
            All ({items.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={filterSource === "pr"}
            className={`filter-tab ${filterSource === "pr" ? "is-active" : ""}`}
            onClick={() => setFilterSource("pr")}
          >
            GitHub PRs ({prCount})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={filterSource === "code"}
            className={`filter-tab ${filterSource === "code" ? "is-active" : ""}`}
            onClick={() => setFilterSource("code")}
          >
            Snippets ({codeCount})
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px", flex: 1, minWidth: "240px" }}>
          <label htmlFor="history-provenance-filter" className="sr-only">
            Filter by provenance
          </label>
          <select
            id="history-provenance-filter"
            className="select"
            value={filterProvenance}
            onChange={(e) => setFilterProvenance(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="ai">Gemini AI</option>
            <option value="heuristic">Heuristic</option>
            <option value="partial">Partial</option>
            <option value="unknown">Legacy</option>
          </select>

          <div className="search-field">
            <label htmlFor="history-search" className="sr-only">
              Search reviews
            </label>
            <input
              id="history-search"
              type="text"
              className="input"
              placeholder="Search PR URL, language, or summary…"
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
      </div>

      {status === "loading" && <LoadingPanel message="Loading review history…" />}

      {status === "error" && <ErrorState title="Could not load history" message={error} />}

      {status === "ready" && filteredItems.length === 0 && (
        <div className="history-empty">
          <EmptyState
            title="No reviews found"
            description={
              search || filterSource !== "all" || filterProvenance !== "all"
                ? "No reviews match your current search or filter."
                : "No reviews recorded in this workspace yet."
            }
          />
        </div>
      )}

      {status === "ready" && filteredItems.length > 0 && (
        <div className="history-list">
          {filteredItems.map((item) => (
            <button
              key={item.id}
              type="button"
              className="history-card"
              onClick={() => openItem(item.id)}
              disabled={openingId === item.id}
            >
              <div className="history-card-top">
                <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                  <span className="badge">{item.source === "pr" ? (item.pr?.trigger === "webhook" ? "Automatic PR" : item.pr?.trigger === "manual" ? "Manual PR" : "GitHub PR") : "Snippet"}</span>
                  {item.language && <span className="badge">{item.language}</span>}
                  <StatusBadge status={item.status} />
                </div>
                <span className="muted" style={{ fontSize: "0.75rem" }}>
                  {formatWhen(item.created_at)}
                </span>
              </div>

              {item.pr_url && (
                <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.75rem", color: "var(--accent)" }}>
                  {item.pr_url} {item.pr?.title}
                </div>
              )}

              <p style={{ fontSize: "0.8125rem", color: "var(--text-primary)" }}>
                {item.summary || "Summary unavailable."}
              </p>

              <div className="history-card-footer">
                <span className={`badge ${item.issue_count > 0 ? "badge-warning" : "badge-success"}`}>
                  {item.issue_count === 1 ? "1 finding" : `${item.issue_count} findings`}
                </span>
                <span className="muted" style={{ fontSize: "0.75rem" }}>
                  {openingId === item.id ? "Opening…" : "Inspect Review →"}
                </span>
              </div>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
