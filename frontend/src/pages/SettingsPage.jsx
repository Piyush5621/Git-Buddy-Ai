import { useEffect, useState } from "react";
import { listUserRepos } from "../api";
import { PageHeader, ThemeToggle } from "../components/ui";
import { useAuth } from "../context/AuthContext";

export default function SettingsPage() {
  const { user, activeOrg, createOrg, loginWithGitHub } = useAuth();
  const [webhookUrl, setWebhookUrl] = useState("");
  const [copied, setCopied] = useState(false);
  const [newOrgName, setNewOrgName] = useState("");
  const [creatingOrg, setCreatingOrg] = useState(false);
  const [orgNotice, setOrgNotice] = useState("");

  useEffect(() => {
    let active = true;
    async function loadWebhookUrl() {
      if (!user?.profile?.github_id) return;
      try {
        const data = await listUserRepos();
        if (active && data.webhook_url) {
          setWebhookUrl(data.webhook_url);
        }
      } catch {
      }
    }
    loadWebhookUrl();
    return () => {
      active = false;
    };
  }, [user]);

  async function handleCopy() {
    if (!webhookUrl) return;
    try {
      await navigator.clipboard.writeText(webhookUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
    }
  }

  async function handleCreateOrg(e) {
    e.preventDefault();
    if (!newOrgName.trim() || creatingOrg) return;
    setCreatingOrg(true);
    setOrgNotice("");
    try {
      const org = await createOrg(newOrgName.trim());
      setNewOrgName("");
      if (org) setOrgNotice(`Created and switched to workspace "${org.name}".`);
    } catch {
    } finally {
      setCreatingOrg(false);
    }
  }

  return (
    <div className="settings-view">
      <PageHeader
        title="Settings"
        subtitle="Account status, workspace management, GitHub webhook endpoint details, and appearance."
      />

      {orgNotice && (
        <div className="toast-banner" role="status">
          {orgNotice}
        </div>
      )}

      <div className="settings-sections">
        <section className="card">
          <h2 className="card-headline">Account</h2>
          <p className="card-subtext">Authenticated session details (tokens are never displayed)</p>
          <div className="config-list">
            <div className="config-row">
              <span className="muted">Username</span>
              <span>@{user?.username}</span>
            </div>
            <div className="config-row">
              <span className="muted">Authentication</span>
              <span className="badge">
                {user?.profile?.github_id ? "GitHub OAuth" : "Local Demo Session"}
              </span>
            </div>
            {user?.profile?.github_username && (
              <div className="config-row">
                <span className="muted">GitHub Handle</span>
                <span>@{user.profile.github_username}</span>
              </div>
            )}
          </div>
          {!user?.profile?.github_id && (
            <div style={{ marginTop: "12px" }}>
              <button type="button" className="btn btn-secondary btn-sm" onClick={loginWithGitHub}>
                Connect GitHub Account
              </button>
            </div>
          )}
        </section>

        <section className="card">
          <h2 className="card-headline">Workspace Management</h2>
          <p className="card-subtext">Active workspace context and creation</p>
          <div className="config-list" style={{ marginBottom: "12px" }}>
            <div className="config-row">
              <span className="muted">Active Workspace</span>
              <strong>{activeOrg?.name || "Default"}</strong>
            </div>
            <div className="config-row">
              <span className="muted">Role</span>
              <span className="badge">{activeOrg?.role || "member"}</span>
            </div>
          </div>

          <form onSubmit={handleCreateOrg} style={{ display: "flex", gap: "8px" }}>
            <label htmlFor="new-workspace-input" className="sr-only">
              New workspace name
            </label>
            <input
              id="new-workspace-input"
              type="text"
              className="input"
              style={{ flex: 1 }}
              placeholder="New workspace name…"
              value={newOrgName}
              onChange={(e) => setNewOrgName(e.target.value)}
              disabled={creatingOrg}
            />
            <button
              type="submit"
              className="btn btn-primary btn-sm"
              disabled={creatingOrg || !newOrgName.trim()}
            >
              {creatingOrg ? "Creating…" : "Create"}
            </button>
          </form>
        </section>

        <section className="card">
          <h2 className="card-headline">GitHub Integration</h2>
          <p className="card-subtext">Manual webhook configuration and runtime environment</p>
          <div style={{ display: "grid", gap: "10px" }}>
            <label htmlFor="webhook-input" style={{ fontSize: "0.75rem", fontWeight: 600 }}>
              Webhook Endpoint Payload URL
            </label>
            <div style={{ display: "flex", gap: "8px" }}>
              <input
                id="webhook-input"
                type="text"
                readOnly
                className="input"
                style={{ flex: 1, fontFamily: "var(--font-mono)" }}
                value={webhookUrl || "Connect GitHub or configure CURRENT_TUNNEL_URL on server"}
              />
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!webhookUrl}
                onClick={handleCopy}
              >
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
            <p className="muted" style={{ fontSize: "0.75rem" }}>
              Configure <code>application/json</code>, select <code>pull_request</code> events, and match the server signing secret.
            </p>
          </div>
        </section>

        <section className="card">
          <h2 className="card-headline">Appearance</h2>
          <p className="card-subtext">Select Light, Dark, or match your system preference</p>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", flexWrap: "wrap" }}>
            <span className="muted">Interface Theme</span>
            <ThemeToggle />
          </div>
        </section>
      </div>
    </div>
  );
}
