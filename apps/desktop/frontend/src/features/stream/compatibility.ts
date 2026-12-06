/**
 * Choosing a playback path that the current WebView can actually execute.
 *
 * The modern interface is compiled for Chromium 111 and newer.  Android's
 * WebView is updated independently of the operating system, so the engine
 * version in its user agent is the reliable signal.  An older WebView gets
 * a progressive H.264/AAC file from the engine instead of a fragmented MP4
 * feed, which those releases cannot play reliably.
 */

/**
 * The first Chromium release that can execute every modern CSS feature.
 *
 * Chromium 111 is the first release with `color-mix()`.  The interface also
 * uses dynamic viewport units and container queries, so selecting the modern
 * bundle for Chromium 107-110 produced a partly malformed layout.
 */
export const MODERN_CHROMIUM_MAJOR = 111;

/**
 * The practical video ceiling used when an Android phone starts playback.
 *
 * The source may offer 4K, but decoding and re-encoding it on a phone takes
 * long enough that the player appears to be stuck.  A 720p stream is a
 * sensible first choice; the quality list still lets the user choose more.
 */
export const ANDROID_DEFAULT_MAX_HEIGHT = 720;

/** The frame rate used by the first stream on an Android phone. */
export const ANDROID_DEFAULT_MAX_FPS = 30;

/** Return the Chromium major version named by a user agent. */
export function chromiumMajor(userAgent: string | null | undefined): number | null {
  if (!userAgent) return null;

  // Some WebViews and embedded browsers name more than one Chromium-family
  // token.  The oldest one is the useful signal: it is the engine whose
  // syntax and media features actually have to work.
  const pattern = /\b(?:Chrome|Chromium)\/(\d+)\b/gi;
  let lowest: number | null = null;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(userAgent)) !== null) {
    const major = Number.parseInt(match[1], 10);
    if (Number.isFinite(major) && (lowest === null || major < lowest)) {
      lowest = major;
    }
  }
  return lowest;
}

/**
 * Whether this WebView needs the conservative playback path.
 *
 * The rule is deliberately Android-only.  A desktop browser uses the normal
 * playback path even when its Chromium version is old, while an Android
 * WebView whose version cannot be identified is treated as old because OEM
 * engines commonly omit the token and fail to parse the modern interface.
 */
export function requiresLegacyPlayback(userAgent?: string | null): boolean {
  const agent =
    userAgent ?? (typeof navigator === "undefined" ? null : navigator.userAgent);
  if (!agent || !/\bAndroid\b/i.test(agent)) return false;
  const major = chromiumMajor(agent);
  return major === null || major < MODERN_CHROMIUM_MAJOR;
}

/**
 * Whether the application is running inside Android's WebView.
 *
 * The user agent is the stable signal here: an Android tablet in a wide
 * window is still a mobile device, while a narrow desktop window is not.
 */
export function isAndroidPlayback(userAgent?: string | null): boolean {
  const agent =
    userAgent ?? (typeof navigator === "undefined" ? "" : navigator.userAgent);
  return /\bAndroid\b/i.test(agent);
}
