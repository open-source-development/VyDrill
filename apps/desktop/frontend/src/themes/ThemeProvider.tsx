/**
 * Theme provider (architecture §7.1).
 *
 * Three modes are supported: light, dark and system. The mode is persisted
 * to localStorage so it survives restarts, and the `system` mode follows the
 * operating system preference live.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import type { ThemeMode } from "@/types";

const STORAGE_KEY = "vydrill.theme";

interface ThemeContextValue {
  /** The selected mode: light, dark or system. */
  mode: ThemeMode;
  /** Whether dark colours are currently applied. */
  isDark: boolean;
  setMode: (mode: ThemeMode) => void;
  /** Cycle light -> dark -> system. */
  cycle: () => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function readStoredMode(): ThemeMode {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark" || stored === "system") return stored;
  } catch {
    /* localStorage may be unavailable */
  }
  return "system";
}

function prefersDark(): boolean {
  return (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>(readStoredMode);
  const [systemDark, setSystemDark] = useState(prefersDark);

  // Track the OS preference so `system` mode stays live.
  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = (event: MediaQueryListEvent) => setSystemDark(event.matches);

    // Chromium 37 exposes the original addListener API. Current browsers
    // support the standards-based event methods, so use whichever exists.
    if (typeof media.addEventListener === "function") {
      media.addEventListener("change", listener);
      return () => media.removeEventListener("change", listener);
    }
    if (typeof media.addListener === "function") {
      media.addListener(listener);
      return () => media.removeListener(listener);
    }
    return undefined;
  }, []);

  const isDark = mode === "dark" || (mode === "system" && systemDark);

  // Apply the theme to the document element.
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", isDark);
    root.dataset.theme = mode;
    root.style.colorScheme = isDark ? "dark" : "light";
  }, [isDark, mode]);

  const setMode = useCallback((next: ThemeMode) => {
    setModeState(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* ignore */
    }
  }, []);

  const cycle = useCallback(() => {
    setMode(mode === "light" ? "dark" : mode === "dark" ? "system" : "light");
  }, [mode, setMode]);

  const value = useMemo(
    () => ({ mode, isDark, setMode, cycle }),
    [mode, isDark, setMode, cycle],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error("useTheme must be used inside a ThemeProvider");
  }
  return context;
}
