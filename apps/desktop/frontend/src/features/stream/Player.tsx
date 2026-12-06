/**
 * The VyDrill player.
 *
 * The browser's own controls are not used: they offer no playback speed,
 * no playlist navigation, and their seek bar fights the way VyDrill serves
 * a stream that is still being written to the cache. This player therefore
 * owns the timeline itself.
 *
 * Two timelines meet here:
 *
 * * the **media** timeline — the position inside the bytes the bridge is
 *   serving, which is what the `<video>` element knows about;
 * * the **source** timeline — the position inside the original video, which
 *   is what the user sees.
 *
 * A session that starts at a position (because the quality changed half-way
 * through a video) serves media that begins at that point, so the offset
 * between the two is the session's own start offset.
 *
 * How a seek is carried out depends on how the media is delivered, which is
 * why the screen says which mode is in use:
 *
 * * ``native`` — the media is complete (or is proxied from the source), so
 *   the player moves inside it;
 * * ``session`` — the media is still being written, so the screen opens a
 *   new session at the requested position.
 */

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import {
  Gauge,
  Loader2,
  Maximize,
  Minimize,
  Music2,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from "lucide-react";

import { cn } from "@/components/ui";
import { formatDuration } from "@/lib/format";
import { api } from "@/services/ipc";

import { isAndroidPlayback } from "./compatibility";
import { startLiveFeed } from "./liveFeed";
import { PLAYBACK_RATES, type SeekMode } from "./options";

/** How long the slider has to be still before the seek is carried out. */
const SEEK_DEBOUNCE_MS = 350;

/**
 * How long a seek that the engine is carrying out keeps the position.
 *
 * A stream that is still being written cannot be seeked inside, so the
 * player asks for a new stream at the wanted position and waits for it.
 * The position stays where the user put it while that happens — and it is
 * given back if the new stream never arrives, so a failure cannot freeze
 * the picture.
 */
const PENDING_SEEK_TIMEOUT_MS = 20_000;

/** How long the same target is refused a second time, in milliseconds. */
const REPEAT_COMMIT_MS = 1_500;

/**
 * How long a buffering picture may stall before the player gives up on it.
 *
 * Some failures never reach the media element as an error: a source that
 * stopped serving bytes, or a bridge that lost its upstream, leave the
 * element in the "waiting" state for ever. After this long the player ends
 * the spinner itself and reports the stall, so the interface can offer a
 * Retry instead of an endless loading animation.
 */
const STALL_TIMEOUT_MS = 30_000;

/**
 * How long the controls stay on the screen in fullscreen while playing.
 *
 * In fullscreen the picture owns the screen: the controls show when the user
 * taps, and step aside again after a short moment, the way a phone player
 * behaves. Pausing, buffering and scrubbing keep them up; outside
 * fullscreen they never hide, because there the picture is small and the
 * controls are simply part of the card.
 */
const CONTROLS_TIMEOUT_MS = 3_000;

/**
 * How long the title stays on the screen after the mouse moves away.
 *
 * The title is drawn over the picture, the way YouTube draws it: it is
 * there when the video starts, when the mouse moves, and while the video
 * is paused — and it fades away by itself while the video plays, so that
 * it never stands between the user and the picture.
 */
const TITLE_TIMEOUT_MS = 3_500;

/** The playback states reported to Android's native media controls. */
type NativeMediaState = "playing" | "paused" | "stopped";

/** The initial native Picture-in-Picture state injected by the Android shell. */
type NativePictureInPictureWindow = Window & {
  __vydrillNativePictureInPicture?: boolean;
};

export interface PlayerProps {
  /** The URL the bridge serves the media bytes from. */
  src: string;
  /** The length of the whole source, in seconds. */
  duration: number | null;
  /** Where the media of this session begins in the source timeline. */
  startOffset: number;
  /** The playback speed the user chose. */
  rate: number;
  onRateChange: (rate: number) => void;
  /**
   * Whether the pitch of the music is kept while the speed changes.
   *
   * This is the key lock of the music studio: the tempo follows the other
   * record, and the key stays where it was.
   */
  preservePitch?: boolean;
  /** How a seek is carried out. */
  seekMode: SeekMode;
  /**
   * Whether the media is a stream that is still being written.
   *
   * Such a stream is served without a length, and a player that is given a
   * resource of unknown length treats it as a live broadcast: it plays at
   * one speed and no other, and it will not start without the user
   * pressing play. The player therefore feeds it through a media source,
   * which gives it a length of its own.
   */
  live?: boolean;
  /**
   * Whether the media carries only the source's audio track.
   *
   * The same media element is used so the timeline and controls behave
   * exactly as they do for a video, but the empty picture area is replaced
   * by a compact music indicator.
   */
  audioOnly?: boolean;
  /** The user asked for a position in the source timeline. */
  onSeek: (sourceTime: number) => void;
  /** The player moved to a new position, in the source timeline. */
  onPosition?: (sourceTime: number) => void;
  /** The media reached its end. */
  onEnded?: () => void;
  /** The media could not be played. */
  onError?: (message: string) => void;
  /**
   * Picture-in-Picture was entered or left.
   *
   * The shell uses this to show the native mode's real state and to keep a
   * floating video playing even when background playback is switched off.
   */
  onPictureInPictureChange?: (active: boolean) => void;
  /**
   * Whether the current web view supports Picture-in-Picture.
   *
   * The Player card uses this to explain why its Picture-in-Picture
   * checkbox is unavailable instead of presenting a dead control.
   */
  onPictureInPictureSupportChange?: (supported: boolean) => void;
  /** Whether the Stream screen is the screen currently being shown. */
  active?: boolean;
  /** Whether playback should continue while another screen is open. */
  backgroundPlayback?: boolean;
  /** The playlist navigation, when the source is a playlist. */
  onPrevious?: () => void;
  onNext?: () => void;
  hasPrevious?: boolean;
  hasNext?: boolean;
  /** True while the session is being replaced. */
  busy?: boolean;
  /** A position to restore once the media has loaded. */
  restoreAt?: number | null;
  /** The restore has been carried out. */
  onRestoreDone?: () => void;
  /** A short label describing how the media is delivered. */
  delivery?: string;
  /**
   * The identifier of the native playback session.
   *
   * Android's media controls use it to connect their actions to the media
   * that is currently playing.
   */
  sessionId?: string | null;
  /**
   * The title of the video that is playing.
   *
   * It is drawn over the picture, so that the screen says what is playing
   * without the user having to look away from it — which is what the
   * source's own player does.
   */
  title?: string | null;
  /** The name of the channel or the author, shown under the title. */
  subtitle?: string | null;
}

/**
 * The actions that the Player card's checkboxes need from the media element.
 *
 * Picture-in-Picture can only be requested by code that owns the video
 * element. The checkbox lives beside Stop in the card header, so the Player
 * exposes these actions through a ref rather than duplicating the controls
 * in two places.
 */
export interface PlayerHandle {
  /** Enter Picture-in-Picture, or leave it when it is already active. */
  togglePictureInPicture: () => Promise<void>;
  /** Leave Picture-in-Picture when it is active. */
  leavePictureInPicture: () => Promise<void>;
  /**
   * The media element the player is showing.
   *
   * The music studio needs it: the equaliser and the filters of the mixer
   * are put on the sound of this element.
   */
  mediaElement: () => HTMLMediaElement | null;
}

/** How a speed is written in the menu. */
function speedLabel(rate: number): string {
  return `${rate}×`;
}

/** Whether the standard Picture-in-Picture API can be used. */
function supportsStandardPictureInPicture(video: HTMLVideoElement): boolean {
  return (
    typeof video.requestPictureInPicture === "function" &&
    // Older WebKit builds expose the method but keep the feature switched
    // off. An undefined value means that the property itself is missing,
    // which is common in a test web view rather than a disabled browser.
    document.pictureInPictureEnabled !== false
  );
}

/** Whether WebKit's older presentation-mode API can be used. */
function supportsWebkitPictureInPicture(video: HTMLVideoElement): boolean {
  if (typeof video.webkitSetPresentationMode !== "function") return false;
  if (typeof video.webkitSupportsPresentationMode !== "function") return true;
  try {
    return video.webkitSupportsPresentationMode("picture-in-picture");
  } catch {
    return false;
  }
}

/** Whether the video is floating, under either Picture-in-Picture API. */
function pictureInPictureIsActive(video: HTMLVideoElement): boolean {
  return (
    document.pictureInPictureElement === video ||
    video.webkitPresentationMode === "picture-in-picture"
  );
}

/**
 * The playback-speed menu.
 *
 * The menu is drawn by the application rather than by the operating system,
 * so it is legible in every theme: the player's controls are always dark,
 * and a native menu painted with the desktop's own colours would put light
 * text on a light background.
 */
function SpeedMenu({ rate, onChange }: { rate: number; onChange: (rate: number) => void }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  // A click anywhere else closes the menu.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const root = rootRef.current;
      if (root && event.target instanceof Node && !root.contains(event.target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        aria-label="Playback speed"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
        className="rounded px-1 py-0.5 text-[11px] font-medium tabular-nums text-white/90 transition-colors hover:bg-white/10"
      >
        {speedLabel(rate)}
      </button>

      {open ? (
        <div
          role="listbox"
          aria-label="Playback speed options"
          className="absolute bottom-full right-0 z-30 mb-1 max-h-64 min-w-24 overflow-y-auto overscroll-contain rounded-lg border border-white/15 bg-[#151722] py-1 shadow-xl shadow-black/50"
        >
          {PLAYBACK_RATES.map((option) => (
            <button
              key={option}
              type="button"
              role="option"
              aria-selected={option === rate}
              onClick={() => {
                onChange(option);
                setOpen(false);
              }}
              className={cn(
                "block w-full px-3 py-1 text-left text-[11px] font-medium tabular-nums transition-colors",
                option === rate
                  ? "bg-primary text-primary-foreground"
                  : "text-white/90 hover:bg-white/10",
              )}
            >
              {speedLabel(option)}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export const Player = forwardRef<PlayerHandle, PlayerProps>(function Player(
  {
    src,
    duration,
    startOffset,
    rate,
    onRateChange,
    preservePitch,
    seekMode,
    live = false,
    audioOnly = false,
    onSeek,
    onPosition,
    onEnded,
    onError,
    onPictureInPictureChange,
    onPictureInPictureSupportChange,
    active = true,
    backgroundPlayback = false,
    onPrevious,
    onNext,
    hasPrevious = false,
    hasNext = false,
    busy = false,
    restoreAt = null,
    onRestoreDone,
    delivery,
    sessionId,
    title,
    subtitle,
  }: PlayerProps,
  ref,
) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const seekTimer = useRef<number | null>(null);
  /** The value the slider was last put at, for the moment it is released. */
  const scrubRef = useRef<number | null>(null);
  /** The speed the media is supposed to be playing at. */
  const rateRef = useRef(rate);
  /**
   * Whether the pitch of the music is kept while the speed changes.
   *
   * When this is left out, the player does not touch the setting of the
   * media element at all: the browser's own choice is then left standing,
   * and whoever else has an opinion about it — the music studio's key
   * lock, for instance — keeps it.
   */
  const preservePitchRef = useRef<boolean | undefined>(preservePitch);
  /**
   * The position the user asked for, while the engine opens a new stream.
   *
   * The media that is on screen is still playing at its own position, so
   * this is what the player shows: the place the user chose, not the place
   * the old stream has reached.
   */
  const [pendingSeek, setPendingSeek] = useState<number | null>(null);
  /** The last target that was carried out, and when. */
  const lastCommit = useRef<{ value: number; at: number } | null>(null);
  /**
   * Whether the media is meant to be playing.
   *
   * A new video is played without the user asking for it — that is what
   * moving on to the next video means. The flag is only turned off when
   * the user pauses the video themselves, so that a pause is not undone by
   * the media starting again.
   */
  const wantsPlayRef = useRef(true);
  /**
   * Whether playback was allowed by the current visibility and mode.
   *
   * This remembers the previous decision so that the first render does not
   * start a video before its media has loaded. A later change from paused
   * to allowed is what resumes a video when the user comes back to Stream.
   */
  const previousPlaybackAllowedRef = useRef(active || backgroundPlayback);
  /**
   * How many errors the feed is allowed to cause.
   *
   * A feed that cannot carry the media is given up on, and the plain
   * address is used instead. The player reports the error of the feed
   * itself, but not the one of the address that replaces it: that address
   * reports its own errors, and those are worth showing.
   */
  const feedErrorsRef = useRef(0);
  /**
   * The address of the media source the live stream is fed through.
   *
   * It is empty until the feed has been made, and it stays empty when the
   * media cannot be fed at all — the plain address is used then.
   */
  const [feedUrl, setFeedUrl] = useState<string | null>(null);
  /** True when the media turned out not to fit a media source. */
  const [feedFailed, setFeedFailed] = useState(false);

  const [playing, setPlaying] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [position, setPosition] = useState(startOffset);
  const [buffered, setBuffered] = useState(startOffset);
  const [scrub, setScrub] = useState<number | null>(null);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  /** Whether this WebView is Android's application WebView. */
  const [androidPlayback] = useState(() => isAndroidPlayback());
  /**
   * Whether Android's own fullscreen mode is active.
   *
   * The browser Fullscreen API is unreliable in Android WebViews, so the
   * native shell hides the system bars and reports the real state here.
   */
  const [nativeFullscreen, setNativeFullscreen] = useState(
    () =>
      typeof window !== "undefined" &&
      (window as Window & { __vydrillNativeFullscreen?: boolean })
        .__vydrillNativeFullscreen === true,
  );
  /**
   * Whether Android's Activity Picture-in-Picture window is active.
   *
   * The native shell may set this before React mounts, so the initial value
   * is read from the window as well as from later custom events.
   */
  const nativePictureInPictureActiveRef = useRef(
    typeof window !== "undefined" &&
      (window as NativePictureInPictureWindow).__vydrillNativePictureInPicture === true,
  );
  /** Whether Android's whole-activity Picture-in-Picture window is active. */
  const [nativePictureInPictureActive, setNativePictureInPictureActive] = useState(
    nativePictureInPictureActiveRef.current,
  );
  /**
   * Whether this web view can put the video in Picture-in-Picture.
   *
   * It is null until the media element has been mounted and checked. The
   * standard API is used where it exists, WebKit's older presentation-mode
   * API is the first fallback, and Android's Activity window is the final
   * fallback.
   */
  const [pictureInPictureSupported, setPictureInPictureSupported] = useState<boolean | null>(
    null,
  );
  /** Whether the video is currently floating above the application. */
  const [pictureInPictureActive, setPictureInPictureActive] = useState(
    nativePictureInPictureActiveRef.current,
  );
  /** A short explanation when Picture-in-Picture cannot be used. */
  const [pictureInPictureMessage, setPictureInPictureMessage] = useState<string | null>(null);
  /**
   * Whether the title is drawn over the picture.
   *
   * It is shown when the video starts, when the mouse moves over the
   * player, and while the video is paused. It fades away by itself while
   * the video plays on, so that it never stands in the way of the picture.
   */
  const [titleVisible, setTitleVisible] = useState(true);
  /** The timer that takes the title away again. */
  const titleTimer = useRef<number | null>(null);
  /**
   * Whether the control row is on the screen.
   *
   * Outside fullscreen this is always true. In fullscreen the controls step
   * aside while the video plays and come back on a tap, so the picture is
   * not permanently framed by a bar of buttons.
   */
  const [controlsVisible, setControlsVisible] = useState(true);
  /**
   * Bumped whenever the user touches the controls, so an interaction with
   * the seek bar, the volume slider or the speed menu restarts the timer
   * that would otherwise put them away mid-adjustment.
   */
  const [controlsActivity, setControlsActivity] = useState(0);
  const bumpControlsActivity = useCallback(() => {
    setControlsActivity((current) => current + 1);
  }, []);
  /** The last media state sent to Android's native media controls. */
  const nativeMediaStateRef = useRef<{
    state: NativeMediaState;
    title: string | null;
    sessionId: string | null;
    position: number | null;
  } | null>(null);

  const total = duration && duration > 0 ? duration : 0;
  const shown = scrub ?? pendingSeek ?? position;
  /** Whether the picture should use all of the immersive window. */
  const immersiveLayout = nativeFullscreen || fullscreen;

  // -- the media element ---------------------------------------------------

  /**
   * Show the title over the picture, and take it away again after a while.
   *
   * The title stays while the video is paused — a paused video is one the
   * user is looking at — and it goes away by itself once the video has
   * been playing for a few seconds without the mouse moving.
   */
  const revealTitle = useCallback(() => {
    setTitleVisible(true);
    if (titleTimer.current !== null) window.clearTimeout(titleTimer.current);
    titleTimer.current = window.setTimeout(() => {
      titleTimer.current = null;
      const video = videoRef.current;
      if (!video || video.paused) return;
      setTitleVisible(false);
    }, TITLE_TIMEOUT_MS);
  }, []);

  useEffect(() => {
    return () => {
      if (titleTimer.current !== null) window.clearTimeout(titleTimer.current);
    };
  }, []);

  /**
   * Feed the media to the player when it is still being written.
   *
   * A stream that has no length yet is a live broadcast as far as the
   * player is concerned: it plays at one speed and no other, and it will
   * not start without the user pressing play. Feeding the bytes through a
   * media source gives the player a video of a known length, which it can
   * play at any speed and seek inside.
   *
   * When the media cannot be fed — an older web view, or a stream that
   * does not fit a media source — the plain address is used instead, and
   * the stream plays at its normal speed.
   */
  useEffect(() => {
    setFeedFailed(false);
    if (!live) {
      setFeedUrl(null);
      return;
    }
    const feed = startLiveFeed(
      src,
      () => {
        feedErrorsRef.current = 1;
        setFeedUrl(null);
        setFeedFailed(true);
      },
      { audioOnly },
    );
    if (!feed) {
      setFeedUrl(null);
      setFeedFailed(true);
      return;
    }
    setFeedUrl(feed.url);
    return () => {
      feed.dispose();
    };
  }, [audioOnly, live, src]);

  /**
   * The address the media is read from.
   *
   * A live stream is read from the feed; everything else is read straight
   * from the bridge.
   */
  const mediaSrc = live ? (feedUrl ?? (feedFailed ? src : undefined)) : src;

  /**
   * Ask the media to play, without letting a refusal become an error.
   *
   * The browser refuses to start a media element that the user has not
   * started itself, and says so by rejecting the request. Neither that nor
   * a browser that cannot play media at all is worth an error message: the
   * play button simply stays on the screen.
   */
  const startPlayback = useCallback((video: HTMLVideoElement) => {
    try {
      const started = video.play();
      if (started && typeof started.catch === "function") {
        started.catch(() => undefined);
      }
    } catch {
      // The browser will not play this media.
    }
  }, []);

  /**
   * Tell Android's native media controls what the media is actually doing.
   *
   * The same state is not sent twice. A new session or title is sent again,
   * because the native controls need to point at the new media.
   */
  const notifyNativeMediaState = useCallback(
    (state: NativeMediaState) => {
      if (!androidPlayback) return;

      // The position lets Android's own media surfaces — the notification
      // and the lock screen — show the time of the media that is actually
      // running, instead of a counter stuck at the beginning.
      const position = videoRef.current?.currentTime ?? null;
      const next = {
        state,
        title: title ?? null,
        sessionId: sessionId ?? null,
        position:
          typeof position === "number" && Number.isFinite(position) ? position : null,
      };
      const previous = nativeMediaStateRef.current;
      if (
        previous &&
        previous.state === next.state &&
        previous.title === next.title &&
        previous.sessionId === next.sessionId &&
        previous.position === next.position
      ) {
        return;
      }
      nativeMediaStateRef.current = next;

      try {
        void api
          .setNativeMediaState(next.state, next.title, next.sessionId, next.position)
          .catch(() => {
            // A failed report may be retried by the next real state change.
            if (nativeMediaStateRef.current === next) nativeMediaStateRef.current = null;
          });
      } catch {
        nativeMediaStateRef.current = null;
      }
    },
    [androidPlayback, sessionId, title],
  );

  /**
   * Ask the media to play.
   *
   * A video that follows another one is played without the user pressing
   * the button: the browser lets a media element that the user has
   * already started once carry on by itself. The request is made when the
   * new media is ready, and it is made quietly — a browser that refuses
   * it simply leaves the play button on the screen.
   */
  const requestPlay = useCallback(() => {
    const video = videoRef.current;
    if (!video || !wantsPlayRef.current) return;
    // A hidden Stream screen may only start media when one of the playback
    // modes allows it. This matters while the first session is still being
    // prepared and the Player has not yet had a chance to apply the mode.
    if (!(active || backgroundPlayback || pictureInPictureActive)) return;
    // A video that has run to its end must not start again from the
    // beginning: the player moves on to the next one instead.
    if (!video.paused || video.ended) return;
    startPlayback(video);
  }, [
    active,
    backgroundPlayback,
    pictureInPictureActive,
    startPlayback,
  ]);

  /**
   * Put the chosen speed on the media.
   *
   * The web view rebuilds its media pipeline whenever the source changes or
   * the buffer runs dry, and a new pipeline starts at the media element's
   * **default** speed — which is one. So the speed is written to both
   * places: `defaultPlaybackRate` is what the next pipeline starts at, and
   * `playbackRate` is what the running one uses right now.
   *
   * Without the first one the speed silently falls back to normal as soon as
   * the stream is re-opened, which is exactly when a user who chose 1.5×
   * would notice that it "does not work".
   *
   * The key lock is written here as well: when it is on, the pitch of the
   * music is kept while the speed changes, which is what a DJ's master
   * tempo does.
   */
  const applyRate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    const wanted = rateRef.current;
    if (video.defaultPlaybackRate !== wanted) video.defaultPlaybackRate = wanted;
    if (video.playbackRate !== wanted) video.playbackRate = wanted;
    const withProperty = video as HTMLVideoElement & {
      webkitPreservesPitch?: boolean;
      mozPreservesPitch?: boolean;
    };
    const locked = preservePitchRef.current;
    // When the player was not told what to do, the setting of the media
    // element is left as it is.
    if (locked === undefined) return;
    withProperty.preservesPitch = locked;
    withProperty.webkitPreservesPitch = locked;
    withProperty.mozPreservesPitch = locked;
  }, []);

  useEffect(() => {
    rateRef.current = rate;
    applyRate();
  }, [applyRate, rate, src]);

  useEffect(() => {
    preservePitchRef.current = preservePitch;
    applyRate();
  }, [applyRate, preservePitch]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.volume = volume;
    video.muted = muted;
  }, [muted, volume]);

  // A new source starts from the beginning of its own media.
  useEffect(() => {
    setPosition(startOffset);
    setBuffered(startOffset);
    setScrub(null);
    // The new media is the one the pending seek was waiting for.
    setPendingSeek(null);
    // The new video is played by itself: the user has already started the
    // player once, and the browser lets it carry on by itself.
    wantsPlayRef.current = true;
    // A new video says what it is: its title is drawn over the picture.
    revealTitle();
  }, [revealTitle, src, startOffset]);

  /**
   * A seek that the engine cannot carry out must not freeze the picture.
   *
   * The position the user chose is held while a new stream is opened for
   * it. If that stream never arrives, the media that is still playing gets
   * its own position back.
   */
  useEffect(() => {
    if (pendingSeek === null) return;
    const timer = window.setTimeout(() => setPendingSeek(null), PENDING_SEEK_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [pendingSeek]);

  /**
   * A stalled stream must not spin for ever.
   *
   * The buffering spinner is cleared by the media element's own "can play"
   * and "playing" events. When a source stops serving bytes those events
   * never come, and the spinner would stand on the screen for as long as
   * the user keeps looking at it. After a bounded stall the spinner is
   * ended here and the failure is reported, the same way a network error
   * would be.
   */
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => {
      setWaiting(false);
      onError?.("The stream stopped responding. Try playing it again, or pick another quality.");
    }, STALL_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [waiting, onError]);

  /**
   * Keep the controls on the screen exactly when they are useful.
   *
   * Fullscreen plays a film for eyes that want to see it, so the controls
   * appear with a tap and retire while the film runs. They stay up while
   * the video is paused, while it is still finding its bytes, and for as
   * long as the user is actually using them; and they always come back
   * before leaving fullscreen, where they are part of the card again.
   */
  useEffect(() => {
    if (!immersiveLayout) {
      setControlsVisible(true);
      return;
    }
    if (!playing || waiting || scrub !== null || !controlsVisible) {
      return;
    }
    const timer = window.setTimeout(
      () => setControlsVisible(false),
      CONTROLS_TIMEOUT_MS,
    );
    return () => window.clearTimeout(timer);
    // `controlsActivity` is a deliberate dependency: touching any control
    // restarts the moment of patience.
  }, [
    controlsActivity,
    controlsVisible,
    immersiveLayout,
    playing,
    scrub,
    waiting,
  ]);

  useEffect(() => {
    const onFullscreenChange = () => {
      setFullscreen(document.fullscreenElement !== null);
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  /**
   * Follow Android's native fullscreen state.
   *
   * The native shell sends this event after the system bars have really
   * changed.  It is also sent when Android's Back button leaves fullscreen,
   * so the button never claims to be in a mode that has already ended.
   */
  useEffect(() => {
    const onNativeFullscreen = (event: Event) => {
      const detail = (event as CustomEvent<{ active?: boolean }>).detail;
      const active = detail?.active === true;
      setNativeFullscreen(active);
      setFullscreen(active);
    };
    window.addEventListener("vydrill:native-fullscreen", onNativeFullscreen);
    return () =>
      window.removeEventListener("vydrill:native-fullscreen", onNativeFullscreen);
  }, []);

  /**
   * Report whether Picture-in-Picture is active.
   *
   * The shell keeps the stream mounted while it is floating, so leaving the
   * Stream screen cannot close the playback session behind the small window.
   */
  const reportPictureInPictureState = useCallback(
    (active: boolean) => {
      setPictureInPictureActive(active);
      onPictureInPictureChange?.(active);
    },
    [onPictureInPictureChange],
  );

  /**
   * Follow Android's native Picture-in-Picture state.
   *
   * The native shell sends this event after Android's Activity window has
   * really entered or left Picture-in-Picture.
   */
  useEffect(() => {
    const onNativePictureInPicture = (event: Event) => {
      const detail = (event as CustomEvent<{ active?: boolean }>).detail;
      const active = detail?.active === true;
      nativePictureInPictureActiveRef.current = active;
      setNativePictureInPictureActive(active);

      if (active) {
        setPictureInPictureSupported(true);
        onPictureInPictureSupportChange?.(true);
      }

      const video = videoRef.current;
      const standardActive = video ? pictureInPictureIsActive(video) : false;
      reportPictureInPictureState(standardActive || active);
    };
    window.addEventListener(
      "vydrill:native-picture-in-picture",
      onNativePictureInPicture,
    );
    return () =>
      window.removeEventListener(
        "vydrill:native-picture-in-picture",
        onNativePictureInPicture,
      );
  }, [onPictureInPictureSupportChange, reportPictureInPictureState]);

  /**
   * Detect Picture-in-Picture support and follow its state.
   *
   * Chromium uses the standard API. WebKitGTK and WKWebView use the older
   * presentation-mode API. Android's Activity window is the final fallback
   * for a WebView that implements neither browser API.
   */
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const standard = supportsStandardPictureInPicture(video);
    const webkit = supportsWebkitPictureInPicture(video);
    let cancelled = false;

    const publishSupport = (nativeSupported = false) => {
      const supported = standard || webkit || nativeSupported;
      setPictureInPictureSupported(supported);
      onPictureInPictureSupportChange?.(supported);
    };
    const update = () =>
      reportPictureInPictureState(
        pictureInPictureIsActive(video) || nativePictureInPictureActiveRef.current,
      );

    video.addEventListener("enterpictureinpicture", update);
    video.addEventListener("leavepictureinpicture", update);
    // WebKit's event really ends in "changed", not "change".
    video.addEventListener("webkitpresentationmodechanged", update);

    if (androidPlayback) {
      // The native answer is asynchronous. Until it arrives, the browser
      // APIs are still checked and the initial native state is honoured.
      update();
      void api
        .nativePictureInPictureStatus()
        .then((result) => {
          if (cancelled) return;
          // The native shell's current answer replaces the initial value.
          nativePictureInPictureActiveRef.current = result.active;
          setNativePictureInPictureActive(result.active);
          publishSupport(
            result.supported || result.active || nativePictureInPictureActiveRef.current,
          );
          update();
        })
        .catch(() => {
          if (cancelled) return;
          publishSupport(nativePictureInPictureActiveRef.current);
          update();
        });
    } else {
      publishSupport();
      update();
    }

    return () => {
      cancelled = true;
      video.removeEventListener("enterpictureinpicture", update);
      video.removeEventListener("leavepictureinpicture", update);
      video.removeEventListener("webkitpresentationmodechanged", update);
    };
  }, [
    androidPlayback,
    onPictureInPictureSupportChange,
    reportPictureInPictureState,
    src,
  ]);

  /**
   * Leave Picture-in-Picture when the video is floating.
   *
   * The standard API is used on Chromium and WebKit's presentation-mode API
   * is used on WebKitGTK and WKWebView. Android's native Activity window
   * is closed when that is the mode that is active.
   */
  const leavePictureInPicture = useCallback(async () => {
    const video = videoRef.current;
    if (!video) return;

    try {
      if (androidPlayback && nativePictureInPictureActiveRef.current) {
        const result = await api.setNativePictureInPicture(false);
        nativePictureInPictureActiveRef.current = result.active;
        setNativePictureInPictureActive(result.active);
        reportPictureInPictureState(result.active || pictureInPictureIsActive(video));
        return;
      }

      if (
        document.pictureInPictureElement === video &&
        typeof document.exitPictureInPicture === "function"
      ) {
        await document.exitPictureInPicture();
      } else if (
        video.webkitPresentationMode === "picture-in-picture" &&
        typeof video.webkitSetPresentationMode === "function"
      ) {
        video.webkitSetPresentationMode("inline");
      }
      reportPictureInPictureState(
        pictureInPictureIsActive(video) || nativePictureInPictureActiveRef.current,
      );
    } catch {
      const message = "Picture-in-Picture could not be closed in this web view.";
      setPictureInPictureMessage(message);
      onError?.(message);
    }
  }, [androidPlayback, onError, reportPictureInPictureState]);

  /**
   * Put the video into Picture-in-Picture, or take it out again.
   *
   * The request is made by a checkbox, so it keeps the user gesture that
   * the browser requires. Android's native Activity window is used only when
   * neither browser API is available.
   */
  const togglePictureInPicture = useCallback(async () => {
    const video = videoRef.current;
    if (!video) return;

    setPictureInPictureMessage(null);
    if (
      pictureInPictureActive ||
      pictureInPictureIsActive(video) ||
      nativePictureInPictureActiveRef.current
    ) {
      await leavePictureInPicture();
      return;
    }

    try {
      if (supportsStandardPictureInPicture(video)) {
        try {
          await video.requestPictureInPicture();
          reportPictureInPictureState(pictureInPictureIsActive(video));
          return;
        } catch (error) {
          // Android WebViews can expose the browser method while refusing
          // the request in their current state.  Keep that failure and try
          // the Activity-level fallback below.
          if (!androidPlayback) throw error;
        }
      }

      if (supportsWebkitPictureInPicture(video) && video.webkitSetPresentationMode) {
        try {
          video.webkitSetPresentationMode("picture-in-picture");
          if (!pictureInPictureIsActive(video)) {
            throw new Error("The web view did not enter Picture-in-Picture.");
          }
          reportPictureInPictureState(true);
          return;
        } catch (error) {
          if (!androidPlayback) throw error;
        }
      }

      if (androidPlayback) {
        const result = await api.setNativePictureInPicture(true);
        nativePictureInPictureActiveRef.current = result.active;
        setNativePictureInPictureActive(result.active);
        if (!result.supported) {
          setPictureInPictureSupported(false);
          onPictureInPictureSupportChange?.(false);
          throw new Error("Android does not support native Picture-in-Picture.");
        }
        setPictureInPictureSupported(true);
        onPictureInPictureSupportChange?.(true);
        if (!result.active) {
          throw new Error("Android did not enter native Picture-in-Picture.");
        }
        reportPictureInPictureState(result.active || pictureInPictureIsActive(video));
        return;
      }

      setPictureInPictureSupported(false);
      onPictureInPictureSupportChange?.(false);
      setPictureInPictureMessage(
        "Picture-in-Picture is not available in this web view.",
      );
    } catch {
      reportPictureInPictureState(false);
      const message = "Picture-in-Picture could not be started in this web view.";
      setPictureInPictureMessage(message);
      onError?.(message);
    }
  }, [
    androidPlayback,
    leavePictureInPicture,
    onError,
    onPictureInPictureSupportChange,
    pictureInPictureActive,
    reportPictureInPictureState,
  ]);

  /** Let the Player card's checkbox drive the native video window. */
  useImperativeHandle(
    ref,
    () => ({
      togglePictureInPicture,
      leavePictureInPicture,
      mediaElement: () => videoRef.current,
    }),
    [leavePictureInPicture, togglePictureInPicture],
  );

  /**
   * Apply the current playback mode when the Stream screen is shown or hidden.
   *
   * The media element itself stays mounted across navigation. When the user
   * has not enabled background playback and the Stream screen is no longer
   * visible, the video is paused instead of being destroyed. Returning to
   * the screen resumes it only when the user had not paused it deliberately.
   */
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const playbackAllowed =
      active || backgroundPlayback || pictureInPictureActive;
    const shouldPlay = wantsPlayRef.current && playbackAllowed;
    const becameAllowed = shouldPlay && !previousPlaybackAllowedRef.current;

    if (becameAllowed && video.paused && !video.ended) {
      startPlayback(video);
    } else if (!shouldPlay && !video.paused) {
      video.pause();
    }
    previousPlaybackAllowedRef.current = playbackAllowed;
  }, [active, backgroundPlayback, pictureInPictureActive, startPlayback]);

  /**
   * Keep a hidden or locked application playing.
   *
   * A native Picture-in-Picture window and background playback are meant to
   * survive the application being hidden and the screen being locked. Some
   * web views pause their media as the page becomes hidden, so the player
   * asks the element to continue whenever the page is shown, restored or
   * frozen. The operating system may still suspend a machine that the user
   * explicitly puts to sleep; that cannot be overridden by an application.
   */
  useEffect(() => {
    const continuePlayback = () => {
      const video = videoRef.current;
      if (!video) return;
      const playbackAllowed =
        active || backgroundPlayback || pictureInPictureActive;
      if (
        playbackAllowed &&
        wantsPlayRef.current &&
        video.paused &&
        !video.ended
      ) {
        startPlayback(video);
      }
      if (!document.hidden && !video.paused && androidPlayback) {
        // The page has come back to the front. While it was hidden, Android
        // may have refused the foreground-service start that background
        // playback depends on — a service may only begin while the
        // application is visible. Reporting the state again gives the
        // native shell a fresh chance to protect the playback that is
        // still running.
        nativeMediaStateRef.current = null;
        notifyNativeMediaState("playing");
      }
    };

    document.addEventListener("visibilitychange", continuePlayback);
    window.addEventListener("pageshow", continuePlayback);
    window.addEventListener("focus", continuePlayback);
    document.addEventListener("resume", continuePlayback);
    return () => {
      document.removeEventListener("visibilitychange", continuePlayback);
      window.removeEventListener("pageshow", continuePlayback);
      window.removeEventListener("focus", continuePlayback);
      document.removeEventListener("resume", continuePlayback);
    };
  }, [
    active,
    androidPlayback,
    backgroundPlayback,
    notifyNativeMediaState,
    pictureInPictureActive,
    startPlayback,
  ]);

  // -- events --------------------------------------------------------------

  const handleLoadedMetadata = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    // A pipeline that has just been built starts at the default speed, and
    // the new media is played by itself.
    applyRate();
    requestPlay();
    if (restoreAt === null) return;
    // The media of a session that starts at a position already begins
    // there; a complete file is seeked to the position instead.
    const target = Math.max(0, restoreAt - startOffset);
    if (target > 0 && Number.isFinite(video.duration)) {
      video.currentTime = Math.min(target, Math.max(0, video.duration - 0.5));
    }
    onRestoreDone?.();
  }, [applyRate, onRestoreDone, requestPlay, restoreAt, startOffset]);

  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    const at = video.currentTime + startOffset;
    setPosition(at);
    // While a new stream is being opened for a position, the position the
    // user asked for is the one that counts — the media on screen is still
    // playing at its own, older place.
    onPosition?.(pendingSeek ?? at);
  }, [onPosition, pendingSeek, startOffset]);

  const handleProgress = useCallback(() => {
    const video = videoRef.current;
    if (!video || video.buffered.length === 0) return;
    // The buffered range that reaches furthest is the one the player can
    // seek inside without waiting for more data.
    const end = video.buffered.end(video.buffered.length - 1);
    setBuffered(end + startOffset);
  }, [startOffset]);

  const handleError = useCallback(() => {
    const video = videoRef.current;
    const code = video?.error?.code;
    // Chromium 37 emits a transient empty error event while it replaces a
    // media pipeline. The element has no MediaError at that point and goes
    // on to load and play the new address normally. Treating that event as
    // a failure leaves a false "Playback failed" message over working media.
    if (!video?.error) return;
    // The media could not be played, so the position the user was waiting
    // for is given back to the media that is still there.
    setPendingSeek(null);
    // The error of a feed that has been given up on belongs to the feed:
    // the address that replaces it reports its own errors.
    if (feedErrorsRef.current > 0) {
      feedErrorsRef.current -= 1;
      return;
    }
    const message =
      code === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED
        ? "This quality cannot be played back here. Pick another quality."
        : code === MediaError.MEDIA_ERR_DECODE
          ? "The stream could not be decoded. Try another quality."
          : "Playback failed. Try another quality, or start the video again.";
    onError?.(message);
  }, [onError]);

  // -- controls ------------------------------------------------------------

  const togglePlay = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      wantsPlayRef.current = true;
      startPlayback(video);
    } else {
      // The user paused the video: it must not start again by itself.
      wantsPlayRef.current = false;
      video.pause();
    }
  }, [startPlayback]);

  /**
   * Publish the playback controls to the operating system.
   *
   * The desktop web view shares the system's media session. That gives the
   * user lock-screen and keyboard media controls for the floating player,
   * and it tells the operating system that media is still active while the
   * application window is hidden.
   */
  useEffect(() => {
    const mediaSession = navigator.mediaSession;
    if (!mediaSession) return;

    const play = () => {
      const video = videoRef.current;
      if (!video) return;
      wantsPlayRef.current = true;
      startPlayback(video);
    };
    const pause = () => {
      const video = videoRef.current;
      if (!video) return;
      wantsPlayRef.current = false;
      video.pause();
    };

    try {
      mediaSession.setActionHandler("play", play);
      mediaSession.setActionHandler("pause", pause);
      mediaSession.setActionHandler("stop", pause);
    } catch {
      // An older web view may not offer every media action.
    }

    return () => {
      try {
        mediaSession.setActionHandler("play", null);
        mediaSession.setActionHandler("pause", null);
        mediaSession.setActionHandler("stop", null);
      } catch {
        // The web view may already have been closed.
      }
    };
  }, [startPlayback]);

  const skip = useCallback(
    (seconds: number) => {
      const video = videoRef.current;
      if (!video) return;
      const next = Math.min(
        total || Number.MAX_SAFE_INTEGER,
        Math.max(0, video.currentTime + seconds),
      );
      video.currentTime = next;
      const at = next + startOffset;
      setPosition(at);
      onPosition?.(at);
    },
    [onPosition, startOffset, total],
  );

  const commitSeek = useCallback(
    (value: number) => {
      // This call carries the seek out, so the timer that would carry it
      // out again is cancelled. Without that, releasing the slider and
      // then waiting for the timer seeks **twice** — and every seek opens
      // a new stream, which is slow enough to notice.
      if (seekTimer.current !== null) {
        window.clearTimeout(seekTimer.current);
        seekTimer.current = null;
      }
      setScrub(null);
      scrubRef.current = null;
      const clamped = total ? Math.min(Math.max(0, value), total) : Math.max(0, value);
      if (Math.abs(clamped - position) < 0.5 && pendingSeek === null) return;

      // The same target is not carried out twice: the engine would open a
      // second stream for it, and the first one would be thrown away.
      if (pendingSeek !== null && Math.abs(clamped - pendingSeek) < 0.5) return;
      const now = Date.now();
      const previous = lastCommit.current;
      if (previous && previous.value === clamped && now - previous.at < REPEAT_COMMIT_MS) {
        return;
      }
      lastCommit.current = { value: clamped, at: now };

      if (seekMode === "native") {
        // The media is complete: the player moves inside it.
        const video = videoRef.current;
        if (video) {
          video.currentTime = Math.max(0, clamped - startOffset);
          setPosition(clamped);
          onPosition?.(clamped);
        }
        return;
      }
      // The media is still being written. The part that has already arrived
      // is in the file, so a position inside it is reached by moving inside
      // the media — instantly, and without fetching anything again. A
      // position that has not arrived yet needs a new stream, which the
      // screen opens at that position.
      if (clamped <= buffered && clamped >= startOffset) {
        const video = videoRef.current;
        if (video) {
          video.currentTime = Math.max(0, clamped - startOffset);
          setPosition(clamped);
          onPosition?.(clamped);
          return;
        }
      }
      // The position the user chose is held while the new stream is
      // opened, so the picture does not jump back to where it was.
      setPendingSeek(clamped);
      onSeek(clamped);
    },
    [buffered, onPosition, onSeek, pendingSeek, position, seekMode, startOffset, total],
  );

  const handleScrub = useCallback(
    (value: number) => {
      scrubRef.current = value;
      setScrub(value);
      if (seekTimer.current !== null) window.clearTimeout(seekTimer.current);
      seekTimer.current = window.setTimeout(() => {
        seekTimer.current = null;
        commitSeek(value);
      }, SEEK_DEBOUNCE_MS);
    },
    [commitSeek],
  );

  useEffect(() => {
    return () => {
      if (seekTimer.current !== null) window.clearTimeout(seekTimer.current);
    };
  }, []);

  const toggleFullscreen = useCallback(async () => {
    const container = containerRef.current;
    if (!container) return;

    if (androidPlayback) {
      const wanted = !fullscreen;
      try {
        const result = await api.setNativeFullscreen(wanted);
        if (result.supported) {
          setNativeFullscreen(result.active);
          setFullscreen(result.active);
          return;
        }
      } catch {
        // A native-shell failure falls back to the browser API.  Some OEM
        // WebViews do implement it even though they are not perfectly
        // consistent, so it is still better than a dead button.
      }
    }

    if (document.fullscreenElement) {
      if (typeof document.exitFullscreen === "function") {
        await document.exitFullscreen().catch(() => undefined);
      }
    } else if (typeof container.requestFullscreen === "function") {
      await container.requestFullscreen().catch(() => undefined);
    }
  }, [androidPlayback, fullscreen]);

  // -- keyboard ------------------------------------------------------------

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(target.tagName)) {
        return;
      }
      if (event.key === " " || event.key === "k") {
        event.preventDefault();
        togglePlay();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        skip(-10);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        skip(10);
      } else if (event.key === "m") {
        setMuted((current) => !current);
      } else if (event.key === "f" && !audioOnly) {
        void toggleFullscreen();
      }
    },
    [audioOnly, skip, toggleFullscreen, togglePlay],
  );

  /**
   * A tap on the picture plays or pauses it — unless the fullscreen controls
   * are tucked away, in which case the first tap only brings them back.
   * Tapping the picture is also how the title returns.
   */
  const handleVideoTap = useCallback(() => {
    revealTitle();
    if (immersiveLayout && !controlsVisible) {
      setControlsVisible(true);
      return;
    }
    togglePlay();
  }, [controlsVisible, immersiveLayout, revealTitle, togglePlay]);

  // -- rendering -----------------------------------------------------------

  const playedPercent = total > 0 ? Math.min(100, (shown / total) * 100) : 0;
  const bufferedPercent = total > 0 ? Math.min(100, (buffered / total) * 100) : 0;
  const volumePercent = muted ? 0 : Math.min(100, Math.max(0, volume * 100));

  return (
    <div
      ref={containerRef}
      data-native-fullscreen={nativeFullscreen ? "true" : undefined}
      data-native-picture-in-picture={
        nativePictureInPictureActive ? "true" : undefined
      }
      className={cn(
        "@container/player overflow-hidden rounded-xl bg-black",
        (nativeFullscreen || nativePictureInPictureActive) &&
          "fixed inset-0 z-[100] rounded-none",
        // In the immersive layout the controls float over the picture
        // instead of standing below it: the media element then owns the
        // whole screen — width and height — and the bar of buttons costs
        // it nothing.
        immersiveLayout && "relative flex flex-col",
      )}
      onKeyDown={handleKeyDown}
      onMouseMove={revealTitle}
      tabIndex={-1}
    >
      <div className={cn("relative", immersiveLayout && "min-h-0 flex-1")}>
        <video
          ref={videoRef}
          src={mediaSrc}
          autoPlay
          playsInline
          preload="auto"
          className={cn(
            "aspect-video w-full bg-black",
            immersiveLayout && "h-full object-contain",
          )}
          onClick={handleVideoTap}
          onLoadedMetadata={handleLoadedMetadata}
          onPlay={() => {
            setPlaying(true);
            if (navigator.mediaSession) {
              navigator.mediaSession.playbackState = "playing";
            }
            notifyNativeMediaState("playing");
            // A pipeline that has just been (re)built starts at the default
            // speed, so the chosen speed is put back on it.
            applyRate();
            // The title is shown when the video starts, and fades away by
            // itself once it has been playing for a moment.
            revealTitle();
          }}
          onCanPlay={() => {
            setWaiting(false);
            applyRate();
            // The media is ready: it is played by itself, so that the video
            // that follows another one starts without the user asking.
            requestPlay();
          }}
          onRateChange={applyRate}
          onPause={() => {
            setPlaying(false);
            if (navigator.mediaSession) {
              navigator.mediaSession.playbackState = "paused";
            }
            notifyNativeMediaState("paused");
            // A paused video is one the user is looking at: its title stays.
            setTitleVisible(true);
          }}
          onTimeUpdate={handleTimeUpdate}
          onProgress={handleProgress}
          onWaiting={() => setWaiting(true)}
          onPlaying={() => setWaiting(false)}
          onEnded={() => {
            notifyNativeMediaState("stopped");
            onEnded?.();
          }}
          onError={handleError}
        />

        {audioOnly ? (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-2 bg-gradient-to-br from-neutral-900 to-black text-white/85">
            <span className="flex size-16 items-center justify-center rounded-full bg-white/10">
              <Music2 className="size-7" aria-hidden />
            </span>
            <span className="text-xs font-medium">Music only</span>
            <span className="text-[10px] text-white/50">No video data is being downloaded</span>
          </div>
        ) : null}

        {waiting || busy ? (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <Loader2 className="size-8 animate-spin text-white/90" aria-label="Buffering" />
          </div>
        ) : null}

        {!playing && !busy ? (
          <button
            type="button"
            onClick={togglePlay}
            aria-label="Play"
            className="absolute inset-0 flex items-center justify-center"
          >
            <span className="flex size-16 items-center justify-center rounded-full bg-black/55 text-white backdrop-blur-sm">
              <Play className="size-7 translate-x-0.5" aria-hidden />
            </span>
          </button>
        ) : null}

        {/*
          The title of the video, drawn over the picture.

          The source's own player does the same: the title is there when the
          video starts, when the mouse moves, and while the video is
          paused, and it fades away by itself while the video plays on. The
          shade behind it is what keeps the text legible over a bright
          frame.
        */}
        {title ? (
          <div
            className={cn(
              "pointer-events-none absolute inset-x-0 top-0 z-20 bg-gradient-to-b",
              "from-black/75 via-black/35 to-transparent px-4 pb-10 pt-3",
              "transition-opacity duration-300 ease-out",
              titleVisible ? "opacity-100" : "opacity-0",
            )}
          >
            <p className="truncate text-sm font-semibold leading-tight text-white drop-shadow-sm">
              {title}
            </p>
            {subtitle ? (
              <p className="mt-0.5 truncate text-xs text-white/80 drop-shadow-sm">
                {subtitle}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* -- the controls -- */}
      {/*
        The controls must never be compressed. In the immersive layout the
        container is a fixed-height column and the picture above is allowed
        to shrink; a flexible controls row would be the next victim of that
        shrink, and `overflow-hidden` on the container would then clip the
        seek bar, the volume slider and the speed menu out of the screen —
        exactly what a rotated phone in fullscreen once showed.

        In fullscreen they also step aside while the film plays: the row
        slides below the container edge and ignores touches until a tap on
        the picture brings it back.
      */}
      <div
        className={cn(
          "flex-none shrink-0 space-y-2 bg-[#0d0e16] px-3 pb-2.5 pt-2 text-white/90",
          "transition-all duration-300 ease-out",
          immersiveLayout && "absolute inset-x-0 bottom-0 z-30",
          immersiveLayout &&
            !controlsVisible &&
            "pointer-events-none translate-y-full opacity-0",
        )}
        onPointerDown={bumpControlsActivity}
      >
        {/* The seek bar, with the downloaded part drawn behind it. */}
        <div className="relative flex h-4 items-center">
          <div className="pointer-events-none absolute inset-x-0 h-1 overflow-hidden rounded-full bg-white/15">
            <div
              className="absolute inset-y-0 left-0 bg-white/35"
              style={{ width: `${bufferedPercent}%` }}
            />
            <div
              className="absolute inset-y-0 left-0 bg-primary"
              style={{ width: `${playedPercent}%` }}
            />
          </div>
          <input
            type="range"
            className="vydrill-seek relative z-10 w-full"
            min={0}
            max={total || 1}
            step={0.5}
            value={Math.min(shown, total || 1)}
            onChange={(event) => handleScrub(Number(event.target.value))}
            onPointerUp={() => {
              if (scrubRef.current !== null) commitSeek(scrubRef.current);
            }}
            onKeyUp={(event) => {
              if (
                (event.key === "Enter" || event.key === " ") &&
                scrubRef.current !== null
              ) {
                commitSeek(scrubRef.current);
              }
            }}
            aria-label="Seek"
            aria-valuetext={`${formatDuration(shown)} of ${formatDuration(total)}`}
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {onPrevious ? (
            <button
              type="button"
              onClick={onPrevious}
              disabled={!hasPrevious}
              aria-label="Previous video"
              title="Previous video"
              className="rounded-md p-1.5 transition-colors hover:bg-white/10 disabled:opacity-30"
            >
              <SkipBack className="size-4" aria-hidden />
            </button>
          ) : null}

          <button
            type="button"
            onClick={togglePlay}
            aria-label={playing ? "Pause" : "Play"}
            title={playing ? "Pause" : "Play"}
            className="rounded-md p-1.5 transition-colors hover:bg-white/10"
          >
            {playing ? (
              <Pause className="size-5" aria-hidden />
            ) : (
              <Play className="size-5" aria-hidden />
            )}
          </button>

          {onNext ? (
            <button
              type="button"
              onClick={onNext}
              disabled={!hasNext}
              aria-label="Next video"
              title="Next video"
              className="rounded-md p-1.5 transition-colors hover:bg-white/10 disabled:opacity-30"
            >
              <SkipForward className="size-4" aria-hidden />
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => skip(-10)}
            aria-label="Back ten seconds"
            title="Back 10 seconds"
            className="rounded-md p-1.5 transition-colors hover:bg-white/10"
          >
            <RotateCcw className="size-4" aria-hidden />
          </button>

          <button
            type="button"
            onClick={() => skip(10)}
            aria-label="Forward ten seconds"
            title="Forward 10 seconds"
            className="rounded-md p-1.5 transition-colors hover:bg-white/10"
          >
            <RotateCw className="size-4" aria-hidden />
          </button>

          <span className="ml-1 min-w-0 shrink truncate font-mono text-[11px] tabular-nums text-white/80">
            {formatDuration(shown)} / {formatDuration(total || null)}
          </span>

          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setMuted((current) => !current)}
                aria-label={muted ? "Unmute" : "Mute"}
                title={muted ? "Unmute" : "Mute"}
                className="rounded-md p-1.5 transition-colors hover:bg-white/10"
              >
                {muted || volume === 0 ? (
                  <VolumeX className="size-4" aria-hidden />
                ) : (
                  <Volume2 className="size-4" aria-hidden />
                )}
              </button>
              {/*
                The volume is drawn the same way the seek bar is: the line
                that is filled is the level itself, so the eye can read the
                loudness instead of only the position of the thumb.
              */}
              <div className="relative flex h-3 w-12 items-center @xl/player:w-20">
                <div className="pointer-events-none absolute inset-x-0 h-1 overflow-hidden rounded-full bg-white/15">
                  <div
                    className="absolute inset-y-0 left-0 rounded-full bg-white/90 transition-[width] duration-100 ease-out"
                    style={{ width: `${volumePercent}%` }}
                  />
                </div>
                <input
                  type="range"
                  className="vydrill-volume relative z-10 w-full"
                  min={0}
                  max={1}
                  step={0.05}
                  value={muted ? 0 : volume}
                  onChange={(event) => {
                    const next = Number(event.target.value);
                    setVolume(next);
                    setMuted(next === 0);
                  }}
                  aria-label="Volume"
                />
              </div>
            </div>

            <label className="flex items-center gap-1 rounded-md px-1.5 py-1 transition-colors hover:bg-white/10">
              <Gauge className="size-4" aria-hidden />
              {/*
                The speed is chosen from a menu of VyDrill's own rather than
                from a native drop-down. A native menu is painted by the
                operating system, in the operating system's colours: a light
                menu with light text on top of the player's dark controls is
                unreadable, and no amount of styling of the element itself
                changes it. The menu here is drawn by the application, so it
                looks the same in every theme and on every platform.
              */}
              <SpeedMenu
                rate={rate}
                onChange={(next) => onRateChange(next)}
              />
            </label>

            {!audioOnly ? (
              <button
                type="button"
                onClick={() => void toggleFullscreen()}
                aria-label={fullscreen ? "Leave full screen" : "Full screen"}
                title={fullscreen ? "Leave full screen" : "Full screen"}
                className="rounded-md p-1.5 transition-colors hover:bg-white/10"
              >
                {fullscreen ? (
                  <Minimize className="size-4" aria-hidden />
                ) : (
                  <Maximize className="size-4" aria-hidden />
                )}
              </button>
            ) : null}
          </div>
        </div>

        {delivery ? <p className="text-[10px] text-white/50">{delivery}</p> : null}
        {!audioOnly && pictureInPictureSupported === false ? (
          <p className="text-[10px] text-white/50">
            Picture-in-Picture is not available in this web view.
          </p>
        ) : null}
        {pictureInPictureMessage ? (
          <p role="status" className="text-[10px] text-warning">
            {pictureInPictureMessage}
          </p>
        ) : null}
      </div>
    </div>
  );
});
