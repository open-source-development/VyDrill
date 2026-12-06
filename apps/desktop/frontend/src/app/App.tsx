/**
 * The VyDrill application shell.
 *
 * Provides the navigation model described in architecture §7.2, the theme
 * switcher, and the status indicator for the bundled binaries.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  CircleAlert,
  Download,
  Film,
  Gauge,
  History,
  Library,
  ListVideo,
  Monitor,
  Moon,
  MoreHorizontal,
  PlaySquare,
  Scale,
  Settings as SettingsIcon,
  Sun,
  Waypoints,
} from "lucide-react";

import { Badge, cn } from "@/components/ui";
import { APP_TAGLINE, APP_TITLE, IS_YOUTUBE_APP } from "@/config/app";
import { useTheme } from "@/themes/ThemeProvider";
import type { AppStatus } from "@/types";
import { api } from "@/services/ipc";
import { AUTHOR_SIGNATURE } from "@/app/author";

import { Dashboard } from "@/features/dashboard/Dashboard";
import { Downloader } from "@/features/downloader/Downloader";
import { Playlist } from "@/features/playlist/Playlist";
import { Queue } from "@/features/queue/Queue";
import { Converter } from "@/features/converter/Converter";
import { LibraryScreen } from "@/features/library/Library";
import { HistoryScreen } from "@/features/history/History";
import { SettingsScreen } from "@/features/settings/Settings";
import { Diagnostics } from "@/features/diagnostics/Diagnostics";
import { Stream } from "@/features/stream/Stream";
import { Legal } from "@/features/legal/Legal";

export type ScreenId =
  | "dashboard"
  | "downloader"
  | "stream"
  | "playlist"
  | "queue"
  | "converter"
  | "library"
  | "history"
  | "settings"
  | "diagnostics"
  | "legal";

interface NavItem {
  id: ScreenId;
  label: string;
  icon: typeof Gauge;
  /** A short badge showing a live count, when meaningful. */
  count?: number;
}

/** The width below which the phone-first shell is used. */
const COMPACT_LAYOUT_QUERY = "(max-width: 767px)";

/** Whether the application is currently in a phone-sized viewport. */
function useCompactLayout(): boolean {
  const [compact, setCompact] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia(COMPACT_LAYOUT_QUERY).matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(COMPACT_LAYOUT_QUERY);
    const update = () => setCompact(query.matches);
    update();

    // Chromium 37 has addListener(), while current browsers also provide the
    // standards-based event API.
    if (typeof query.addEventListener === "function") {
      query.addEventListener("change", update);
      return () => query.removeEventListener("change", update);
    }
    query.addListener(update);
    return () => query.removeListener(update);
  }, []);

  return compact;
}

/**
 * The navigation of the full application.
 *
 * Every screen the engine offers is here: the workspace, the downloader,
 * the player, the playlists and the library.
 */
const NAV_GROUPS: Array<{ heading: string | null; items: NavItem[] }> = [
  {
    heading: null,
    items: [
      { id: "dashboard", label: "Dashboard", icon: Gauge },
      { id: "downloader", label: "Downloader", icon: Download },
      { id: "stream", label: "Stream", icon: PlaySquare },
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
      { id: "legal", label: "Terms & Legal", icon: Scale },
    ],
  },
];

/**
 * The navigation of the YouTube player.
 *
 * The player does one thing, so it shows one working screen and the three
 * pages that describe the application itself: its settings, its diagnostics
 * and the terms every copy of it carries.
 */
const YOUTUBE_NAV_GROUPS: Array<{ heading: string | null; items: NavItem[] }> = [
  {
    heading: null,
    items: [{ id: "stream", label: "Stream", icon: PlaySquare }],
  },
  {
    heading: "System",
    items: [
      { id: "settings", label: "Settings", icon: SettingsIcon },
      { id: "diagnostics", label: "Diagnostics", icon: Monitor },
      { id: "legal", label: "Terms & Legal", icon: Scale },
    ],
  },
];

/** The signature shown in the corner of every screen. */
export { AUTHOR_SIGNATURE } from "@/app/author";

export function App() {
  // The YouTube application opens on the player: searching for a video and
  // watching it is the only thing it is for.
  const [screen, setScreen] = useState<ScreenId>(IS_YOUTUBE_APP ? "stream" : "dashboard");
  const [status, setStatus] = useState<AppStatus | null>(null);
  /**
   * Whether playback should continue on other screens.
   *
   * This is on by default: changing tabs must not silently kill a video
   * that the user has started. The checkbox in the Player card lets the
   * user turn it off when they deliberately want playback to stop when
   * they leave the Stream screen.
   */
  const [backgroundPlayback, setBackgroundPlayback] = useState(true);
  /** Whether the video is currently floating in Picture-in-Picture. */
  const [pictureInPictureActive, setPictureInPictureActive] = useState(false);
  /**
   * Whether the Stream screen has ever been opened.
   *
   * Once it has, its component stays mounted for the lifetime of the
   * application. Navigation changes its visibility, not its identity, so
   * returning to it can never produce a fresh, empty screen.
   */
  const [streamVisited, setStreamVisited] = useState(false);
  const { mode, isDark, cycle } = useTheme();
  const compact = useCompactLayout();
  const contentRef = useRef<HTMLDivElement | null>(null);

  /** Move to a screen without tearing down the Stream screen. */
  const navigate = useCallback((next: ScreenId) => {
    setScreen(next);
    if (next === "stream") setStreamVisited(true);
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await api.status());
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    // The status card is decorative once read; it does not need the phone's
    // attention. A hidden application is not woken at all, and a visible one
    // is asked every few seconds — the engine's own events carry anything
    // urgent.
    const tick = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshStatus();
    };
    const timer = window.setInterval(tick, 15_000);
    const onVisible = () => {
      if (!document.hidden) void refreshStatus();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refreshStatus]);

  /*
   * A new screen always begins at its top.
   *
   * The content area is one scroll container for every screen, so without
   * this reset a screen opened after a long one could begin halfway down,
   * with its controls already out of view.
   */
  useEffect(() => {
    const content = contentRef.current;
    if (!content) return;
    content.scrollTop = 0;
    content.scrollLeft = 0;
  }, [screen]);

  const activeCount = status?.queue.counts
    ? (status.queue.counts.QUEUED ?? 0) +
      (status.queue.counts.DOWNLOADING ?? 0) +
      (status.queue.counts.PROCESSING ?? 0)
    : 0;

  const navGroups = useMemo(
    () =>
      (IS_YOUTUBE_APP ? YOUTUBE_NAV_GROUPS : NAV_GROUPS).map((group) => ({
        ...group,
        items: group.items.map((item) =>
          item.id === "queue" && activeCount > 0 ? { ...item, count: activeCount } : item,
        ),
      })),
    [activeCount],
  );

  const binariesHealthy = status?.binaries.healthy ?? false;

  return (
    <div
      className={cn(
        "flex h-full bg-background text-text",
        compact ? "flex-col" : "flex-row",
      )}
    >
      {/* -- Desktop sidebar -- */}
      {!compact ? (
      <aside
        className="flex h-full min-h-0 w-[72px] shrink-0 flex-col overflow-hidden border-r border-border bg-surface lg:w-60"
        aria-label="Application navigation"
      >
        <div className="flex items-center justify-center gap-2.5 border-b border-border px-2 py-3 lg:justify-start lg:px-4">
          <BrandMark className="h-7 w-auto shrink-0" />
          <div className="hidden min-w-0 lg:block">
            <p className="truncate text-sm font-semibold tracking-tight">{APP_TITLE}</p>
            <p className="truncate text-[11px] text-muted">{APP_TAGLINE}</p>
          </div>
        </div>

        <nav className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 py-0.5 lg:px-2.5">
          {navGroups.map((group, index) => (
            <div key={group.heading ?? index} className="mb-1 last:mb-0">
              {group.heading ? (
                <p className="mb-0.5 hidden px-2.5 text-[10px] font-semibold uppercase tracking-wider text-muted/70 lg:block">
                  {group.heading}
                </p>
              ) : null}
              <ul className="space-y-0.5">
                {group.items.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => navigate(item.id)}
                      aria-current={screen === item.id ? "page" : undefined}
                      aria-label={item.label}
                      title={item.label}
                      className={cn(
                        "relative flex w-full items-center justify-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px] leading-4",
                        "transition-colors lg:justify-start lg:px-2.5",
                        screen === item.id
                          ? "bg-primary-soft font-medium text-primary"
                          : "text-muted hover:bg-surface-sunken hover:text-text",
                      )}
                    >
                      <item.icon className="size-4 shrink-0" aria-hidden />
                      <span className="hidden flex-1 truncate text-left lg:block">
                        {item.label}
                      </span>
                      {item.count ? (
                        <span className="absolute right-0.5 top-0 min-w-4 rounded-full bg-primary px-1 py-0.5 text-center text-[9px] font-semibold leading-3 text-primary-foreground lg:static lg:text-[10px]">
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

        <div className="border-t border-border p-2">
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={cycle}
              className="flex min-w-0 flex-1 items-center justify-center gap-2 rounded-lg px-1.5 py-1 text-xs text-muted transition-colors hover:bg-surface-sunken hover:text-text lg:justify-start lg:px-2"
              title={`Theme: ${mode} (click to change)`}
              aria-label={`Theme: ${mode}. Click to change.`}
            >
              {isDark ? <Moon className="size-4 shrink-0" aria-hidden /> : <Sun className="size-4 shrink-0" aria-hidden />}
              <span className="hidden truncate capitalize lg:block">{mode}</span>
            </button>

            <div
              className={cn(
                "flex min-w-0 flex-[1.4] items-center justify-center gap-1.5 rounded-lg px-1.5 py-1 text-[11px] lg:justify-start lg:px-2",
                binariesHealthy ? "text-success" : "text-warning",
              )}
              title={binariesHealthy ? "FFmpeg is ready" : "FFmpeg is unavailable"}
              aria-label={binariesHealthy ? "FFmpeg is ready" : "FFmpeg is unavailable"}
            >
              {binariesHealthy ? (
                <Film className="size-3.5 shrink-0" aria-hidden />
              ) : (
                <CircleAlert className="size-3.5 shrink-0" aria-hidden />
              )}
              <span className="hidden truncate lg:block">
                {binariesHealthy ? "FFmpeg ready" : "FFmpeg missing"}
              </span>
            </div>
          </div>
        </div>
      </aside>
      ) : null}

      {/* -- Main -- */}
      <main className="@container flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <ScreenHeader
          screen={screen}
          status={status}
          pictureInPictureActive={pictureInPictureActive}
          compact={compact}
          themeMode={mode}
          isDark={isDark}
          onCycleTheme={cycle}
          binariesHealthy={binariesHealthy}
        />
        <div
          ref={contentRef}
          data-testid="screen-scroll"
          className={cn(
            "relative min-h-0 flex-1 overscroll-contain [scrollbar-gutter:stable]",
            screen === "dashboard" ? "overflow-hidden" : "overflow-y-auto",
          )}
        >
          <ScreenContent screen={screen} navigate={navigate} />

          {/*
            The Stream component has one stable home in the tree. After the
            user has opened it once, changing tabs only changes its
            visibility: it is never unmounted and recreated. The media
            element, its position, its speed, the discovered media and the
            engine session therefore survive every navigation, and coming
            back to Stream shows the same player rather than an empty page.
          */}
          {streamVisited ? (
            <div
              className={cn(
                screen === "stream"
                  ? "relative z-10"
                  : "pointer-events-none absolute inset-0 z-0 opacity-0",
              )}
              aria-hidden={screen !== "stream"}
              inert={screen !== "stream"}
            >
              <Stream
                active={screen === "stream"}
                backgroundPlayback={backgroundPlayback}
                onBackgroundPlaybackChange={setBackgroundPlayback}
                pictureInPictureActive={pictureInPictureActive}
                onPictureInPictureChange={setPictureInPictureActive}
              />
            </div>
          ) : null}
        </div>

        {/* -- Signature -- */}
        <div className="flex shrink-0 items-center justify-end px-4 pb-2 pt-1 lg:px-6 lg:pb-3">
          <span
            className="pointer-events-none rounded-full border border-signature/25 bg-signature-soft px-3 py-1 font-sans text-[11px] font-bold tracking-tight text-signature"
            title={AUTHOR_SIGNATURE}
          >
            {AUTHOR_SIGNATURE}
          </span>
        </div>
      </main>

      {compact ? (
        <MobileNavigation
          groups={navGroups}
          screen={screen}
          onNavigate={navigate}
        />
      ) : null}
    </div>
  );
}

/** The phone-first navigation bar shown at the bottom of a small screen. */
function MobileNavigation({
  groups,
  screen,
  onNavigate,
}: {
  groups: Array<{ heading: string | null; items: NavItem[] }>;
  screen: ScreenId;
  onNavigate: (screen: ScreenId) => void;
}) {
  const [moreOpen, setMoreOpen] = useState(false);
  const items = groups.flatMap((group) => group.items);
  const primary = items.filter((item) =>
    new Set<ScreenId>(["dashboard", "downloader", "stream", "playlist"]).has(item.id),
  );
  const secondary = items.filter(
    (item) => !new Set<ScreenId>(["dashboard", "downloader", "stream", "playlist"]).has(item.id),
  );
  const secondaryActive = secondary.some((item) => item.id === screen);

  const choose = (item: NavItem) => {
    onNavigate(item.id);
    setMoreOpen(false);
  };

  useEffect(() => {
    if (!moreOpen) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMoreOpen(false);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [moreOpen]);

  const itemClass = (active: boolean) =>
    cn(
      "relative flex min-w-0 flex-1 flex-col items-center justify-center gap-0.5 rounded-lg px-1 py-1 text-[10px] leading-3",
      active ? "bg-primary-soft font-semibold text-primary" : "text-muted",
    );

  return (
    <div className="relative shrink-0 border-t border-border bg-surface">
      {moreOpen ? (
        <div
          id="mobile-more-menu"
          role="group"
          aria-label="More screens"
          className="absolute bottom-full left-0 right-0 z-50 max-h-[55dvh] overflow-y-auto overscroll-contain border-t border-border bg-surface p-2 shadow-lg"
        >
          <div className="grid grid-cols-3 gap-1">
            {secondary.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => choose(item)}
                aria-current={screen === item.id ? "page" : undefined}
                className={cn(
                  "flex min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-left text-xs",
                  screen === item.id
                    ? "bg-primary-soft font-semibold text-primary"
                    : "text-muted hover:bg-surface-sunken hover:text-text",
                )}
              >
                <item.icon className="size-4 shrink-0" aria-hidden />
                <span className="min-w-0 truncate">{item.label}</span>
              </button>
            ))}
          </div>
        </div>
      ) : null}

      <nav
        aria-label="Application navigation"
        className="grid shrink-0 grid-cols-5 gap-0.5 px-1 py-1"
      >
        {primary.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => choose(item)}
            aria-current={screen === item.id ? "page" : undefined}
            aria-label={item.label}
            title={item.label}
            className={itemClass(screen === item.id)}
          >
            <item.icon className="size-4 shrink-0" aria-hidden />
            <span className="max-w-full truncate text-center">{item.label}</span>
          </button>
        ))}
        <button
          type="button"
          onClick={() => setMoreOpen((open) => !open)}
          aria-label="More screens"
          aria-expanded={moreOpen}
          aria-controls="mobile-more-menu"
          title="More screens"
          className={itemClass(secondaryActive)}
        >
          <MoreHorizontal className="size-4 shrink-0" aria-hidden />
          <span className="max-w-full truncate text-center">More</span>
          {secondary.find((item) => item.count)?.count ? (
            <span className="absolute right-1 top-0 min-w-4 rounded-full bg-primary px-1 text-center text-[9px] font-semibold leading-4 text-primary-foreground">
              {secondary.find((item) => item.count)?.count}
            </span>
          ) : null}
        </button>
      </nav>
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
  if (IS_YOUTUBE_APP) {
    // The YouTube player carries four screens: the player itself, the
    // settings, the diagnostics and the terms.  The other screens are not
    // part of this application, and their code is not carried by it.
    switch (screen) {
      case "stream":
        // The Stream component is rendered by the shell itself, so it can
        // remain mounted when the user visits another screen.
        return null;
      case "settings":
        return <SettingsScreen />;
      case "diagnostics":
        return <Diagnostics />;
      case "legal":
        return <Legal />;
      default:
        return null;
    }
  }

  switch (screen) {
    case "dashboard":
      return <Dashboard navigate={navigate} />;
    case "downloader":
      return <Downloader />;
    case "stream":
      // The Stream component is rendered by the shell itself, so it can
      // remain mounted when the user visits another screen.
      return null;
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
    case "legal":
      return <Legal />;
    default:
      return null;
  }
}

const SCREEN_TITLES: Record<ScreenId, { title: string; subtitle: string }> = {
  dashboard: { title: "Dashboard", subtitle: "Your media workspace at a glance" },
  downloader: { title: "Downloader", subtitle: "Fetch media from a permitted source" },
  stream: {
    title: "Stream",
    subtitle: IS_YOUTUBE_APP
      ? "Search, play and shape the sound of a YouTube video"
      : "Play a video straight away — no adverts, no overlays, no tracking",
  },
  playlist: { title: "Playlist", subtitle: "Select and download entire playlists" },
  queue: { title: "Queue", subtitle: "Monitor active and pending jobs" },
  converter: { title: "Converter", subtitle: "Transcode or remux local files" },
  library: { title: "Media Library", subtitle: "Everything VyDrill has produced" },
  history: { title: "History", subtitle: "Completed, failed and cancelled jobs" },
  settings: { title: "Settings", subtitle: "Preferences, paths and binaries" },
  diagnostics: { title: "Diagnostics", subtitle: "Versions, health and support bundles" },
  legal: {
    title: "Terms & Legal",
    subtitle: "The licence, what you are responsible for, and the third-party notices",
  },
};

function ScreenHeader({
  screen,
  status,
  pictureInPictureActive,
  compact,
  themeMode,
  isDark,
  onCycleTheme,
  binariesHealthy,
}: {
  screen: ScreenId;
  status: AppStatus | null;
  pictureInPictureActive: boolean;
  compact: boolean;
  themeMode: string;
  isDark: boolean;
  onCycleTheme: () => void;
  binariesHealthy: boolean;
}) {
  const meta = SCREEN_TITLES[screen];

  return (
    <header className="flex shrink-0 items-center justify-between gap-2 border-b border-border bg-surface px-3 py-2.5 sm:gap-3 sm:px-4 sm:py-3 lg:gap-4 lg:px-6 lg:py-3.5">
      <div className={cn("flex min-w-0 items-center", compact ? "gap-3" : "gap-2.5")}>
        {compact ? <BrandMark className="h-7 w-12 shrink-0" /> : null}
        <div className="min-w-0 flex-1 overflow-hidden">
          <h1 className="truncate text-[15px] font-semibold tracking-tight">{meta.title}</h1>
          <p className="hidden truncate text-xs text-muted sm:block">{meta.subtitle}</p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        {pictureInPictureActive ? (
          <Badge tone="secondary" className="hidden sm:inline-flex">
            Picture-in-Picture
          </Badge>
        ) : null}
        {compact ? (
          <>
            <span
              className={cn(
                "flex size-8 items-center justify-center rounded-lg",
                binariesHealthy ? "text-success" : "text-warning",
              )}
              title={binariesHealthy ? "FFmpeg is ready" : "FFmpeg is unavailable"}
              aria-label={binariesHealthy ? "FFmpeg is ready" : "FFmpeg is unavailable"}
            >
              {binariesHealthy ? (
                <Film className="size-4" aria-hidden />
              ) : (
                <CircleAlert className="size-4" aria-hidden />
              )}
            </span>
            <button
              type="button"
              onClick={onCycleTheme}
              className="flex size-8 items-center justify-center rounded-lg text-muted"
              title={`Theme: ${themeMode} (click to change)`}
              aria-label={`Theme: ${themeMode}. Click to change.`}
            >
              {isDark ? <Moon className="size-4" aria-hidden /> : <Sun className="size-4" aria-hidden />}
            </button>
          </>
        ) : null}
        {status ? (
          <Badge tone="neutral" className={compact ? "hidden sm:inline-flex" : undefined}>
            v{status.version}
          </Badge>
        ) : null}
      </div>
    </header>
  );
}

/**
 * The VyDrill mark — the brand artwork, not a drawn approximation.
 *
 * The light and dark variants are the same symbol rendered for the two
 * themes, so the mark always sits on a background it was designed for.
 */
export function BrandMark({ className }: { className?: string }) {
  const { isDark } = useTheme();
  return (
    <img
      src={isDark ? "/mark-dark.png" : "/mark-light.png"}
      alt="VyDrill"
      className={cn("object-contain", className)}
      draggable={false}
    />
  );
}
