/**
 * The VyDrill application shell.
 *
 * Provides the navigation model described in architecture §7.2, the theme
 * switcher, and the status indicator for the bundled binaries.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  CircleAlert,
  Download,
  Film,
  FolderOpen,
  Gauge,
  History,
  Library,
  ListVideo,
  Monitor,
  Moon,
  Settings as SettingsIcon,
  Sun,
  Waypoints,
} from "lucide-react";

import { Badge, Button, cn } from "@/components/ui";
import { useTheme } from "@/themes/ThemeProvider";
import type { AppStatus } from "@/types";
import { api } from "@/services/ipc";

import { Dashboard } from "@/features/dashboard/Dashboard";
import { Downloader } from "@/features/downloader/Downloader";
import { Playlist } from "@/features/playlist/Playlist";
import { Queue } from "@/features/queue/Queue";
import { Converter } from "@/features/converter/Converter";
import { LibraryScreen } from "@/features/library/Library";
import { HistoryScreen } from "@/features/history/History";
import { SettingsScreen } from "@/features/settings/Settings";
import { Diagnostics } from "@/features/diagnostics/Diagnostics";

export type ScreenId =
  | "dashboard"
  | "downloader"
  | "playlist"
  | "queue"
  | "converter"
  | "library"
  | "history"
  | "settings"
  | "diagnostics";

interface NavItem {
  id: ScreenId;
  label: string;
  icon: typeof Gauge;
  /** A short badge showing a live count, when meaningful. */
  count?: number;
}

const NAV_GROUPS: Array<{ heading: string | null; items: NavItem[] }> = [
  {
    heading: null,
    items: [
      { id: "dashboard", label: "Dashboard", icon: Gauge },
      { id: "downloader", label: "Downloader", icon: Download },
      { id: "playlist", label: "Playlist", icon: ListVideo },
    ],
  },
  {
    heading: "Library",
    items: [
      { id: "queue", label: "Queue", icon: Activity },
      { id: "converter", label: "Converter", icon: Waypoints },
      { id: "library", label: "Media Library", icon: Library },
      { id: "history", label: "History", icon: History },
    ],
  },
  {
    heading: "System",
    items: [
      { id: "settings", label: "Settings", icon: SettingsIcon },
      { id: "diagnostics", label: "Diagnostics", icon: Monitor },
    ],
  },
];

export function App() {
  const [screen, setScreen] = useState<ScreenId>("dashboard");
  const [status, setStatus] = useState<AppStatus | null>(null);
  const { mode, isDark, cycle } = useTheme();

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await api.status());
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    const timer = window.setInterval(() => void refreshStatus(), 5000);
    return () => window.clearInterval(timer);
  }, [refreshStatus]);

  const activeCount = status?.queue.counts
    ? (status.queue.counts.QUEUED ?? 0) +
      (status.queue.counts.DOWNLOADING ?? 0) +
      (status.queue.counts.PROCESSING ?? 0)
    : 0;

  const navGroups = useMemo(
    () =>
      NAV_GROUPS.map((group) => ({
        ...group,
        items: group.items.map((item) =>
          item.id === "queue" && activeCount > 0 ? { ...item, count: activeCount } : item,
        ),
      })),
    [activeCount],
  );

  const binariesHealthy = status?.binaries.healthy ?? false;

  return (
    <div className="flex h-full bg-background text-text">
      {/* -- Sidebar -- */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-border bg-surface">
        <div className="flex items-center gap-2.5 border-b border-border px-4 py-4">
          <BrandMark className="size-8" />
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold tracking-tight">VyDrill</p>
            <p className="truncate text-[11px] text-muted">From Stream to Storage</p>
          </div>
        </div>

        <nav className="flex-1 overflow-y-auto px-2.5 py-3">
          {navGroups.map((group, index) => (
            <div key={group.heading ?? index} className="mb-4 last:mb-0">
              {group.heading ? (
                <p className="mb-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-wider text-muted/70">
                  {group.heading}
                </p>
              ) : null}
              <ul className="space-y-0.5">
                {group.items.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => setScreen(item.id)}
                      aria-current={screen === item.id ? "page" : undefined}
                      className={cn(
                        "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm",
                        "transition-colors",
                        screen === item.id
                          ? "bg-primary-soft font-medium text-primary"
                          : "text-muted hover:bg-surface-sunken hover:text-text",
                      )}
                    >
                      <item.icon className="size-4 shrink-0" aria-hidden />
                      <span className="flex-1 truncate text-left">{item.label}</span>
                      {item.count ? (
                        <span className="rounded-full bg-primary px-1.5 py-0.5 text-[10px] font-semibold text-primary-foreground">
                          {item.count}
                        </span>
                      ) : null}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </nav>

        <div className="border-t border-border p-2.5">
          <button
            type="button"
            onClick={cycle}
            className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm text-muted transition-colors hover:bg-surface-sunken hover:text-text"
            title={`Theme: ${mode} (click to change)`}
          >
            {isDark ? <Moon className="size-4" aria-hidden /> : <Sun className="size-4" aria-hidden />}
            <span className="flex-1 text-left capitalize">{mode} theme</span>
          </button>

          <div
            className={cn(
              "mt-1 flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs",
              binariesHealthy ? "text-success" : "text-warning",
            )}
          >
            {binariesHealthy ? (
              <Film className="size-4 shrink-0" aria-hidden />
            ) : (
              <CircleAlert className="size-4 shrink-0" aria-hidden />
            )}
            <span className="flex-1 truncate">
              {binariesHealthy ? "FFmpeg ready" : "FFmpeg unavailable"}
            </span>
          </div>
        </div>
      </aside>

      {/* -- Main -- */}
      <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <ScreenHeader screen={screen} status={status} />
        <div className="flex-1 overflow-y-auto">
          <ScreenContent screen={screen} navigate={setScreen} />
        </div>
      </main>
    </div>
  );
}

function ScreenContent({
  screen,
  navigate,
}: {
  screen: ScreenId;
  navigate: (screen: ScreenId) => void;
}) {
  switch (screen) {
    case "dashboard":
      return <Dashboard navigate={navigate} />;
    case "downloader":
      return <Downloader />;
    case "playlist":
      return <Playlist />;
    case "queue":
      return <Queue />;
    case "converter":
      return <Converter />;
    case "library":
      return <LibraryScreen />;
    case "history":
      return <HistoryScreen />;
    case "settings":
      return <SettingsScreen />;
    case "diagnostics":
      return <Diagnostics />;
    default:
      return null;
  }
}

const SCREEN_TITLES: Record<ScreenId, { title: string; subtitle: string }> = {
  dashboard: { title: "Dashboard", subtitle: "Your media workspace at a glance" },
  downloader: { title: "Downloader", subtitle: "Fetch media from a permitted source" },
  playlist: { title: "Playlist", subtitle: "Select and download entire playlists" },
  queue: { title: "Queue", subtitle: "Monitor active and pending jobs" },
  converter: { title: "Converter", subtitle: "Transcode or remux local files" },
  library: { title: "Media Library", subtitle: "Everything VyDrill has produced" },
  history: { title: "History", subtitle: "Completed, failed and cancelled jobs" },
  settings: { title: "Settings", subtitle: "Preferences, paths and binaries" },
  diagnostics: { title: "Diagnostics", subtitle: "Versions, health and support bundles" },
};

function ScreenHeader({ screen, status }: { screen: ScreenId; status: AppStatus | null }) {
  const meta = SCREEN_TITLES[screen];

  const openOutputFolder = async () => {
    const folder = status?.paths.downloads;
    if (!folder) return;
    try {
      await api.reveal(folder);
    } catch (error) {
      console.error("Could not open the output folder", error);
    }
  };

  return (
    <header className="flex shrink-0 items-center justify-between gap-4 border-b border-border bg-surface px-6 py-3.5">
      <div className="min-w-0">
        <h1 className="text-[15px] font-semibold tracking-tight">{meta.title}</h1>
        <p className="truncate text-xs text-muted">{meta.subtitle}</p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {status?.platform.os === "browser" ? (
          <Badge tone="warning">Browser preview</Badge>
        ) : null}
        {status ? <Badge tone="neutral">v{status.version}</Badge> : null}
        <Button
          variant="ghost"
          size="icon"
          title="Open output folder"
          aria-label="Open output folder"
          onClick={() => void openOutputFolder()}
        >
          <FolderOpen className="size-4" aria-hidden />
        </Button>
      </div>
    </header>
  );
}

/**
 * The VyDrill mark — a drill bit forming a downward "stream to storage" arrow.
 */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} role="img" aria-label="VyDrill">
      <defs>
        <linearGradient id="vydrill-mark" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="var(--primary)" />
          <stop offset="100%" stopColor="var(--secondary)" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#vydrill-mark)" />
      <path
        d="M16 5.5 L21 13.5 L18.6 13.5 L18.6 22 L13.4 22 L13.4 13.5 L11 13.5 Z"
        fill="var(--primary-foreground)"
        opacity="0.95"
      />
      <path
        d="M9 25.5 L23 25.5"
        stroke="var(--primary-foreground)"
        strokeWidth="2.2"
        strokeLinecap="round"
        opacity="0.75"
      />
    </svg>
  );
}
