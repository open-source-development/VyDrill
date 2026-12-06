/**
 * Choosing the stream that playback starts with.
 *
 * A desktop can carry the source's best stream, but a phone should not begin
 * by asking the device to decode and re-encode a 4K/60 video.  The Android
 * build therefore starts with a bounded, 30-frame stream whenever the source
 * offers one.  The user can still choose any quality from the list; these
 * defaults only decide what happens when Play is pressed first.
 */

import type { MediaFormat } from "@/types";

/** The video codecs an MP4 player can carry without re-encoding the picture. */
const COPYABLE_VIDEO_CODECS = new Set(["avc1", "avc", "h264", "h.264", "x264", "avc3"]);

/** Whether a codec name names a codec the browser can play as it is. */
function isCopyableVideo(format: MediaFormat): boolean {
  const codec = (format.vcodec ?? "").trim().toLowerCase();
  if (!codec || codec === "none" || codec === "unknown") return false;
  return COPYABLE_VIDEO_CODECS.has(codec.split(".", 1)[0]);
}

/** Whether a source address is a single progressive file rather than HLS. */
function isProgressive(format: MediaFormat): boolean {
  const protocol = (format.protocol ?? "").trim().toLowerCase();
  return protocol !== "m3u8_native" && protocol !== "m3u8";
}

export interface DefaultPlaybackOptions {
  /** The greatest height to prefer. Zero means that there is no height cap. */
  maxHeight?: number;
  /** The greatest frame rate to prefer. Null means that there is no cap. */
  maxFps?: number | null;
  /**
   * Whether a stream that needs no video re-encode is preferred.
   *
   * This is the phone behaviour.  A copy costs far less battery and starts
   * playing sooner than a 4K stream that FFmpeg has to decode and encode.
   */
  preferCopyable?: boolean;
}

/**
 * Choose the format the player starts with.
 *
 * The cap is an upper bound, not an exact request.  When the source has no
 * stream inside it, the best available stream is used rather than refusing to
 * play.  The frame-rate cap is applied first on a phone: a 30-frame stream is
 * preferable to a 60-frame one even when the latter has a lower resolution.
 */
export function selectDefaultVideoFormat(
  formats: MediaFormat[],
  options: DefaultPlaybackOptions = {},
): string {
  const videos = formats.filter(
    (format) =>
      (format.kind === "VIDEO" || format.kind === "VIDEO_ONLY") && !format.has_drm,
  );
  if (!videos.length) return "";

  const maxHeight = Math.max(0, options.maxHeight ?? 0);
  const withinHeight =
    maxHeight > 0
      ? videos.filter((format) => (format.height ?? 0) <= maxHeight)
      : videos;
  const bounded = withinHeight.length > 0 ? withinHeight : videos;

  const maxFps = options.maxFps;
  const withinFrameRate =
    maxFps !== null && maxFps !== undefined
      ? bounded.filter(
          (format) => format.fps === null || format.fps === undefined || format.fps <= maxFps,
        )
      : bounded;

  let pool = withinFrameRate.length > 0 ? withinFrameRate : bounded;
  if (options.preferCopyable) {
    // A copy at 60 frames is still cheaper than a re-encode at 30 frames.
    // Prefer a 30-frame copy when the source has one, then any other copy,
    // and only then a stream that has to be re-encoded.
    const copyable = bounded.filter(isCopyableVideo);
    const copyableWithinFrameRate = copyable.filter(
      (format) =>
        maxFps === null ||
        maxFps === undefined ||
        format.fps === null ||
        format.fps === undefined ||
        format.fps <= maxFps,
    );
    if (copyableWithinFrameRate.length > 0) {
      pool = copyableWithinFrameRate;
    } else if (copyable.length > 0) {
      pool = copyable;
    }
  }

  const byHeight = (a: MediaFormat, b: MediaFormat) => (b.height ?? 0) - (a.height ?? 0);
  const combined = pool.filter((format) => format.kind === "VIDEO").sort(byHeight);
  const separate = pool.filter((format) => format.kind === "VIDEO_ONLY").sort(byHeight);

  if (!options.preferCopyable) {
    // The desktop behaviour is unchanged: a combined stream starts at once,
    // so it wins when the source offers one.
    return (combined[0] ?? separate[0])?.format_id ?? "";
  }

  const phonePreference = (format: MediaFormat) => ({
    copyable: isCopyableVideo(format) ? 1 : 0,
    height: format.height ?? 0,
    progressive: isProgressive(format) ? 1 : 0,
    combined: format.kind === "VIDEO" ? 1 : 0,
  });

  const best = [...pool].sort((a, b) => {
    const left = phonePreference(a);
    const right = phonePreference(b);
    return (
      right.copyable - left.copyable ||
      right.height - left.height ||
      right.progressive - left.progressive ||
      right.combined - left.combined
    );
  })[0];

  return best?.format_id ?? "";
}
