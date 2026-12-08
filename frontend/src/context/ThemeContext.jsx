import { createContext, useContext, useEffect, useState } from "react";

const STORAGE_KEY = "gitbuddy_theme";
const VALID_PREFS = new Set(["light", "dark", "system"]);
const ThemeContext = createContext(null);

function readStoredPreference() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return VALID_PREFS.has(raw) ? raw : "system";
  } catch {
    return "system";
  }
}

function resolveTheme(preference) {
  if (preference === "light" || preference === "dark") return preference;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function ThemeProvider({ children }) {
  const [preference, setPreferenceState] = useState(readStoredPreference);
  const [resolved, setResolved] = useState(() => resolveTheme(readStoredPreference()));

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");

    function apply(pref) {
      const next = resolveTheme(pref);
      setResolved(next);
      document.documentElement.dataset.theme = next;
      document.documentElement.dataset.themePref = pref;
      document.documentElement.style.colorScheme = next;
    }

    apply(preference);
    const onMediaChange = () => {
      if (preference === "system") apply("system");
    };
    media.addEventListener("change", onMediaChange);
    return () => media.removeEventListener("change", onMediaChange);
  }, [preference]);

  function setTheme(nextPref) {
    if (!VALID_PREFS.has(nextPref)) return;
    setPreferenceState(nextPref);
    try {
      localStorage.setItem(STORAGE_KEY, nextPref);
    } catch {
    }
  }

  return (
    <ThemeContext.Provider value={{ preference, resolved, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within ThemeProvider");
  return ctx;
}
