import { useTheme } from "../context/ThemeContext";

export function BrandLogo({ size = 20 }) {
  return (
    <svg
      className="brand-icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polygon points="12 2 2 7 12 12 22 7 12 2" />
      <polyline points="2 17 12 22 22 17" />
      <polyline points="2 12 12 17 22 12" />
    </svg>
  );
}

export function SeverityBadge({ severity }) {
  const key = (severity || "low").toLowerCase();
  const label = key === "high" ? "High" : key === "medium" ? "Medium" : "Low";
  const symbol = key === "high" ? "!" : key === "medium" ? "▲" : "•";
  return (
    <span className={`sev-badge sev-${key}`}>
      <span aria-hidden="true">{symbol}</span>
      <span>{label}</span>
    </span>
  );
}

export function StatusBadge({ status }) {
  const key = (status || "unknown").toLowerCase();
  const map = {
    ai: { label: "Gemini AI", cls: "badge-accent" },
    heuristic: { label: "Heuristic", cls: "badge-warning" },
    partial: { label: "Partial Coverage", cls: "badge-warning" },
    unknown: { label: "Legacy", cls: "" },
  };
  const meta = map[key] || map.unknown;
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}

export function PageHeader({ title, subtitle, actions }) {
  return (
    <div className="page-header">
      <div>
        <h1 className="page-title">{title}</h1>
        {subtitle && <p className="page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function EmptyState({ title, description, action }) {
  return (
    <div className="state-panel">
      <h2>{title}</h2>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}

export function ErrorState({ title = "Something went wrong", message, onRetry }) {
  return (
    <div className="state-panel" role="alert">
      <h2 className="error-text">{title}</h2>
      <p>{message}</p>
      {onRetry && (
        <button type="button" className="btn btn-secondary" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function LoadingPanel({ message = "Loading..." }) {
  return (
    <div className="state-panel" aria-busy="true">
      <div className="loading-spinner" aria-hidden="true" />
      <p>{message}</p>
    </div>
  );
}

export function ThemeToggle() {
  const { preference, setTheme } = useTheme();
  const options = [
    { id: "light", label: "Light" },
    { id: "dark", label: "Dark" },
    { id: "system", label: "System" },
  ];
  return (
    <div className="theme-segmented" role="group" aria-label="Appearance theme">
      {options.map((opt) => (
        <button
          key={opt.id}
          type="button"
          className={`theme-seg-btn ${preference === opt.id ? "is-active" : ""}`}
          aria-pressed={preference === opt.id}
          onClick={() => setTheme(opt.id)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}
