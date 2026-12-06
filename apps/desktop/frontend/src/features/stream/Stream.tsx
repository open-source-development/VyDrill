/**
 * The Stream screen.
 *
 * Plays a video straight away, without the adverts, the overlays and the
 * tracking a web player brings with it. The media itself is served by the
 * local bridge, so nothing but the video ever leaves the machine.
 *
 * Three delivery modes exist, and the screen is explicit about which one is
 * in use:
 *
 * * **proxy** — the source offers a single file that already carries a video
 *   and an audio track. It is streamed through the bridge without touching
 *   the disk, so playback starts immediately and seeking works.
 * * **live** — the source offers the two separately. They are joined into a
 *   fragmented MP4 as they arrive, so playback starts after a second or two
 *   rather than after the whole video has been downloaded.
 * * **prepare** — the source offers streams that cannot be carried by a
 *   playable MP4. They are fetched once and merged into the cache, and the
 *   result is streamed from disk.
 *
 * A **playlist** can be played as well: the entries are listed, the user
 * picks one, and the player can move to the next or the previous item.
 *
 * Scope note: VyDrill only streams content the user owns, is licensed to
 * use, or that the source explicitly permits to be downloaded.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  Download,
  Film,
  Info,
  ListVideo,
  Loader2,
  Music2,
  PanelTopOpen,
  PictureInPicture2,
  PlayCircle,
  Radio,
  Square,
} from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Label,
  Progress,
  Select,
  cn,
} from "@/components/ui";
import { DurationChip, UrlInput } from "@/components/JobBits";
import { IS_YOUTUBE_APP } from "@/config/app";
import { MusicStudio } from "@/features/music/MusicStudio";
import { api, streamUrl } from "@/services/ipc";
import { formatBytes, truncate } from "@/lib/format";
import type {
  JobConfig,
  MediaFormat,
  MediaInfo,
  PlaylistEntry,
  PlaylistInfo,
  SourceSearchResult,
  StreamSession,
} from "@/types";

import { Player, type PlayerHandle } from "./Player";
import { SourceSearch } from "./SourceSearch";
import {
  ANDROID_DEFAULT_MAX_FPS,
  ANDROID_DEFAULT_MAX_HEIGHT,
  isAndroidPlayback,
  requiresLegacyPlayback,
} from "./compatibility";
import { selectDefaultVideoFormat } from "./playbackDefaults";
import { deliveryLabel } from "./options";

type Stage = "idle" | "inspecting" | "ready" | "error";

/** How long metadata inspection may take before the screen reports failure. */
const INSPECT_TIMEOUT_MS = 60_000;

/** How long opening a playback session may take before it is reported failed. */
const OPEN_TIMEOUT_MS = 90_000;

/** How long a backend session may remain in the preparing state. */
const PREPARE_TIMEOUT_MS = 180_000;

/** How often a preparing session is checked. */
const PREPARE_POLL_INTERVAL_MS = 700;

/** How long one status request may take before it is treated as failed. */
const PREPARE_STATUS_TIMEOUT_MS = 10_000;

/** How many consecutive failed status checks end the preparation. */
const PREPARE_MAX_STATUS_FAILURES = 3;

/** Wait for one operation, but never longer than the stated deadline. */
function withTimeout<T>(
  operation: Promise<T>,
  milliseconds: number,
  message: string,
  onTimeout?: () => void,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      onTimeout?.();
      reject(new Error(message));
    }, milliseconds);
    operation.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        window.clearTimeout(timer);
        reject(error);
      },
    );
  });
}

/** The quality ceilings the user can choose from. */
const QUALITY_CHOICES = [
  { label: "Best available", value: 0 },
  { label: "Up to 1080p", value: 1080 },
  { label: "Up to 720p", value: 720 },
  { label: "Up to 480p", value: 480 },
  { label: "Up to 360p", value: 360 },
];

/**
 * The quality ladder the YouTube service offers.
 *
 * The service names its streams after the format number and the picture
 * height — 144p, 240p, 360p, 720p, 1080p and the two large ones it calls
 * 2K and 4K.  The YouTube application shows those names, so the list reads
 * the same as the list on the site itself.
 */
const YOUTUBE_QUALITY_LABELS: Record<number, string> = {
  144: "144p",
  240: "240p",
  360: "360p",
  480: "480p",
  720: "720p",
  1080: "1080p",
  1440: "2K",
  2160: "4K",
};

/** The quality ceilings of the YouTube ladder, from the best downwards. */
export const YOUTUBE_QUALITY_CHOICES = [
  { label: "Best available", value: 0 },
  { label: "Up to 4K (2160p)", value: 2160 },
  { label: "Up to 2K (1440p)", value: 1440 },
  { label: "Up to 1080p", value: 1080 },
  { label: "Up to 720p", value: 720 },
  { label: "Up to 480p", value: 480 },
  { label: "Up to 360p", value: 360 },
  { label: "Up to 240p", value: 240 },
  { label: "Up to 144p", value: 144 },
];

/**
 * The name a quality is shown under.
 *
 * The YouTube application uses the names of the service itself; the full
 * application keeps the name the engine reports.
 */
export function qualityLabel(format: MediaFormat): string {
  if (!IS_YOUTUBE_APP) return format.quality_label;
  const height = format.height ?? 0;
  const label = YOUTUBE_QUALITY_LABELS[height];
  if (label === undefined) return format.quality_label;
  return format.fps && format.fps >= 50 ? `${label}${Math.round(format.fps)}` : label;
}

/** The video codecs a browser can play back inside an MP4. */
const MP4_VIDEO_CODECS = new Set(["avc1", "avc", "h264", "h.264", "x264", "avc3"]);

/** The audio codecs a browser can play back inside an MP4. */
const MP4_AUDIO_CODECS = new Set(["mp4a", "aac", "aac_latm"]);

/**
 * The audio rates the player offers.
 *
 * The source itself rarely carries more than about 130 kbps, so a higher
 * rate means the sound is re-encoded on the way past. The file grows, but
 * the quality does not: a lossy re-encode cannot restore detail the
 * source never had. The list stops at 640 kbps, which is where the
 * streaming services put their own highest quality.
 */
const STREAM_AUDIO_RATES = ["128", "192", "256", "320", "640"];

/**
 * Whether a codec is one a browser can play back.
 *
 * The names come from the source, so they carry the usual decorations:
 * ``avc1.640028``, ``mp4a.40.2``. Only the part before the first dot says
 * which codec it is.
 */
function codecMatches(codec: string | null | undefined, allowed: Set<string>): boolean {
  if (!codec) return false;
  const name = codec.trim().toLowerCase();
  if (!name || name === "none" || name === "unknown") return false;
  return allowed.has(name.split(".", 1)[0]);
}

/**
 * Whether a playlist entry is the item that is being played.
 *
 * The source key is the identifier the source itself uses, so it is the
 * surest sign. The URL is the fallback, and the playlist parameters are
 * taken off it first: the same item is reached through two different links
 * when one of them carries the playlist.
 */
function isSameItem(entry: PlaylistEntry, media: MediaInfo, target: string): boolean {
  if (entry.source_key && media.source_key && entry.source_key === media.source_key) return true;
  return withoutPlaylistParams(entry.url) === withoutPlaylistParams(target);
}

/** The URL without the parameters that name a playlist. */
function withoutPlaylistParams(url: string): string {
  try {
    const parsed = new URL(url);
    parsed.searchParams.delete("list");
    parsed.searchParams.delete("index");
    parsed.searchParams.delete("start_radio");
    parsed.searchParams.delete("playlist");
    return parsed.toString();
  } catch {
    return url;
  }
}

export interface StreamProps {
  /** Whether the Stream screen is currently visible. */
  active?: boolean;
  /**
   * Whether playback should continue when the user visits another screen.
   *
   * The value is controlled by the application shell so that the setting
   * survives while the Stream screen is out of view.
   */
  backgroundPlayback?: boolean;
  /** Called when the user turns background playback on or off. */
  onBackgroundPlaybackChange?: (enabled: boolean) => void;
  /** Whether the video is currently floating in Picture-in-Picture. */
  pictureInPictureActive?: boolean;
  /** Called when Picture-in-Picture is entered or left. */
  onPictureInPictureChange?: (active: boolean) => void;
}

export function Stream({
  active = true,
  backgroundPlayback,
  onBackgroundPlaybackChange,
  pictureInPictureActive,
  onPictureInPictureChange,
}: StreamProps = {}) {
  const [url, setUrl] = useState("");
  const [stage, setStage] = useState<Stage>("idle");
  const [error, setError] = useState<string | null>(null);
  /** A playback failure that belongs in the Player card, not the URL field. */
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [session, setSession] = useState<StreamSession | null>(null);
  const [formatId, setFormatId] = useState<string>("");
  /**
   * Whether playback is running in Android's WebView.
   *
   * The answer does not change while the screen is alive.  It decides the
   * first quality and frame rate, so that a phone does not begin by asking
   * FFmpeg to transcode a 4K/60 video.
   */
  const androidPlayback = useMemo(() => isAndroidPlayback(), []);
  const [maxHeight, setMaxHeight] = useState(() =>
    androidPlayback ? ANDROID_DEFAULT_MAX_HEIGHT : 0,
  );
  const [opening, setOpening] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  // -- audio ---------------------------------------------------------------

  /**
   * Whether the loudness of the sound is levelled to the streaming target.
   *
   * The sound is re-encoded on the way past when it is, which means the
   * stream is written by FFmpeg rather than relayed from the source.
   */
  const [enhanceAudio, setEnhanceAudio] = useState(false);
  /** The rate the sound is carried at, in kbps. Empty means "as it is". */
  const [audioBitrate, setAudioBitrate] = useState("");
  /**
   * Whether playback carries only the source's music.
   *
   * The engine selects an audio track instead of a video format, so no
   * picture is fetched or decoded. Turning this on during playback reopens
   * the session at the current position.
   */
  const [musicOnly, setMusicOnly] = useState(false);

  // -- playlist ------------------------------------------------------------

  const [playlist, setPlaylist] = useState<PlaylistInfo | null>(null);
  /**
   * The index of the item that is playing in the list beside it.
   *
   * It is **-1** when the video that is playing is not one of the items of
   * the list — which is the case for a single video and the videos the
   * source offers as a follow-up to it. The list then begins with what
   * comes next, and the player moves on to its first item.
   */
  const [entryIndex, setEntryIndex] = useState(0);
  const [autoNext, setAutoNext] = useState(true);

  // -- player --------------------------------------------------------------

  const [rate, setRate] = useState(1);
  /**
   * Where the player is, in seconds.
   *
   * The music studio watches it, so that the loop can be carried out and
   * the crossfade can bring the sound down as the track runs out.
   */
  const [playerPosition, setPlayerPosition] = useState(0);
  const [switching, setSwitching] = useState(false);
  /**
   * Background playback in an uncontrolled use of this screen.
   *
   * The desktop shell supplies the value so that it survives while the
   * Stream screen is hidden; the local copy keeps the screen usable on its
   * own in tests and as a standalone component. It is enabled by default so
   * a tab change never stops a video unexpectedly.
   */
  const [localBackgroundPlayback, setLocalBackgroundPlayback] = useState(true);
  /** Picture-in-Picture state for an uncontrolled use of this screen. */
  const [localPictureInPictureActive, setLocalPictureInPictureActive] = useState(false);
  /** Whether the current web view can provide Picture-in-Picture. */
  const [pictureInPictureSupported, setPictureInPictureSupported] = useState<boolean | null>(
    null,
  );
  /** The position to restore once the new media has loaded. */
  const [restoreAt, setRestoreAt] = useState<number | null>(null);
  /**
   * The session whose media the player is showing.
   *
   * A quality change opens a new session while the old one is still
   * playing. The player keeps showing the old media — with its controls,
   * its speed and its position — until the new one is ready, so nothing
   * blinks and nothing has to be set again.
   */
  const [playingSession, setPlayingSession] = useState<StreamSession | null>(null);

  const sessionRef = useRef<StreamSession | null>(null);
  /** The session that is being replaced; it is closed once the new one plays. */
  const replacedRef = useRef<StreamSession | null>(null);
  /** The position the player is at, in the timeline of the source. */
  const positionRef = useRef(0);
  /** The Player that owns the media element and its PiP actions. */
  const playerRef = useRef<PlayerHandle | null>(null);
  /** The player card, brought into view after a phone search is inspected. */
  const playerCardRef = useRef<HTMLDivElement | null>(null);
  /**
   * The newest open request.
   *
   * A request that resolves after a newer request, Stop, or unmount is
   * stale. Its backend session is closed instead of being attached to a
   * screen that is no longer showing it.
   */
  const openRequestRef = useRef(0);

  /** Whether playback should survive a move to another screen. */
  const backgroundEnabled = backgroundPlayback ?? localBackgroundPlayback;
  /** Whether the video is currently floating. */
  const pictureInPictureEnabled =
    pictureInPictureActive ?? localPictureInPictureActive;

  /** Turn background playback on or off. */
  const changeBackgroundPlayback = useCallback(
    (enabled: boolean) => {
      if (backgroundPlayback === undefined) setLocalBackgroundPlayback(enabled);
      onBackgroundPlaybackChange?.(enabled);
      setNotice(
        enabled
          ? "Background playback is on. You can use the other screens without stopping the video."
          : "Background playback is off. Leaving the Stream screen will pause the video " +
            "unless Picture-in-Picture is active.",
      );
    },
    [backgroundPlayback, onBackgroundPlaybackChange],
  );

  /** Follow the player's Picture-in-Picture state. */
  const changePictureInPicture = useCallback(
    (active: boolean) => {
      if (pictureInPictureActive === undefined) setLocalPictureInPictureActive(active);
      onPictureInPictureChange?.(active);
    },
    [onPictureInPictureChange, pictureInPictureActive],
  );

  /** Follow the web view's Picture-in-Picture capability. */
  const changePictureInPictureSupport = useCallback((supported: boolean) => {
    setPictureInPictureSupported(supported);
  }, []);

  // -- inspection ---------------------------------------------------------

  /** The media of the item that is being played. */
  const targetUrl = info?.url || url.trim();

  /**
   * Load the metadata and the format list of one item.
   *
   * The extraction asks for the addresses another program may open, because
   * the player reads the media with FFmpeg rather than with the extractor
   * that discovered it. The engine remembers it, so pressing Play straight
   * afterwards does not fetch everything a second time.
   *
   * A playlist entry can resolve to a playlist again — a watch link that
   * carries a playlist parameter — so the first item of that playlist is
   * used instead of giving up.
   */
  const loadMedia = useCallback(async (target: string) => {
    const result = await api.discover(target, { forPlayback: true });
    if (result.kind === "playlist" && result.playlist) {
      const first = result.playlist.entries[0];
      if (!first) throw new Error("That playlist has no playable items.");
      const nested = await api.discover(first.url, { forPlayback: true });
      if (nested.kind !== "media" || !nested.media) {
        throw new Error("That item could not be read.");
      }
      return nested.media;
    }
    if (!result.media) throw new Error("That item could not be read.");
    return result.media;
  }, []);

  /**
   * Pick the format the player starts with.
   *
   * A combined stream is preferred on the desktop: it carries its own audio
   * track, so it starts playing at once.  The cap is an upper bound — the
   * user asks for "up to 720p", not "exactly 720p" — so the best stream
   * within it wins.  When the source offers nothing that low, the best it
   * does offer is used instead of refusing to play.
   *
   * Android starts with a 720p/30-frame ceiling and prefers H.264 that can
   * be carried as it is.  That avoids the 4K/60 re-encode which could keep
   * the player waiting for tens of seconds.  Every quality remains available
   * in the list, so this only changes the first stream and not the user's
   * choices.
   */
  const chooseDefaultFormat = useCallback(
    (media: MediaInfo, cap: number = maxHeight) =>
      selectDefaultVideoFormat(media.formats, {
        maxHeight: cap,
        maxFps: androidPlayback ? ANDROID_DEFAULT_MAX_FPS : null,
        preferCopyable: androidPlayback,
      }),
    [androidPlayback, maxHeight],
  );

  /**
   * Fetch the videos the source offers as a follow-up to this one.
   *
   * This is what "play the next video" means for a single video: the
   * source knows which videos belong with it, and the player moves on to
   * them by itself when the current one ends.
   */
  const attachRelated = useCallback(async (target: string) => {
    try {
      const { playlist: found } = await api.discoverRelated(target);
      if (!found || found.entries.length < 1) return;
      setPlaylist(found);
      // The video that is playing is **not** one of these items — it is the
      // one they follow. The list therefore begins with what comes next,
      // and the player moves on to its first item.
      setEntryIndex(-1);
      setNotice(
        `The player moves on to the next of ${found.entries.length} videos ` +
          "when this one ends.",
      );
    } catch {
      // The source offers no follow-up videos — the player stops at the end.
    }
  }, []);

  /**
   * Look for the list of videos that follow this one.
   *
   * A watch link that carries a ``list`` parameter is one video of a
   * playlist: the video itself is what the user asked for, but the list
   * beside it is what lets the player move on to the next item when this
   * one ends. The list is fetched in the background, so the video starts
   * straight away either way.
   *
   * A video that is **not** part of a playlist is given the list the source
   * itself offers — the videos it puts next to this one — so the player
   * has somewhere to move on to as well.
   */
  const attachPlaylist = useCallback(async (target: string, media: MediaInfo) => {
    try {
      const { playlist: found } = await api.discoverPlaylist(target);
      if (!found || found.entries.length < 2) {
        // The video is not part of a playlist. The source's own list of
        // what follows it is used instead, so the player can still move on.
        await attachRelated(target);
        return;
      }

      const index = found.entries.findIndex((entry) => isSameItem(entry, media, target));
      setPlaylist(found);
      // An index of -1 means the video that is playing is not one of the
      // items of this list — the list then begins with what comes next.
      setEntryIndex(index);
      setNotice(
        `This video is item ${index + 1} of a playlist of ` +
          `${found.entries.length}. The player moves on to the next item when it ends.`,
      );
    } catch {
      // The source does not know a playlist — try its own list of what
      // follows the video.
      await attachRelated(target);
    }
  }, [attachRelated]);

  /** Release the playback sessions, if there are any. */
  const stop = useCallback(async () => {
    // Any open request that is still in flight is stale now. Its result is
    // closed when it arrives instead of being attached to this screen.
    openRequestRef.current += 1;

    const player = playerRef.current;
    if (player) {
      try {
        await player.leavePictureInPicture();
      } catch {
        // The native window may already have gone.
      }
    }

    const current = sessionRef.current;
    const replaced = replacedRef.current;
    sessionRef.current = null;
    replacedRef.current = null;
    setSession(null);
    setPlayingSession(null);
    setPlaybackError(null);
    changePictureInPicture(false);
    for (const target of [current, replaced]) {
      if (!target) continue;
      try {
        await api.closeStream(target.session_id);
      } catch {
        // The session is gone either way.
      }
    }
  }, [changePictureInPicture]);

  /**
   * Inspect one exact target.
   *
   * The target is passed in rather than read from the URL field, so a result
   * chosen from search can never be inspected against a stale field value.
   */
  const inspectTarget = useCallback(async (target: string) => {
    const cleanTarget = target.trim();
    if (!cleanTarget) return;

    // Whatever was playing is released before the new item is looked at.
    await stop();

    setStage("inspecting");
    setError(null);
    setPlaybackError(null);
    setNotice(null);
    setInfo(null);
    setSession(null);
    setPlayingSession(null);
    setPlaylist(null);
    setEntryIndex(0);
    sessionRef.current = null;

    try {
      const result = await withTimeout(
        api.discover(cleanTarget, { forPlayback: true }),
        INSPECT_TIMEOUT_MS,
        "The video could not be inspected within one minute. Check the connection and try again.",
      );
      if (result.kind === "playlist") {
        // The URL is a playlist: list its items and load the first one.
        // The listing came with the discovery, so it is not fetched again.
        const found = result.playlist!;
        if (!found.entries.length) {
          setError("That playlist has no playable items.");
          setStage("error");
          return;
        }
        setPlaylist(found);
        setEntryIndex(0);
        const media = await withTimeout(
          loadMedia(found.entries[0].url),
          INSPECT_TIMEOUT_MS,
          "The first playlist item could not be inspected within one minute.",
        );
        setInfo(media);
        setFormatId(chooseDefaultFormat(media, maxHeight));
        setNotice(
          `This URL is a playlist of ${found.entries.length} items. Pick one, or use the ` +
            "next and previous buttons in the player.",
        );
        setStage("ready");
        return;
      }

      const media = result.media!;
      setInfo(media);
      setFormatId(chooseDefaultFormat(media, maxHeight));
      setStage("ready");
      // The video may be one item of a playlist. The list is fetched in the
      // background, so the player can move on when the video ends.
      void attachPlaylist(cleanTarget, media);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStage("error");
    }
  }, [attachPlaylist, chooseDefaultFormat, loadMedia, maxHeight, stop]);

  /** Inspect the address currently shown in the URL field. */
  const inspect = useCallback(async () => {
    const target = url.trim();
    if (!target) return;
    await inspectTarget(target);
  }, [inspectTarget, url]);

  /**
   * Inspect a search result through the ordinary Stream flow.
   *
   * The URL field is filled first, and the exact result address is then
   * inspected. Playback is not started: the existing Play and Play music
   * controls remain in charge of opening the stream.
   */
  const chooseSearchResult = useCallback(
    async (result: SourceSearchResult) => {
      setUrl(result.url);
      await inspectTarget(result.url);
    },
    [inspectTarget],
  );

  /**
   * Bring the inspected player into view on a phone.
   *
   * The integrated search is deliberately collapsed when a result is chosen.
   * The player is then the next meaningful part of the screen, so scrolling
   * to it makes the transition explicit instead of leaving the user at the
   * top of a page that appears to be loading.
   */
  useEffect(() => {
    if (!active || stage !== "ready" || !info) return;
    if (
      typeof window.matchMedia !== "function" ||
      !window.matchMedia("(max-width: 767px)").matches
    ) {
      return;
    }
    const frame = window.requestAnimationFrame(() => {
      playerCardRef.current?.scrollIntoView(true);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [active, info, stage]);

  // -- playback -----------------------------------------------------------
  /**
   * Open a playback session.
   *
   * `startSeconds` is where the media should begin. The screen uses it in
   * two places: when the user changes the quality half-way through a
   * video, and when the user seeks inside a stream that is still being
   * written. In both cases the new stream picks up at the position the old
   * one was at, so nothing is downloaded twice and nothing is lost.
   *
   * `formatId` may be given explicitly, because the state that holds the
   * chosen quality is only updated on the next render — a quality change
   * has to open the *new* stream, not the one that was selected before.
   *
   * `media` and `target` let a caller open a stream for an item that is
   * not the one on screen: that is how the player moves on to the next
   * video by itself, without waiting for the Play button to be pressed
   * again.
   */
  const open = useCallback(
    async (
      options: {
        startSeconds?: number;
        keepPrevious?: boolean;
        formatId?: string;
        media?: MediaInfo;
        target?: string;
        audioOnly?: boolean;
        /** Overrides for the audio settings, which live in state that is
         * one render behind the change that asks for the reopening. */
        audioEnhance?: boolean;
        audioBitrate?: string;
      } = {},
    ) => {
      const media = options.media ?? info;
      const target = options.target ?? media?.url ?? targetUrl;
      if (!media || !target) return;
      const previous = sessionRef.current;
      const wantedAudioOnly = options.audioOnly ?? musicOnly;
      // Music-only playback chooses the source's audio track itself. A
      // video format that happened to be selected before the mode was
      // enabled must not be sent with the request.
      const wantedFormatId = wantedAudioOnly
        ? undefined
        : options.formatId ?? formatId;
      const requestId = ++openRequestRef.current;
      setOpening(true);
      setError(null);
      setPlaybackError(null);
      let requestExpired = false;

      try {
        const openRequest = api.openStream(target, {
          formatId: wantedFormatId || undefined,
          maxHeight: maxHeight || undefined,
          startSeconds: options.startSeconds,
          audioEnhance: (options.audioEnhance ?? enhanceAudio) ? "normalise" : null,
          audioBitrate: options.audioBitrate ?? (audioBitrate || null),
          audioOnly: wantedAudioOnly,
          legacyPlayback: requiresLegacyPlayback(),
        });
        // The frontend timeout cannot cancel the bridge request.  If the
        // backend creates the session after the deadline, close it as soon as
        // it arrives instead of leaving an unowned stream in the cache.
        void openRequest.then(
          (lateResult) => {
            if (requestExpired) {
              void api.closeStream(lateResult.session.session_id).catch(() => undefined);
            }
          },
          () => undefined,
        );
        const result = await withTimeout(
          openRequest,
          OPEN_TIMEOUT_MS,
          "The playback session could not be opened within ninety seconds. Try again.",
        );
        const opened = result.session;
        if (requestId !== openRequestRef.current) {
          // Stop, a newer request, or unmount happened while the backend was
          // opening this session. It must not leak behind the screen.
          await api.closeStream(opened.session_id).catch(() => undefined);
          return;
        }
        sessionRef.current = opened;
        setSession(opened);

        if (opened.status === "error") {
          setError(opened.error ?? "The stream could not be opened.");
          setStage("error");
          await stop();
          return;
        }

        // The session that is being replaced stays open until the new one
        // is ready to play, so the picture does not blink and the player
        // keeps its controls while the quality changes.
        if (previous && previous.session_id !== opened.session_id && !options.keepPrevious) {
          if (opened.status === "ready") {
            setPlaybackError(null);
            setPlayingSession(opened);
            try {
              await api.closeStream(previous.session_id);
            } catch {
              // The old session is gone either way.
            }
          } else {
            replacedRef.current = previous;
          }
        } else if (opened.status === "ready") {
          setPlaybackError(null);
          setPlayingSession(opened);
        }

        if (opened.status === "preparing") {
          const resumes = options.startSeconds !== undefined;
          setNotice(
            opened.audio_only
              ? "Only the audio track is being carried, so no video data is downloaded. " +
                "Playback starts as soon as the music is ready." +
                (resumes ? " The new stream picks up where the old one was." : "")
              : opened.mode === "live"
                ? "The video and the audio track are being joined as they arrive, " +
                  "so playback starts in a moment instead of after the whole download." +
                  (resumes ? " The new stream picks up where the old one was." : "")
                : requiresLegacyPlayback()
                  ? "This WebView needs a compatibility copy of the video, so playback " +
                    "starts once the progressive H.264/AAC file is ready." +
                    (wantedFormatId && opened.format_id !== wantedFormatId
                      ? ` The ${opened.quality_label ?? "compatible"} stream is used.`
                      : "")
                  : "This source offers the video and the audio separately, so they are being " +
                    "merged once. Playback starts as soon as that is done.",
          );
        }
      } catch (err) {
        requestExpired = true;
        if (requestId === openRequestRef.current) {
          const message = err instanceof Error ? err.message : String(err);
          setError(message);
          setPlaybackError(message);
        }
      } finally {
        if (requestId === openRequestRef.current) {
          setOpening(false);
          setSwitching(false);
        }
      }
    },
    [audioBitrate, enhanceAudio, formatId, info, maxHeight, musicOnly, stop, targetUrl],
  );

  /**
   * Apply an audio setting to the media that is already playing.
   *
   * A new audio rate or the loudness levelling take effect on the stream
   * the moment they are chosen: the session is reopened at the position
   * the user was at, so the change is heard straight away instead of only
   * appearing from the next video onwards. With nothing playing, the
   * choice is remembered and the next playback uses it.
   */
  const reopenForAudioSettings = useCallback(
    async (settings: { audioEnhance?: boolean; audioBitrate?: string }) => {
      if (!sessionRef.current) return;
      const at = positionRef.current;
      const wasReady = sessionRef.current.status === "ready";
      setSwitching(true);
      setNotice("Applying the audio setting — the stream picks up where it was.");
      if (wasReady) {
        setRestoreAt(at > 1 ? at : null);
      }
      await open({
        startSeconds: at > 1 ? at : undefined,
        ...settings,
      });
    },
    [open],
  );

  const handleAudioBitrateChange = useCallback(
    (next: string) => {
      setAudioBitrate(next);
      void reopenForAudioSettings({ audioBitrate: next });
    },
    [reopenForAudioSettings],
  );

  const handleEnhanceAudioChange = useCallback(
    (next: boolean) => {
      setEnhanceAudio(next);
      void reopenForAudioSettings({ audioEnhance: next });
    },
    [reopenForAudioSettings],
  );

  /**
   * Turn music-only playback on or off.
   *
   * When a stream is already playing it is reopened at the current
   * position, so the change does not send the user back to the beginning.
   */
  const changeMusicOnly = useCallback(
    async (enabled: boolean) => {
      setMusicOnly(enabled);
      setError(null);
      setPlaybackError(null);

      if (!sessionRef.current) {
        setNotice(
          enabled
            ? "Music only is on. The next stream will carry the audio track without downloading the video."
            : "Music only is off. The next stream will carry the video again.",
        );
        return;
      }

      const at = positionRef.current;
      setSwitching(true);
      setNotice(
        enabled
          ? "Switching to music only — no video data will be downloaded."
          : "Switching back to video — the picture is coming back.",
      );
      setRestoreAt(at > 1 ? at : null);
      await open({
        startSeconds: at > 1 ? at : undefined,
        audioOnly: enabled,
        formatId: enabled ? undefined : formatId,
      });
    },
    [formatId, open],
  );

  /**
   * Play one item of the playlist.
   *
   * The item is **played**, not merely shown: the player moves on by
   * itself, so the next video starts without the Play button being pressed
   * again. The user can still pick an item by hand, which plays it too.
   *
   * The session that is playing is **not** released first. The player has
   * to stay where it is: a media element that the user has started once
   * may carry on by itself, while a new one has to be started by the user
   * again. The session is therefore replaced by the one that is opened
   * here, which releases the old one as soon as the new one is ready.
   *
   * For the same reason the screen does **not** go back to "inspecting"
   * while the item is being looked at. The player is part of the screen
   * that is ready, so a change of stage would take it off the screen and
   * put it back — and a media element that is taken off the screen loses
   * the permission to carry on by itself. The item that is being prepared
   * is shown by the player itself, which says that it is joining the
   * streams.
   */
  const playEntry = useCallback(
    async (index: number, list?: PlaylistInfo) => {
      const entries = list ?? playlist;
      if (!entries) return;
      const entry = entries.entries[index];
      if (!entry) return;

      setEntryIndex(index);
      setError(null);
      setPlaybackError(null);
      setNotice(null);
      try {
        const media = await loadMedia(entry.url);
        setInfo(media);
        const chosen = chooseDefaultFormat(media, maxHeight);
        setFormatId(chosen);
        setStage("ready");
        // The stream is opened for the item that has just been loaded, so
        // the next video starts on its own.
        await open({ media, target: entry.url, formatId: chosen });
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        setStage("error");
      }
    },
    [chooseDefaultFormat, loadMedia, maxHeight, open, playlist],
  );

  /** Change the quality without losing the place in the video. */
  const changeQuality = useCallback(
    async (nextFormatId: string) => {
      if (musicOnly) {
        setNotice("Music only does not use a video quality. Clear Music only to choose one.");
        return;
      }
      const at = positionRef.current;
      const wasPlaying = sessionRef.current?.status === "ready";
      setFormatId(nextFormatId);
      if (!sessionRef.current) return;

      setSwitching(true);
      setNotice("Switching quality — the video picks up where it was.");
      if (wasPlaying) {
        // The position is set before the new session is opened, so the
        // player can put the media back where the old one was. A stream
        // that begins at the position needs no seek at all; a complete
        // file is seeked to it.
        setRestoreAt(at > 1 ? at : null);
      }
      // The new format is handed over directly: the state that holds the
      // choice is only updated on the next render.
      await open({ startSeconds: at > 1 ? at : undefined, formatId: nextFormatId });
    },
    [musicOnly, open],
  );

  /**
   * Change the upper bound of the quality.
   *
   * The bound decides which stream is picked by default. A video that is
   * already playing is switched to the stream within the new bound, and
   * keeps its place while it does so.
   */
  const handleMaxHeightChange = useCallback(
    (next: number) => {
      setMaxHeight(next);
      if (musicOnly || !info) return;
      const chosen = chooseDefaultFormat(info, next);
      if (!chosen) return;
      if (sessionRef.current) {
        void changeQuality(chosen);
        return;
      }
      setFormatId(chosen);
    },
    [changeQuality, chooseDefaultFormat, info, musicOnly],
  );

  /**
   * Seek to a position in the source timeline.
   *
   * A stream that is still being written cannot be seeked inside: the bytes
   * for that position may not exist yet. Such a stream is therefore opened
   * again at the new position, which is both exact and immediate. A stream
   * that is already complete is seeked inside the player instead.
   */
  const seek = useCallback(
    async (sourceTime: number) => {
      const current = sessionRef.current;
      if (!current) return;
      if (current.mode === "live") {
        setSwitching(true);
        setNotice("Seeking — the stream is opened at the new position.");
        setRestoreAt(sourceTime);
        await open({ startSeconds: sourceTime });
        return;
      }
      setRestoreAt(sourceTime);
    },
    [open],
  );

  // Poll a prepared session until it is ready.
  //
  // The dependency is the session's identity, not the whole session object.
  // A status response creates a new object, and using that object as the
  // dependency restarted this effect (and its three-minute deadline) after
  // every poll.  The timeout could therefore never fire.
  const preparingSessionId =
    session?.status === "preparing" ? session.session_id : null;
  useEffect(() => {
    if (!preparingSessionId) return;

    let cancelled = false;
    let timer: number | null = null;
    let activeController: AbortController | null = null;
    let consecutiveFailures = 0;
    const startedAt = Date.now();

    const failPreparation = async (message: string) => {
      if (cancelled) return;
      const replaced = replacedRef.current;
      replacedRef.current = null;
      setError(message);
      setSession((current) =>
        current?.session_id === preparingSessionId
          ? { ...current, status: "error", error: message }
          : current,
      );
      if (replaced) {
        // The replacement failed, but the media that was already playing is
        // still healthy.  Keep it on screen and make it the current session.
        sessionRef.current = replaced;
      } else if (sessionRef.current?.session_id === preparingSessionId) {
        sessionRef.current = null;
      }
      await api.closeStream(preparingSessionId).catch(() => undefined);
    };

    const schedule = () => {
      if (cancelled) return;
      timer = window.setTimeout(() => {
        timer = null;
        void poll();
      }, PREPARE_POLL_INTERVAL_MS);
    };

    const poll = async () => {
      if (cancelled) return;
      if (Date.now() - startedAt > PREPARE_TIMEOUT_MS) {
        await failPreparation(
          "The stream was still preparing after three minutes. Stop it and try again.",
        );
        return;
      }

      const controller = new AbortController();
      activeController = controller;
      try {
        const result = await withTimeout(
          api.streamStatus(preparingSessionId, controller.signal),
          PREPARE_STATUS_TIMEOUT_MS,
          "The playback status request did not answer in time.",
          () => controller.abort(),
        );
        if (cancelled) return;
        consecutiveFailures = 0;

        if (result.session.status === "error") {
          await failPreparation(
            result.session.error ?? "The stream could not be prepared.",
          );
          return;
        }

        sessionRef.current = result.session;
        setSession(result.session);
        if (result.session.status === "ready") {
          // The new media is ready: the player takes it over, and the
          // session it replaces is released.
          setPlaybackError(null);
          setPlayingSession(result.session);
          const replaced = replacedRef.current;
          replacedRef.current = null;
          if (replaced) {
            void api.closeStream(replaced.session_id).catch(() => undefined);
          }
          return;
        }
      } catch {
        if (cancelled) return;
        consecutiveFailures += 1;
        if (consecutiveFailures >= PREPARE_MAX_STATUS_FAILURES) {
          await failPreparation(
            "VyDrill could not check whether the stream was ready after three attempts. " +
              "Stop it and try again.",
          );
          return;
        }
      } finally {
        if (activeController === controller) activeController = null;
      }

      schedule();
    };

    void poll();

    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      activeController?.abort();
      activeController = null;
    };
  }, [preparingSessionId]);

  // Release the sessions when the screen goes away.
  useEffect(() => {
    return () => {
      // A request that is still opening must not attach itself to an
      // unmounted screen. Its result is closed when it arrives.
      openRequestRef.current += 1;
      const current = sessionRef.current;
      const replaced = replacedRef.current;
      sessionRef.current = null;
      replacedRef.current = null;
      for (const target of [current, replaced]) {
        if (target) void api.closeStream(target.session_id).catch(() => undefined);
      }
    };
  }, []);

  // -- quality list -------------------------------------------------------

  const qualities = useMemo(() => {
    const list = (info?.formats ?? [])
      .filter((f) => f.kind === "VIDEO" || f.kind === "VIDEO_ONLY")
      .filter((f) => !f.has_drm)
      .sort((a, b) => (b.height ?? 0) - (a.height ?? 0));
    return list;
  }, [info]);

  /** The best audio track the source offers, paired with the video. */
  const bestAudio = useMemo(() => {
    return (info?.formats ?? [])
      .filter((f) => f.kind === "AUDIO_ONLY")
      .filter((f) => !f.has_drm)
      .sort((a, b) => (b.abr ?? 0) - (a.abr ?? 0))[0];
  }, [info]);

  /**
   * Whether a quality can be played while it is being fetched.
   *
   * A combined stream can always be played straight away. A separate video
   * and audio track can be too, as long as the codecs are ones a browser
   * plays back inside an MP4 — which is the usual case above 360p.
   */
  const startsImmediately = useCallback(
    (format: MediaFormat): boolean => {
      if (format.kind === "VIDEO") return true;
      return (
        codecMatches(format.vcodec, MP4_VIDEO_CODECS) &&
        codecMatches(bestAudio?.acodec, MP4_AUDIO_CODECS)
      );
    },
    [bestAudio],
  );

  const selectedFormat = qualities.find((f) => f.format_id === formatId) ?? null;

  const saveToDisk = useCallback(async () => {
    if (!info) return;
    const audio = bestAudio;
    const video = musicOnly ? null : selectedFormat;
    const audioOnlySave = musicOnly && audio !== null;
    if (musicOnly && !audio) return;
    const config: JobConfig = {
      url: targetUrl,
      output_dir: "",
      filename_template: "{title}.{ext}",
      container: audioOnlySave ? null : "mp4",
      video_format_id: video?.format_id ?? null,
      audio_format_id: audio?.format_id ?? null,
      processing_mode: audioOnlySave
        ? "AUDIO_EXTRACT"
        : video?.kind === "VIDEO_ONLY"
          ? "MERGE"
          : "DIRECT",
      audio_format: audioOnlySave ? "m4a" : null,
      audio_bitrate: null,
      audio_codec: null,
      audio_enhance: null,
      audio_stream_index: 0,
      video_codec: null,
      video_height: null,
      fps: null,
      video_bitrate: null,
      crf: null,
      preset: null,
      // The exact source audio id is used in music-only mode, so the job can
      // never fall back to a combined audio/video stream.
      custom_format: audioOnlySave ? audio.format_id : null,
      embed_thumbnail: false,
      embed_metadata: true,
      embed_subtitles: false,
      subtitle_langs: [],
      write_subs: false,
      playlist: false,
      playlist_items: [],
      overwrite: "ask",
      limit_rate: null,
      proxy: null,
      cookies_from_browser: null,
      extra: {},
    };
    try {
      await api.createJob(config, { title: info.title });
      setNotice("Added to the queue. Watch its progress on the Queue screen.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [bestAudio, info, musicOnly, selectedFormat, targetUrl]);

  const playable = playingSession !== null;
  const hasPrevious = playlist !== null && entryIndex > 0;
  const hasNext = playlist !== null && entryIndex + 1 < (playlist?.entries.length ?? 0);

  /**
   * Move to the next video of the list.
   *
   * The video is **played**, not merely shown: moving on by hand plays the
   * item straight away, exactly as the move that happens on its own does.
   */
  const goNext = useCallback(() => {
    if (!playlist) return;
    const next = entryIndex + 1;
    if (next < playlist.entries.length) void playEntry(next);
  }, [entryIndex, playEntry, playlist]);

  /**
   * Move back to the previous video of the list.
   *
   * It is played as well, so the user can step back and forth through the
   * list without reaching for the Play button every time.
   */
  const goPrevious = useCallback(() => {
    if (!playlist) return;
    const previous = entryIndex - 1;
    if (previous >= 0) void playEntry(previous);
  }, [entryIndex, playEntry, playlist]);

  /**
   * Move on to the video that follows the one that has just ended.
   *
   * A video that is not part of a playlist is given the list the source
   * itself offers — the videos it puts next to this one. That list is
   * fetched while the video plays, but it may not have arrived by the time
   * the video ends; it is then asked for now, so that the player still
   * moves on by itself.
   */
  const advance = useCallback(async () => {
    if (hasNext) {
      goNext();
      return;
    }
    const target = info?.url || url.trim();
    if (!target) return;
    try {
      const { playlist: found } = await api.discoverRelated(target);
      if (!found || found.entries.length < 1) return;
      setPlaylist(found);
      setEntryIndex(-1);
      await playEntry(0, found);
    } catch {
      // The source offers no follow-up video — the player stops at the end.
    }
  }, [goNext, hasNext, info, playEntry, url]);

  return (
    <div className="mx-auto max-w-5xl space-y-3 p-3 sm:space-y-4 sm:p-6">
      {/*
        The YouTube player has no address to paste: it plays YouTube and
        nothing else, so the search above is the only way in.  The full
        application keeps the address field, because it opens any source it
        supports.
      */}
      {IS_YOUTUBE_APP ? null : (
        <Card>
          <CardBody>
            <UrlInput
              value={url}
              onChange={setUrl}
              onSubmit={inspect}
              disabled={stage === "inspecting"}
              error={stage === "error" ? error : null}
              hint="VyDrill plays the video directly from the source, without adverts or tracking."
            />
          </CardBody>
        </Card>
      )}

      <SourceSearch onSelect={chooseSearchResult} showThumbnails={!musicOnly} />

      {stage === "error" && error ? (
        <Alert tone="error" title="That video could not be opened" icon={<AlertTriangle className="size-4" />}>
          {error}
        </Alert>
      ) : null}

      {stage === "inspecting" ? (
        <Card>
          <CardBody className="space-y-3">
            <div className="flex items-center gap-2 text-sm font-medium text-text">
              <Loader2 className="size-5 animate-spin text-muted" aria-label="Inspecting" />
              Inspecting the selected video…
            </div>
            <p className="text-xs text-muted">
              VyDrill is reading the available streams and qualities. This can take a
              moment on a slow connection; the player appears here as soon as it is ready.
            </p>
            <SkeletonLine />
            <SkeletonLine />
          </CardBody>
        </Card>
      ) : null}

      {stage === "ready" && info ? (
        <>
          {/* -- Metadata -- */}
          <Card>
            <div className="flex gap-4 p-4 sm:p-5">
              {info.thumbnail && !musicOnly ? (
                <img
                  src={info.thumbnail}
                  alt=""
                  className="h-20 w-28 shrink-0 rounded-lg object-cover @3xl:h-24 @3xl:w-40"
                  onError={(event) => {
                    event.currentTarget.style.display = "none";
                  }}
                />
              ) : null}
              <div className="min-w-0 flex-1">
                <h2 className="truncate text-base font-semibold">{info.title}</h2>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                  {info.creator ? <span>{info.creator}</span> : null}
                  <DurationChip seconds={info.duration} />
                  {info.extractor ? <span>via {info.extractor}</span> : null}
                </div>
                {info.description ? (
                  <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-muted">
                    {truncate(info.description, 240)}
                  </p>
                ) : null}
              </div>
            </div>
          </Card>

          {/* -- Player -- */}
          <div ref={playerCardRef}>
          <Card>
            <CardHeader
              title="Player"
              description={
                IS_YOUTUBE_APP
                  ? undefined
                  : "The video is served by VyDrill itself; only the media travels over the network."
              }
              actions={
                <div className="w-full min-w-0 lg:w-auto">
                  <div className="flex flex-col items-start gap-2 lg:items-end">
                  {/*
                    Four real playback options in one compact 2 × 2 grid.
                    Every box changes the actual playback session; none of
                    them is presentation-only. A phone uses one column so
                    none of the labels is clipped.
                  */}
                  <div
                    role="group"
                    aria-label="Playback options"
                    className="grid w-full grid-cols-1 gap-2 sm:grid-cols-2 lg:w-auto"
                  >
                    <label
                      className="flex cursor-pointer items-center gap-1.5 whitespace-normal text-[11px] sm:whitespace-nowrap font-medium text-muted"
                      title="Keep this video playing while you use another screen"
                    >
                      <input
                        id="stream-background-playback"
                        type="checkbox"
                        checked={backgroundEnabled}
                        onChange={(event) =>
                          changeBackgroundPlayback(event.currentTarget.checked)
                        }
                        className="size-4 cursor-pointer rounded border-border-strong accent-[var(--primary)]"
                      />
                      <PanelTopOpen className="size-3.5" aria-hidden />
                      Background playback
                    </label>

                    <label
                      className={cn(
                        "flex items-center gap-1.5 whitespace-normal text-[11px] sm:whitespace-nowrap font-medium text-muted",
                        playable &&
                          pictureInPictureSupported !== false &&
                          !playingSession?.audio_only
                          ? "cursor-pointer"
                          : "cursor-not-allowed opacity-60",
                      )}
                      title={
                        playingSession?.audio_only
                          ? "Music-only playback has no picture for Picture-in-Picture"
                          : pictureInPictureSupported === false
                            ? "Picture-in-Picture is not available in this web view"
                            : playable
                              ? "Show the video in a floating Picture-in-Picture window"
                              : "Start the video before using Picture-in-Picture"
                      }
                    >
                      <input
                        id="stream-picture-in-picture"
                        type="checkbox"
                        checked={pictureInPictureEnabled}
                        disabled={
                          !playable ||
                          pictureInPictureSupported === false ||
                          Boolean(playingSession?.audio_only)
                        }
                        onChange={() => void playerRef.current?.togglePictureInPicture()}
                        className="size-4 cursor-pointer rounded border-border-strong accent-[var(--primary)] disabled:cursor-not-allowed"
                      />
                      <PictureInPicture2 className="size-3.5" aria-hidden />
                      Picture-in-Picture
                    </label>

                    <label
                      className={cn(
                        "flex items-center gap-1.5 whitespace-normal text-[11px] sm:whitespace-nowrap font-medium text-muted",
                        switching
                          ? "cursor-wait opacity-60"
                          : bestAudio
                            ? "cursor-pointer"
                            : "cursor-not-allowed opacity-60",
                      )}
                      title={
                        bestAudio
                          ? "Play only the audio track and avoid downloading the video"
                          : "This source has no audio-only track"
                      }
                    >
                      <input
                        id="stream-music-only"
                        type="checkbox"
                        checked={musicOnly}
                        disabled={switching || !bestAudio}
                        onChange={(event) =>
                          void changeMusicOnly(event.currentTarget.checked)
                        }
                        className="size-4 cursor-pointer rounded border-border-strong accent-[var(--primary)] disabled:cursor-wait"
                      />
                      <Music2 className="size-3.5" aria-hidden />
                      Music only
                    </label>

                    <label
                      className={cn(
                        "flex items-center gap-1.5 whitespace-normal text-[11px] sm:whitespace-nowrap font-medium text-muted",
                        playlist ? "cursor-pointer" : "cursor-not-allowed opacity-60",
                      )}
                      title={
                        playlist
                          ? "Play the next item automatically when this one ends"
                          : "This item is not part of a playlist"
                      }
                    >
                      <input
                        id="stream-auto-next"
                        type="checkbox"
                        checked={autoNext}
                        disabled={!playlist}
                        onChange={(event) => setAutoNext(event.currentTarget.checked)}
                        className="size-4 cursor-pointer rounded border-border-strong accent-[var(--primary)] disabled:cursor-not-allowed"
                      />
                      <ListVideo className="size-3.5" aria-hidden />
                      Auto play next
                    </label>
                  </div>

                  {playable || session?.status === "preparing" ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => void stop()}
                      icon={<Square className="size-3.5" aria-hidden />}
                    >
                      Stop
                    </Button>
                  ) : null}
                  </div>
                </div>
              }
            />
            <CardBody className="space-y-3">
              {playbackError ? (
                <Alert tone="error" title="Playback failed" icon={<AlertTriangle className="size-4" />}>
                  {playbackError}
                </Alert>
              ) : null}

              {session?.status === "preparing" ? (
                <div className="space-y-2">
                  <div className="flex items-center gap-2 text-xs text-muted">
                    <Loader2 className="size-4 animate-spin" aria-hidden />
                    <span>
                      {session.audio_only
                        ? "Preparing the audio track…"
                        : session.mode === "live"
                          ? "Joining the streams…"
                          : "Preparing the stream…"}
                    </span>
                    <span className="ml-auto font-medium tabular-nums">
                      {Math.round(session.percent ?? 0)}%
                    </span>
                  </div>
                  <Progress value={session.percent} tone="secondary" />
                  <p className="text-[11px] text-muted">
                    {session.audio_only
                      ? "Only the audio track is being carried into a fragmented MP4. " +
                        "No video stream is opened, and playback begins as soon as the " +
                        "first seconds of music are there."
                      : session.mode === "live"
                        ? "The video and the audio track are being joined into a " +
                          "fragmented MP4 as they arrive. Playback begins as soon as " +
                          "the first seconds are there."
                        : "The video and the audio track are fetched separately by this source and " +
                          "merged once. Playback begins as soon as the merge is done."}
                  </p>
                </div>
              ) : null}

              {session?.status === "error" ? (
                <Alert tone="error" icon={<AlertTriangle className="size-4" />}>
                  {session.error ?? "The stream could not be prepared."}
                </Alert>
              ) : null}

              {playable ? (
                <div className="space-y-2">
                  <Player
                    ref={playerRef}
                    src={streamUrl(playingSession.stream_path)}
                    duration={info.duration ?? playingSession.duration}
                    startOffset={playingSession.start_seconds}
                    rate={rate}
                    onRateChange={setRate}
                    seekMode={playingSession.mode === "live" ? "session" : "native"}
                    live={playingSession.mode === "live"}
                    audioOnly={playingSession.audio_only}
                    onSeek={(position) => void seek(position)}
                    onPosition={(position) => {
                      positionRef.current = position;
                      setPlayerPosition(position);
                    }}
                    onEnded={() => {
                      if (autoNext) void advance();
                    }}
                    onError={(message) => {
                      setError(message);
                      setPlaybackError(message);
                    }}
                    onPictureInPictureChange={changePictureInPicture}
                    onPictureInPictureSupportChange={changePictureInPictureSupport}
                    active={active}
                    backgroundPlayback={backgroundEnabled}
                    onPrevious={playlist ? goPrevious : undefined}
                    onNext={playlist ? goNext : undefined}
                    hasPrevious={hasPrevious}
                    hasNext={hasNext}
                    busy={switching}
                    restoreAt={restoreAt}
                    onRestoreDone={() => setRestoreAt(null)}
                    delivery={deliveryLabel(playingSession.mode, playingSession.audio_only)}
                    sessionId={playingSession.session_id}
                    title={info.title}
                    subtitle={info.creator}
                  />
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
                    <Badge tone="success">
                      <Radio className="size-3" aria-hidden /> Playing
                    </Badge>
                    {playingSession.audio_only ? (
                      <Badge tone="info">
                        <Music2 className="size-3" aria-hidden /> Music only
                      </Badge>
                    ) : null}
                    {playingSession.quality_label ? (
                      <span>{playingSession.quality_label}</span>
                    ) : null}
                    {playingSession.audio_enhance ? (
                      <span title="The sound is levelled to the streaming loudness target">
                        sound enhanced
                      </span>
                    ) : null}
                    {playingSession.audio_bitrate ? (
                      <span>{playingSession.audio_bitrate} kbps audio</span>
                    ) : null}
                    {switching ? <span>switching quality…</span> : null}
                    {playingSession.size_bytes ? (
                      <span>{formatBytes(playingSession.size_bytes)}</span>
                    ) : null}
                    <span className="uppercase">{playingSession.ext}</span>
                  </div>
                </div>
              ) : session?.status !== "preparing" ? (
                <div className="flex aspect-video w-full items-center justify-center rounded-xl border border-dashed border-border bg-surface-sunken">
                  <p className="text-xs text-muted">
                    Choose a quality and press Play to start the stream.
                  </p>
                </div>
              ) : null}
            </CardBody>
          </Card>
          </div>

          {notice ? (
            <Alert tone="info" icon={<Info className="size-4" />}>
              {notice}
            </Alert>
          ) : null}

          {/*
            The music studio belongs to the YouTube player, which is the
            application the planning document was written for.  It is shown
            while a track is playing, because every control in it acts on
            the music that is playing.
          */}
          {IS_YOUTUBE_APP && playable ? (
            <MusicStudio
              position={playerPosition}
              onSeek={(at) => void seek(at)}
              getMediaElement={() => playerRef.current?.mediaElement() ?? null}
              rate={rate}
              onRateChange={setRate}
              playing={Boolean(playingSession)}
              studioUrl={
                playingSession?.audio_only
                  ? streamUrl(playingSession.stream_path)
                  : null
              }
            />
          ) : null}

          {/* -- Actions -- */}
          <div className="flex flex-wrap items-center justify-between gap-3 pb-4">
            <p className="text-[11px] text-muted">
              {musicOnly
                ? bestAudio
                  ? `${bestAudio.quality_label} · audio only · no video data`
                  : "No audio track available"
                : selectedFormat
                  ? `${selectedFormat.quality_label} · ${
                      selectedFormat.kind === "VIDEO"
                        ? "plays at once"
                        : startsImmediately(selectedFormat)
                          ? "starts at once"
                          : "merged once"
                    }`
                  : "No stream selected"}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {/*
                The YouTube player plays and shapes the sound; it does not
                write anything to the disk, so the save action is not shown
                there.
              */}
              {IS_YOUTUBE_APP ? null : (
                <Button
                  variant="outline"
                  onClick={() => void saveToDisk()}
                  disabled={musicOnly ? !bestAudio : !selectedFormat}
                  icon={<Download className="size-4" aria-hidden />}
                >
                  {musicOnly ? "Save music" : "Save to disk"}
                </Button>
              )}
              <Button
                onClick={() => void open()}
                loading={opening}
                disabled={musicOnly ? !bestAudio : !selectedFormat}
                icon={<PlayCircle className="size-4" aria-hidden />}
              >
                {musicOnly ? "Play music" : "Play"}
              </Button>
            </div>
          </div>
          {/* -- The playlist -- */}
          {playlist ? (
            <Card>
              <CardHeader
                title={playlist.title}
                description={`${playlist.entries.length} items · the player can move between them`}
              />
              <CardBody className="max-h-[min(16rem,35dvh)] overflow-y-auto overscroll-contain p-0">
                <ul className="divide-y divide-border">
                  {playlist.entries.map((entry, index) => (
                    <li key={`${entry.source_key}-${index}`}>
                      <button
                        type="button"
                        onClick={() => void playEntry(index)}
                        aria-current={index === entryIndex ? "true" : undefined}
                        className={cn(
                          "flex w-full items-center gap-3 px-4 py-2 text-left transition-colors",
                          index === entryIndex
                            ? "bg-primary-soft"
                            : "hover:bg-surface-sunken/60",
                        )}
                      >
                        <span className="w-6 shrink-0 text-right font-mono text-[11px] tabular-nums text-muted">
                          {entry.ordinal + 1}
                        </span>
                        {entry.thumbnail && !musicOnly ? (
                          <img
                            src={entry.thumbnail}
                            alt=""
                            className="h-9 w-16 shrink-0 rounded object-cover"
                            onError={(event) => {
                              event.currentTarget.style.display = "none";
                            }}
                          />
                        ) : null}
                        <span className="min-w-0 flex-1 truncate text-xs font-medium">
                          {entry.title}
                        </span>
                        {index === entryIndex ? (
                          <Badge tone="primary">playing</Badge>
                        ) : null}
                        <DurationChip seconds={entry.duration} />
                      </button>
                    </li>
                  ))}
                </ul>
              </CardBody>
            </Card>
          ) : null}

          {/* -- Quality -- */}
          <Card>
            <CardHeader
              title={musicOnly ? "Music only" : "Quality"}
              description={
                IS_YOUTUBE_APP
                  ? undefined
                  : musicOnly
                    ? "The source's audio track is carried without the video, which uses much less data."
                    : androidPlayback
                      ? "Phone playback starts at up to 720p and 30 frames per second. " +
                        "You can still choose any quality below; changing it keeps your place in the video."
                      : "Streams that already carry an audio track start playing at once; the others are merged once first. Changing the quality keeps your place in the video."
              }
            />
            <CardBody className="space-y-4">
              {musicOnly ? (
                <Alert tone="info" icon={<Music2 className="size-4" />}>
                  {IS_YOUTUBE_APP
                    ? "No picture is played."
                    : "No picture is downloaded or decoded. Clear Music only in the " +
                      "Player card to return to video playback."}
                </Alert>
              ) : (
                <>
              <div>
                <Label hint={`${qualities.length} available`}>Video quality</Label>
                {qualities.length === 0 ? (
                  <Alert tone="warning" icon={<AlertTriangle className="size-4" />}>
                    The source did not report any video streams for this item.
                  </Alert>
                ) : (
                  <div
                    role="group"
                    aria-label="Video quality"
                    className="max-h-[min(14rem,30dvh)] space-y-1 overflow-y-auto overscroll-contain pr-1"
                  >
                    {qualities.map((format) => (
                      <QualityOption
                        key={format.format_id}
                        format={format}
                        instant={startsImmediately(format)}
                        selected={format.format_id === formatId}
                        onSelect={() => void changeQuality(format.format_id)}
                      />
                    ))}
                  </div>
                )}
              </div>

              <div>
                <Label htmlFor="stream-max-height" hint="upper bound">
                  Maximum quality
                </Label>
                <Select
                  id="stream-max-height"
                  value={String(maxHeight)}
                  onChange={(event) => handleMaxHeightChange(Number(event.target.value))}
                >
                  {(IS_YOUTUBE_APP ? YOUTUBE_QUALITY_CHOICES : QUALITY_CHOICES).map((choice) => (
                    <option key={choice.value} value={String(choice.value)}>
                      {choice.label}
                    </option>
                  ))}
                </Select>
              </div>
                </>
              )}
            </CardBody>
          </Card>

          {/* -- Audio -- */}
          <Card>
            <CardHeader
              title="Audio"
              description={
                IS_YOUTUBE_APP
                  ? undefined
                  : "The sound of a stream can be levelled to the same loudness the streaming services use, and carried at a higher rate than the source offers. Both take a re-encode of the sound on the way past."
              }
            />
            <CardBody className="space-y-4">
              <div>
                <Label htmlFor="stream-audio-bitrate" hint="kbps">
                  Audio quality
                </Label>
                <Select
                  id="stream-audio-bitrate"
                  value={audioBitrate}
                  onChange={(event) => handleAudioBitrateChange(event.target.value)}
                >
                  <option value="">Keep the source's own audio (no re-encode)</option>
                  {STREAM_AUDIO_RATES.map((rate) => (
                    <option key={rate} value={rate}>
                      {rate} kbps — AAC, re-encoded
                    </option>
                  ))}
                </Select>
                {IS_YOUTUBE_APP ? null : (
                  <p className="mt-1.5 text-[11px] text-muted">
                    A rate is produced by re-encoding the sound. A lossy re-encode cannot
                    restore detail the source never had, so the file grows rather than the
                    quality improving.
                  </p>
                )}
              </div>

              <div className="flex items-start gap-2.5">
                <input
                  id="stream-enhance-audio"
                  type="checkbox"
                  checked={enhanceAudio}
                  onChange={(event) => handleEnhanceAudioChange(event.target.checked)}
                  className="mt-0.5 size-4 rounded border-border accent-primary"
                />
                <label htmlFor="stream-enhance-audio" className="text-sm">
                  <span className="font-medium">Enhance the audio</span>
                  {IS_YOUTUBE_APP ? null : (
                    <span className="mt-0.5 block text-[11px] text-muted">
                      Levels the loudness to -14 LUFS, the target the streaming services use,
                      so a quiet recording and a loud one end up at the same volume.
                    </span>
                  )}
                </label>
              </div>

              {enhanceAudio || audioBitrate ? (
                IS_YOUTUBE_APP ? null : (
                  <p className="text-[11px] text-muted">
                    The sound is re-encoded as the stream is prepared, so playback starts a
                    moment later than it otherwise would.
                  </p>
                )
              ) : null}
            </CardBody>
          </Card>

        </>
      ) : null}

      {stage === "idle" ? (
        <Card>
          <EmptyState
            icon={<Film className="size-5" aria-hidden />}
            title="Nothing to play yet"
            description={
              IS_YOUTUBE_APP
                ? "Search for a video above and it will play here."
                : "Paste a video URL above. VyDrill streams it through its own local player, with no adverts, no overlays and no tracking."
            }
          />
        </Card>
      ) : null}

      {playlist && stage !== "ready" ? (
        <Card>
          <EmptyState
            icon={<ListVideo className="size-5" aria-hidden />}
            title="Playlist"
            description="Pick an item from the list above to play it."
          />
        </Card>
      ) : null}
    </div>
  );
}

/** One selectable quality. */
function QualityOption({
  format,
  instant,
  selected,
  onSelect,
}: {
  format: MediaFormat;
  instant: boolean;
  selected: boolean;
  onSelect: () => void;
}) {
  const size = format.filesize ?? format.filesize_approx;

  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={cn(
        "flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors",
        selected
          ? "border-primary bg-primary-soft"
          : "border-border bg-surface hover:bg-surface-sunken",
      )}
    >
      <span
        className={cn(
          "flex size-4 shrink-0 items-center justify-center rounded-full border",
          selected ? "border-primary bg-primary text-primary-foreground" : "border-border-strong",
        )}
      >
        {selected ? <Check className="size-2.5" aria-hidden /> : null}
      </span>

      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="text-xs font-medium">{qualityLabel(format)}</span>
          {format.resolution ? (
            <span className="font-mono text-[10px] text-muted">{format.resolution}</span>
          ) : null}
          {format.kind === "VIDEO_ONLY" ? (
            <Badge tone={instant ? "success" : "info"} className="px-1.5 py-0 text-[10px]">
              {instant ? "starts at once" : "merged first"}
            </Badge>
          ) : (
            <Badge tone="success" className="px-1.5 py-0 text-[10px]">
              instant
            </Badge>
          )}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted">
          {format.vcodec ? <span>{format.vcodec}</span> : null}
          {format.acodec ? <span>{format.acodec}</span> : null}
          {format.ext ? <span className="uppercase">{format.ext}</span> : null}
          {size ? <span>{formatBytes(size)}</span> : null}
        </span>
      </span>
    </button>
  );
}

/** A placeholder line shown while the source is being inspected. */
function SkeletonLine() {
  return <div className="h-3 w-2/3 animate-pulse rounded bg-surface-sunken" />;
}
