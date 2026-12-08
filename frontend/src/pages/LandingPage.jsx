import { useState } from "react";
import { BrandLogo, SeverityBadge, ThemeToggle } from "../components/ui";
import { useAuth } from "../context/AuthContext";

const WORKFLOW_STEPS = [
  {
    num: "01",
    title: "Connect repository",
    desc: "Sign in with GitHub and enable webhooks on selected repositories in your workspace.",
  },
  {
    num: "02",
    title: "Review changes",
    desc: "Submit a code snippet, inspect a public PR URL, or trigger reviews automatically on pull requests.",
  },
  {
    num: "03",
    title: "Understand findings",
    desc: "Inspect line-mapped findings with severity, rationale, suggested fixes, and contextual AI chat.",
  },
  {
    num: "04",
    title: "Improve code",
    desc: "Review suggested changes, rate finding helpfulness, and keep a workspace-scoped audit trail.",
  },
];

const FEATURES = [
  {
    title: "Direct code & PR diff inspection",
    desc: "Analyze pasted snippets or bounded GitHub pull request patches with line-level finding highlights.",
  },
  {
    title: "Workspace-isolated history",
    desc: "Every review, finding, and repository binding is scoped to an authenticated organization membership.",
  },
  {
    title: "Asynchronous GitHub webhooks",
    desc: "Signed webhook deliveries are queued in PostgreSQL and processed by Celery workers without blocking.",
  },
  {
    title: "Contextual issue discussion",
    desc: "Ask follow-up questions about any finding to clarify root causes, edge cases, or test strategies.",
  },
];

export default function LandingPage() {
  const { loginWithGitHub, loginWithDemo, authError } = useAuth();
  const [previewTab, setPreviewTab] = useState("diff");

  return (
    <div className="landing-root">
      <header className="landing-header">
        <nav className="landing-nav" aria-label="Landing Navigation">
          <div className="landing-brand">
            <BrandLogo size={20} />
            <span>GitBuddy AI</span>
          </div>

          <div className="landing-links">
            <a href="#preview">Preview</a>
            <a href="#workflow">Workflow</a>
            <a href="#features">Capabilities</a>
          </div>

          <div className="landing-actions">
            <ThemeToggle />
            <button
              type="button"
              className="btn btn-secondary btn-sm btn-demo-pill"
              onClick={() => loginWithDemo("developer")}
            >
              Demo Login
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={loginWithGitHub}
            >
              Sign in with GitHub
            </button>
          </div>
        </nav>
      </header>

      <main className="landing-container">
        <section className="landing-hero">
          <span className="badge badge-accent" style={{ width: "fit-content" }}>
            Django + React + Gemini + Celery
          </span>
          <h1 className="landing-hero-title">
            Understand your code. Review with confidence.
          </h1>
          <p className="landing-hero-desc">
            AI-assisted code reviews that help developers identify bugs, security issues and
            potential failures before merging changes.
          </p>

          <div className="landing-cta-row">
            <button type="button" className="btn btn-primary btn-lg" onClick={loginWithGitHub}>
              Continue with GitHub
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-lg"
              onClick={() => loginWithDemo("developer")}
            >
              Open Demo Workspace
            </button>
          </div>

          {authError && (
            <div className="landing-error-notice" role="alert">
              {authError}
            </div>
          )}
        </section>

        <section id="preview" className="landing-preview" aria-label="Product Preview">
          <div className="preview-bar">
            <span className="preview-title">PR #24 • auth/services.py</span>
            <div className="preview-tabs" role="tablist" aria-label="Preview modes">
              <button
                type="button"
                role="tab"
                aria-selected={previewTab === "diff"}
                className={`filter-tab ${previewTab === "diff" ? "is-active" : ""}`}
                onClick={() => setPreviewTab("diff")}
              >
                Diff View
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={previewTab === "findings"}
                className={`filter-tab ${previewTab === "findings" ? "is-active" : ""}`}
                onClick={() => setPreviewTab("findings")}
              >
                Findings (2)
              </button>
            </div>
          </div>

          <div className="preview-body">
            {previewTab === "diff" ? (
              <>
                <div className="preview-code">
                  <div className="preview-line is-del">
                    <span className="preview-ln">13</span>
                    <span>- query = &quot;SELECT * FROM users WHERE name = &apos;&quot; + user + &quot;&apos;&quot;</span>
                  </div>
                  <div className="preview-line is-add">
                    <span className="preview-ln">13</span>
                    <span>+ query = &quot;SELECT * FROM users WHERE name = %s&quot;</span>
                  </div>
                  <div className="preview-line is-add">
                    <span className="preview-ln">14</span>
                    <span>+ cursor.execute(query, [user])</span>
                  </div>
                  <div className="preview-line">
                    <span className="preview-ln">15</span>
                    <span>  return cursor.fetchall()</span>
                  </div>
                </div>
                <div className="card card-compact" style={{ display: "grid", gap: "8px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                    <SeverityBadge severity="high" />
                    <span className="badge">SQL Injection</span>
                    <span className="muted" style={{ fontSize: "0.75rem" }}>Line 13</span>
                  </div>
                  <p style={{ fontSize: "0.8125rem", fontWeight: 500 }}>
                    String concatenation in SQL query allows untrusted input to alter query structure.
                  </p>
                  <p className="muted" style={{ fontSize: "0.75rem" }}>
                    Use parameterized queries instead of string formatting. Review all suggested fixes before applying.
                  </p>
                </div>
              </>
            ) : (
              <>
                <div className="card card-compact" style={{ display: "grid", gap: "6px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <SeverityBadge severity="high" />
                    <span style={{ fontWeight: 600 }}>Parameterized SQL query recommended</span>
                  </div>
                  <span className="muted" style={{ fontSize: "0.75rem" }}>auth/services.py • Line 13</span>
                </div>
                <div className="card card-compact" style={{ display: "grid", gap: "6px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <SeverityBadge severity="medium" />
                    <span style={{ fontWeight: 600 }}>Missing division-by-zero guard</span>
                  </div>
                  <span className="muted" style={{ fontSize: "0.75rem" }}>metrics/ratio.py • Line 19</span>
                </div>
              </>
            )}
          </div>
        </section>

        <section id="workflow" className="landing-section">
          <h2 className="section-heading">How GitBuddy works</h2>
          <div className="workflow-grid">
            {WORKFLOW_STEPS.map((step) => (
              <div key={step.num} className="workflow-card">
                <span className="workflow-step-num">{step.num}</span>
                <h3 style={{ fontSize: "0.9375rem", fontWeight: 600 }}>{step.title}</h3>
                <p className="muted" style={{ fontSize: "0.8125rem" }}>{step.desc}</p>
              </div>
            ))}
          </div>
        </section>

        <section id="features" className="landing-section">
          <h2 className="section-heading">Built for practical code review</h2>
          <div className="features-grid">
            {FEATURES.map((f) => (
              <div key={f.title} className="card card-compact">
                <h3 style={{ fontSize: "0.9375rem", fontWeight: 600, marginBottom: "4px" }}>{f.title}</h3>
                <p className="muted" style={{ fontSize: "0.8125rem" }}>{f.desc}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <p>GitBuddy AI • Django REST Framework, PostgreSQL, Redis, Celery &amp; React</p>
      </footer>
    </div>
  );
}
