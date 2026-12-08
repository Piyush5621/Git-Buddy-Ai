import { useState, useRef, useEffect } from "react";
import { useAuth } from "../context/AuthContext";

export default function OrgSwitcher() {
  const { organizations, activeOrg, switchOrganization, createOrg, user } = useAuth();
  const [isOpen, setIsOpen] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [newOrgName, setNewOrgName] = useState("");
  const [createLoading, setCreateLoading] = useState(false);
  const dropdownRef = useRef(null);

  useEffect(() => {
    function handleClickOutside(event) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target)) {
        setIsOpen(false);
        setIsCreating(false);
      }
    }
    function handleEscape(event) {
      if (event.key === "Escape") {
        setIsOpen(false);
        setIsCreating(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, []);

  async function handleCreate(e) {
    e.preventDefault();
    if (!newOrgName.trim()) return;
    setCreateLoading(true);
    try {
      await createOrg(newOrgName.trim());
      setNewOrgName("");
      setIsCreating(false);
      setIsOpen(false);
    } catch {
    } finally {
      setCreateLoading(false);
    }
  }

  const orgName = activeOrg ? activeOrg.name : "Personal Workspace";

  return (
    <div className="org-switcher-wrapper" ref={dropdownRef}>
      <button
        type="button"
        className="org-switcher-btn"
        aria-expanded={isOpen}
        aria-haspopup="menu"
        onClick={() => setIsOpen(!isOpen)}
        title="Switch Organization / Workspace"
      >
        <span className="org-avatar-badge">
          {orgName.charAt(0).toUpperCase()}
        </span>
        <div className="org-info-col">
          <span className="org-active-name">{orgName}</span>
          <span className="org-role-label">
            {activeOrg?.role ? activeOrg.role.toUpperCase() : "WORKSPACE"}
          </span>
        </div>
        <svg
          className={`org-chevron ${isOpen ? "is-open" : ""}`}
          width="12"
          height="12"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {isOpen && (
        <div className="org-dropdown-menu" role="menu">
          <div className="org-dropdown-header">
            <span className="org-dropdown-title">Workspaces & Teams</span>
            {user && <span className="org-user-tag">@{user.username}</span>}
          </div>

          <div className="org-dropdown-list">
            {(organizations || []).map((org) => {
              const isActive = activeOrg && String(activeOrg.id) === String(org.id);
              return (
                <button
                  key={org.id}
                  type="button"
                  className={`org-item-btn ${isActive ? "is-active" : ""}`}
                  onClick={() => {
                    switchOrganization(org);
                    setIsOpen(false);
                  }}
                >
                  <span className="org-item-avatar">{org.name.charAt(0)}</span>
                  <div className="org-item-details">
                    <span className="org-item-name">{org.name}</span>
                    <span className="org-item-meta">
                      {org.member_count || 1} member{org.member_count === 1 ? "" : "s"} • {org.role || "member"}
                    </span>
                  </div>
                  {isActive && (
                    <svg
                      className="org-active-check"
                      width="16"
                      height="16"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                  )}
                </button>
              );
            })}
          </div>

          <div className="org-dropdown-footer">
            {!isCreating ? (
              <button
                type="button"
                className="org-add-btn"
                onClick={() => setIsCreating(true)}
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <line x1="12" y1="5" x2="12" y2="19" />
                  <line x1="5" y1="12" x2="19" y2="12" />
                </svg>
                Create New Workspace
              </button>
            ) : (
              <form onSubmit={handleCreate} className="org-create-form">
                <input
                  type="text"
                  placeholder="Team or Org name..."
                  value={newOrgName}
                  onChange={(e) => setNewOrgName(e.target.value)}
                  autoFocus
                  className="org-create-input"
                  disabled={createLoading}
                />
                <div className="org-create-actions">
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={createLoading || !newOrgName.trim()}
                  >
                    {createLoading ? "Creating..." : "Add"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setIsCreating(false);
                      setNewOrgName("");
                    }}
                  >
                    Cancel
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
