import { useState } from "react";
import { BrandLogo, ThemeToggle } from "../components/ui";
import { useAuth } from "../context/AuthContext";
import "./landing.css";

const cases = [
  { subtotal: 49, expected: 5 },
  { subtotal: 50, expected: 0 },
  { subtotal: 51, expected: 0 },
];

// Both the displayed source and the executable checks use this rule.
const rules = [
  { operator: ">", qualifies: amount => amount > 50 },
  { operator: ">=", qualifies: amount => amount >= 50 },
];

function SampleReview() {
  const [stage, setStage] = useState("ready");
  const checked = stage !== "ready";
  const fixed = stage === "verified";
  const rule = rules[fixed ? 1 : 0];
  const results = cases.map(test => ({ ...test, actual: rule.qualifies(test.subtotal) ? 0 : 5 }));
  const failures = results.filter(test => test.actual !== test.expected);
  const nextStage = () => setStage(fixed ? "ready" : checked ? "verified" : "reviewed");

  return (
    <section className="sample-surround" id="demo" aria-label="Interactive sample review">
      <div className="sample-window">
        <div className="sample-toolbar"><span className="window-lights" aria-hidden="true"><i /><i /><i /></span><span>gitbuddy / review</span><span aria-hidden="true">&#8943;</span></div>
        <div className="sample-project"><span className="sample-branch" aria-hidden="true">&#9095;</span><div><small>Sample pull request #24</small><h2>Free shipping at $50</h2></div></div>
        <div className="sample-file">checkout / shipping.js</div>
        <div className="sample-code" aria-label="Sample JavaScript source">
          <div><i>1</i><code><b>function</b> shippingFee(total) {"{"}</code></div>
          <div key={rule.operator} className={fixed ? "line-fixed" : "line-changed"}><i>2</i><code>  <b>return</b> total {rule.operator} <em>50</em> ? <em>0</em> : <em>5</em>;</code></div>
          <div><i>3</i><code>{"}"}</code></div>
        </div>
        <div className="sample-report" aria-live="polite">
          <strong>{!checked ? "Check the shipping rule" : fixed ? "All three checks pass" : "One boundary check failed"}</strong>
          <p>{!checked ? "Orders of $50 or more should ship free. Test the change against three order totals." : fixed ? "Including the boundary gives a $50 order free shipping and preserves the other two results." : "A $50 order is charged $5. Include equality in the comparison on line 2."}</p>
          {checked && <ul className="sample-cases">{results.map(({subtotal, actual, expected}) =>
            <li key={subtotal} className={actual === expected ? "pass" : "fail"}>{actual === expected ? "Pass" : "Fail"} &middot; ${subtotal} order</li>
          )}</ul>}
        </div>
        <div className="sample-bottom"><small>Interactive example</small><button className="sample-run" onClick={nextStage}>{fixed ? "Replay demo" : failures.length && checked ? "Try the fix" : "Run sample checks"} <span aria-hidden="true">&rarr;</span></button></div>
      </div>
    </section>
  );
}

const workflow = [
  ["Connect", "Choose a GitHub repository", "Open your workspace, select a repository and enable pull request reviews."],
  ["Inspect", "Follow the evidence", "Read each finding beside the changed line, inspect its source and ask a follow-up question."],
  ["Resolve", "Track the decision", "Review the suggested fix, update the finding status and revisit the report in workspace history."],
];

export default function LandingPage() {
  const { loginWithGitHub, openWalkthrough, openingGitHub, authError } = useAuth();
  const githubLabel = openingGitHub ? "Opening GitHub\u2026" : "Continue with GitHub";
  return (
    <div className="landing-root welcome-page" id="top">
      <header className="landing-header">
        <nav className="landing-nav" aria-label="Main navigation">
          <a className="landing-brand" href="#top"><BrandLogo size={25} />GitBuddy AI</a>
          <div className="landing-links"><a href="#demo">Interactive demo</a><a href="#workflow">Workflow</a></div>
          <div className="landing-actions"><ThemeToggle /><a className="nav-signin" href="#signin">Sign in <span aria-hidden="true">&nearr;</span></a></div>
        </nav>
      </header>
      <main className="welcome-main">
        <div className="welcome-grid">
          <section className="welcome-copy" id="signin">
            <div className="welcome-kicker"><span aria-hidden="true" /> AI code review</div>
            <h1 className="landing-hero-title">Review the diff.<br /><em>See the evidence.</em></h1>
            <p className="welcome-intro">Bring a pull request to GitBuddy. Trace each finding to the code, explore a suggested fix, and decide what ships.</p>
            <div className="welcome-login">
              <button className="welcome-primary" onClick={loginWithGitHub} disabled={openingGitHub}>{githubLabel} <span aria-hidden="true">&nearr;</span></button>
              <a className="welcome-secondary" href="#demo">Try the demo <span aria-hidden="true">&darr;</span></a>
            </div>
            <p className="welcome-note">Choose your account on GitHub to open your workspace.</p>
            {authError && <div role="alert" className="landing-error-notice">{authError}</div>}
          </section>
          <SampleReview />
        </div>
        <section id="workflow" className="welcome-workflow">
          <div className="workflow-heading"><h2>Inside the workspace</h2><button disabled={openingGitHub} className="btn-demo-pill welcome-secondary" onClick={openWalkthrough}>Open full walkthrough <span aria-hidden="true">&rarr;</span></button></div>
          <p className="welcome-note">Start with the shipping example in the review editor. GitHub sign-in is required when guest workspaces are disabled.</p>
          <div className="welcome-steps">{workflow.map(([label, title, text]) => <article key={label}><small>{label}</small><h3>{title}</h3><p>{text}</p></article>)}</div>
        </section>
      </main>
    </div>
  );
}
