import { createContext, useContext, useEffect, useRef, useState } from "react";
import {
  createOrganization,
  exchangeGitHubCode,
  getCurrentUser,
  getGitHubAuthUrl,
  getActiveOrgId,
  getToken,
  loginDemo,
  revokeToken,
  setActiveOrgId,
  setToken,
} from "../api";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [organizations, setOrganizations] = useState([]);
  const [activeOrg, setActiveOrg] = useState(null);
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState(null);

  useEffect(() => {
    function clearSession() {
      setToken(null);
      setActiveOrgId(null);
      setUser(null);
      setActiveOrg(null);
      setOrganizations([]);
      setAuthError("Your session expired. Please sign in again.");
    }
    function reloadSharedSession(event) {
      if (event.storageArea === localStorage && (!event.key || ["codereview_token", "codereview_org_id"].includes(event.key))) {
        window.location.reload();
      }
    }
    window.addEventListener("storage", reloadSharedSession);
    window.addEventListener("session-expired", clearSession);
    return () => {
      window.removeEventListener("session-expired", clearSession);
      window.removeEventListener("storage", reloadSharedSession);
    };
  }, []);

  const initialized = useRef(false);
  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    async function initAuth() {
      setLoading(true);
      setAuthError(null);

      const urlParams = new URLSearchParams(window.location.search);
      const code = urlParams.get("code");

      if (code) {
        window.history.replaceState({}, document.title, "/");
        try {
          const authData = await exchangeGitHubCode(code, urlParams.get("state"));
          setToken(authData.token);
          setUser(authData.user);
          setOrganizations(authData.organizations || []);
          if (authData.active_organization) {
            setActiveOrg(authData.active_organization);
            setActiveOrgId(authData.active_organization.id);
          }
          setLoading(false);
          return;
        } catch (err) {
          setAuthError(err.message || "GitHub authentication failed.");
        }
      }

      const existingToken = getToken();
      if (existingToken) {
        try {
          let meData;
          try {
            meData = await getCurrentUser();
          } catch (err) {
            if (err.status !== 403 || !getActiveOrgId()) throw err;
            setActiveOrgId(null);
            meData = await getCurrentUser();
          }
          if (meData.authenticated && meData.user) {
            setUser(meData.user);
            setOrganizations(meData.organizations || []);
            const savedOrgId = getActiveOrgId();
            const matchedOrg =
              (meData.organizations || []).find((o) => String(o.id) === String(savedOrgId)) ||
              meData.active_organization ||
              (meData.organizations && meData.organizations[0]);

            if (matchedOrg) {
              setActiveOrg(matchedOrg);
              setActiveOrgId(matchedOrg.id);
            }
          } else {
            setToken(null);
          }
        } catch (err) {
          setAuthError(err.message);
          if (err.status === 401) setToken(null);
        }
      }

      setLoading(false);
    }

    initAuth();
  }, []);

  async function handleLoginGitHub() {
    setAuthError(null);
    try {
      const data = await getGitHubAuthUrl();
      if (!data.client_id_configured || !data.url) {
        setAuthError(
          "GitHub OAuth is not configured on the server yet. Please add GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET to backend/.env, or use 1-Click Demo Login below!"
        );
        return;
      }
      window.location.href = data.url;
    } catch (err) {
      setAuthError(err.message || "Failed to initiate GitHub OAuth.");
    }
  }

  async function handleLoginDemo(username = "developer") {
    setAuthError(null);
    setLoading(true);
    try {
      const authData = await loginDemo(username);
      setToken(authData.token);
      setUser(authData.user);
      setOrganizations(authData.organizations || []);
      if (authData.active_organization) {
        setActiveOrg(authData.active_organization);
        setActiveOrgId(authData.active_organization.id);
      }
    } catch (err) {
      setAuthError(err.message || "Demo login failed.");
    } finally {
      setLoading(false);
    }
  }

  async function handleLogout() {
    try {
      await revokeToken();
    } catch (err) {
      if (err.status !== 401) {
        setAuthError(err.message);
        return;
      }
    }
    setToken(null);
    setActiveOrgId(null);
    setUser(null);
    setOrganizations([]);
    setActiveOrg(null);
  }

  function handleSwitchOrg(org) {
    if (!org) return;
    setActiveOrg(org);
    setActiveOrgId(org.id);
  }

  async function handleCreateOrg(name) {
    if (!name || !name.trim()) return;
    try {
      const newOrg = await createOrganization(name.trim());
      setOrganizations((prev) => [...prev, newOrg]);
      setActiveOrg(newOrg);
      setActiveOrgId(newOrg.id);
      return newOrg;
    } catch (err) {
      setAuthError(err.message || "Failed to create organization.");
      throw err;
    }
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        organizations,
        activeOrg,
        loading,
        authError,
        setAuthError,
        loginWithGitHub: handleLoginGitHub,
        loginWithDemo: handleLoginDemo,
        logout: handleLogout,
        switchOrganization: handleSwitchOrg,
        createOrg: handleCreateOrg,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
