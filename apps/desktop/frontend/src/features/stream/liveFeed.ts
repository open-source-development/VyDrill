/**
 * Feeding a live stream to the player.
 *
 * A stream that is still being written is served **without a length**: the
 * bytes arrive in pieces and the end is not known. A player that is given
 * such a resource treats it as a live broadcast, and a live broadcast has
 * two limits that VyDrill cannot do with:
 *
 * * it can only be played at one speed, and
 * * it cannot be started without the user pressing play.
 *
 * A **media source** is the way around both. The application fetches the
 * bytes itself, hands them to the player one piece at a time, and the
 * player then holds a video whose length it knows: it can be played at any
 * speed, and it can be seeked inside the part that has arrived.
 *
 * The feed is an addition, not a replacement: when a web view cannot feed
 * a media source — or when the media turns out not to fit one — the plain
 * address is used and the stream plays at its normal speed.
 */

/** A media source that is being fed to the player. */
export interface LiveFeed {
  /** The address the media element is pointed at. */
  readonly url: string;
  /** Stop the feed and let go of what it holds. */
  dispose(): void;
}

/**
 * The media types a live stream can be.
 *
 * A live stream is always an MP4 with H.264 and AAC in it: the engine
 * writes one itself whenever the source offers something a browser cannot
 * play. The types are tried in turn, because a web view supports a
 * different set of them.
 */
export const LIVE_MIME_TYPES = [
  'video/mp4; codecs="avc1.42E01E, mp4a.40.2"',
  'video/mp4; codecs="avc1.4D401E, mp4a.40.2"',
  'video/mp4; codecs="avc1.4D401F, mp4a.40.2"',
  'video/mp4; codecs="avc1.4D4020, mp4a.40.2"',
  'video/mp4; codecs="avc1.640028, mp4a.40.2"',
  'video/mp4; codecs="avc1, mp4a.40.2"',
  // A generic MP4 source buffer lets the browser accept the exact profile
  // carried by the source.  Some Android WebViews reject every explicit
  // codec spelling even though they support the same H.264/AAC streams.
  "video/mp4",
] as const;

/**
 * The media types an audio-only live stream can be.
 *
 * The music-only writer produces a fragmented MP4 carrying AAC. The media
 * source must therefore be opened as audio, not as a video whose picture is
 * missing.
 */
export const LIVE_AUDIO_MIME_TYPES = [
  'audio/mp4; codecs="mp4a.40.2"',
  "audio/mp4",
] as const;

/**
 * How long the address of a feed is kept alive after it is let go.
 *
 * The player may still be pointing at the address when the feed is
 * released — the media element is given the next one a moment later — so
 * the old address is taken back a little while afterwards.
 */
const REVOKE_DELAY_MS = 1_000;

/** Whether this web view can feed a media source at all. */
export function canFeedLiveStream(): boolean {
  return (
    typeof MediaSource !== "undefined" &&
    typeof URL !== "undefined" &&
    typeof URL.createObjectURL === "function"
  );
}

/** How the live feed should negotiate the media source. */
export interface LiveFeedOptions {
  /** The stream carries only an audio track. */
  audioOnly?: boolean;
}

/**
 * Start feeding a live stream to the player.
 *
 * `onFailure` is called when the media cannot be fed — when the fetch
 * fails, or when the player refuses the pieces it is given. The caller
 * then falls back to the plain address.
 *
 * `null` is returned when this web view cannot feed a media source at all.
 */
export function startLiveFeed(
  src: string,
  onFailure?: () => void,
  options: LiveFeedOptions = {},
): LiveFeed | null {
  if (!canFeedLiveStream()) return null;
  const candidates = options.audioOnly ? LIVE_AUDIO_MIME_TYPES : LIVE_MIME_TYPES;
  const mime = candidates.find((type) => MediaSource.isTypeSupported(type));
  if (!mime) return null;

  const source = new MediaSource();
  const address = URL.createObjectURL(source);
  const controller = new AbortController();
  /** The pieces that have arrived and are waiting for the buffer. */
  const queue: Uint8Array<ArrayBuffer>[] = [];
  let buffer: SourceBuffer | null = null;
  /** True while a piece is being put into the buffer. */
  let updating = false;
  /** True once the whole stream has been fetched. */
  let finished = false;
  /** True once the feed has stopped, for whatever reason. */
  let stopped = false;

  /** Tell the player that the stream has ended. */
  const close = () => {
    if (stopped) return;
    try {
      source.endOfStream();
    } catch {
      // The player has already let go of the source: there is nothing to
      // close, and the stream is over either way.
    }
  };

  /** Report that the feed cannot carry the media. */
  const fail = () => {
    if (stopped) return;
    stopped = true;
    controller.abort();
    onFailure?.();
  };

  /** Put the next piece of the stream into the buffer. */
  const pump = () => {
    if (stopped || updating || !buffer) return;
    const next = queue.shift();
    if (!next) {
      if (finished) close();
      return;
    }
    updating = true;
    try {
      buffer.appendBuffer(next);
    } catch {
      updating = false;
      fail();
    }
  };

  /** Fetch the stream and hand its pieces to the buffer, one at a time. */
  const pumpStream = async () => {
    try {
      const response = await fetch(src, {
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok || !response.body) {
        throw new Error(`the stream answered ${response.status}`);
      }
      const reader = response.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (stopped) return;
        if (done) break;
        if (value) {
          // The piece comes from the network, so it is held by an ordinary
          // buffer rather than by a shared one.
          queue.push(value as Uint8Array<ArrayBuffer>);
          pump();
        }
      }
      finished = true;
      pump();
    } catch {
      // The stream was cut short, or it could not be fetched at all.
      fail();
    }
  };

  const onOpen = () => {
    if (stopped) return;
    try {
      buffer = source.addSourceBuffer(mime);
    } catch {
      fail();
      return;
    }
    // The pieces are kept in order, and the player makes room for the new
    // ones itself as the stream goes on.
    buffer.mode = "segments";
    buffer.addEventListener("updateend", () => {
      updating = false;
      pump();
    });
    buffer.addEventListener("error", () => {
      updating = false;
      fail();
    });
    void pumpStream();
  };

  source.addEventListener("sourceopen", onOpen);

  return {
    url: address,
    dispose() {
      stopped = true;
      controller.abort();
      source.removeEventListener("sourceopen", onOpen);
      window.setTimeout(() => URL.revokeObjectURL(address), REVOKE_DELAY_MS);
    },
  };
}
