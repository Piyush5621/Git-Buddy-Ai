import { useEffect, useRef, useState } from "react";
import OrgSwitcher from "./components/OrgSwitcher";
import { BrandLogo, LoadingPanel, ThemeToggle } from "./components/ui";
import { useAuth } from "./context/AuthContext";
import AIUsagePage from "./pages/AIUsagePage";
import DashboardPage from "./pages/DashboardPage";
import HistoryPage from "./pages/HistoryPage";
import LandingPage from "./pages/LandingPage";
import RepositoriesPage from "./pages/RepositoriesPage";
import ReviewPage from "./pages/ReviewPage";
import SettingsPage from "./pages/SettingsPage";

const NAV_ITEMS = [
  { id: "dashboard", label: "Overview" },
  { id: "repositories", label: "Repositories" },
  { id: "review", label: "Reviews" },
  { id: "ai-usage", label: "AI Usage" },
  { id: "history", label: "History" },
  { id: "settings", label: "Settings" },
];

function NavIcon({ id }) {
  switch (id) {
    case "dashboard":
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="3" y="3" width="7" height="7" />
          <rect x="14" y="3" width="7" height="7" />
          <rect x="14" y="14" width="7" height="7" />
          <rect x="3" y="14" width="7" height="7" />
        </svg>
      );
    case "repositories":
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <line x1="6" y1="3" x2="6" y2="15" />
          <circle cx="18" cy="6" r="3" />
          <circle cx="6" cy="18" r="3" />
          <path d="M18 9a9 9 0 0 1-9 9" />
        </svg>
      );
    case "review":
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <polyline points="16 18 22 12 16 6" />
          <polyline points="8 6 2 12 8 18" />
        </svg>
      );
    case "ai-usage":
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <line x1="18" y1="20" x2="18" y2="10" />
          <line x1="12" y1="20" x2="12" y2="4" />
          <line x1="6" y1="20" x2="6" y2="14" />
        </svg>
      );
    case "history":
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="10" />
          <polyline points="12 6 12 12 16 14" />
        </svg>
      );
    default:
      return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      );
  }
}

export default function App() {
  const { loading, user, activeOrg } = useAuth();
  if (loading) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: "24px" }}>
        <LoadingPanel message="Authenticating workspace and session…" />
      </div>
    );
  }

  if (!user) {
    return <LandingPage />;
  }

  return <Workspace key={user.id + "/" + activeOrg?.id} />;
}

function Workspace() {
  const { walkthrough } = useAuth();
  const [tab, setTab] = useState(walkthrough ? "review" : "dashboard");
  const [loadedReview, setLoadedReview] = useState(null);
  const [openCount, setOpenCount] = useState(0);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const userMenuRef = useRef(null);

  const { user, activeOrg, logout, authError, setAuthError } = useAuth();

  useEffect(() => {
    function handleOutside(e) {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target)) {
        setUserMenuOpen(false);
      }
    }
    function handleEscape(e) {
      if (e.key === "Escape") {
        setUserMenuOpen(false);
        setMobileMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, []);

  function navigateTo(nextTab) {
    setTab(nextTab);
    setMobileMenuOpen(false);
  }

  function openReview(review) {
    setLoadedReview(review);
    setOpenCount((count) => count + 1);
    navigateTo("review");
  }

  function handleNewReview() {
    setOpenCount((count) => count + 1);
    setLoadedReview(null);
    navigateTo("review");
  }

  const currentNav = NAV_ITEMS.find((item) => item.id === tab) || NAV_ITEMS[0];
  const userAvatar = user?.profile?.avatar_url || null;

  return (
    <div className="app-shell">
      <div
        className={`sidebar-backdrop ${mobileMenuOpen ? "is-open" : ""}`}
        onClick={() => setMobileMenuOpen(false)}
        aria-hidden="true"
      />

      <aside
        className={`sidebar ${sidebarCollapsed ? "is-collapsed" : ""} ${mobileMenuOpen ? "is-mobile-open" : ""}`}
        aria-label="Primary Sidebar"
      >
        <div className="sidebar-top">
          <button type="button" className="brand-btn" onClick={() => navigateTo("dashboard")}>
            <BrandLogo size={20} />
            <span className="brand-name">GitBuddy AI</span>
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setSidebarCollapsed((c) => !c)}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {sidebarCollapsed ? "»" : "«"}
          </button>
        </div>

        <OrgSwitcher />

        <nav className="sidebar-nav" aria-label="Main Navigation">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              data-nav={item.id}
              aria-current={tab === item.id ? "page" : undefined}
              className={`nav-item ${tab === item.id ? "is-active" : ""}`}
              onClick={() => navigateTo(item.id)}
              title={item.label}
            >
              <NavIcon id={item.id} />
              <span className="nav-label">{item.label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <span className="sidebar-footer-meta">
            {user?.profile?.github_id ? "GitHub OAuth" : "Demo session"}
          </span>
        </div>
      </aside>

      <div className="shell-main">
        {authError && (
          <div className="auth-alert-banner" role="alert">
            <div className="auth-alert-content">
              <span>{authError}</span>
            </div>
            <button
              type="button"
              className="auth-alert-close"
              onClick={() => setAuthError(null)}
              aria-label="Dismiss alert"
            >
              ✕
            </button>
          </div>
        )}

        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-secondary btn-sm mobile-menu-btn"
              onClick={() => setMobileMenuOpen((o) => !o)}
              aria-label="Toggle navigation menu"
              aria-expanded={mobileMenuOpen}
            >
              Menu
            </button>

            <div className="breadcrumbs">
              <span className="breadcrumb-org">{activeOrg?.name || "Workspace"}</span>
              <span className="breadcrumb-sep" aria-hidden="true">/</span>
              <span className="breadcrumb-page">{currentNav.label}</span>
            </div>
          </div>

          <div className="topbar-right">
            <ThemeToggle />

            <button type="button" className="btn btn-primary btn-sm" onClick={handleNewReview}>
              + New Review
            </button>

            <div className="user-menu-wrap" ref={userMenuRef}>
              <button
                type="button"
                className="user-menu-btn"
                onClick={() => setUserMenuOpen((o) => !o)}
                aria-expanded={userMenuOpen}
                aria-haspopup="menu"
              >
                {userAvatar && (
                  <img src={userAvatar} alt={user.username} className="user-nav-avatar" />
                )}
                <span className="user-nav-name">{user.first_name || user.username}</span>
                <span aria-hidden="true">▾</span>
              </button>

              {userMenuOpen && (
                <div className="dropdown-panel" role="menu">
                  <div className="dropdown-header">
                    <div style={{ fontWeight: 600, fontSize: "0.8125rem" }}>
                      {user.first_name || user.username}
                    </div>
                    <div className="muted" style={{ fontSize: "0.75rem" }}>
                      @{user.username}
                    </div>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    className="dropdown-item"
                    onClick={() => {
                      setUserMenuOpen(false);
                      navigateTo("settings");
                    }}
                  >
                    Settings
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="dropdown-item is-danger user-logout-btn"
                    onClick={() => {
                      setUserMenuOpen(false);
                      logout();
                    }}
                  >
                    Sign out
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        <main className="main-content" key={activeOrg?.id || "default"}>
          {tab === "dashboard" && (
            <DashboardPage
              onOpenReview={openReview}
              onNavigateToReview={handleNewReview}
              onNavigateToAIUsage={() => navigateTo("ai-usage")}
            />
          )}

          {tab === "repositories" && <RepositoriesPage onOpenReview={openReview} />}

          <div className={tab === "review" ? "tab-pane" : "tab-pane is-hidden"}>
            <ReviewPage sampleDraft={walkthrough && openCount === 0} key={openCount} loadedReview={loadedReview} openCount={openCount} />
          </div>

          {tab === "ai-usage" && <AIUsagePage onOpenReview={openReview} />}

          {tab === "history" && <HistoryPage onOpen={openReview} />}

          {tab === "settings" && <SettingsPage />}
        </main>
      </div>
    </div>
  );
}
