/**
 * The options the Stream screen offers.
 *
 * They live apart from the player component so that the file only exports
 * components — which keeps the fast refresh of the development server
 * working.
 */

/**
 * The playback speeds the player offers.
 *
 * The range reaches from half speed to ten times: half speed is how a
 * language lesson or a guitar solo is learned, and double the usual
 * speed is how a long video is skimmed.  The player writes the speed on
 * the media element, so every value in the list is one the browser can
 * play without re-encoding anything.
 */
export const PLAYBACK_RATES = [
  0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5, 6, 8, 10,
];

/** How the player carries a seek out. */
export type SeekMode = "native" | "session";

/** A short description of how a delivery mode reaches the player. */
export function deliveryLabel(mode: string, audioOnly = false): string {
  if (audioOnly) {
    switch (mode) {
      case "proxy":
        return "Audio track streamed straight from the source — no video data is downloaded";
      case "live":
        return "Audio track carried live as the data arrives — no video data is downloaded";
      default:
        return "Audio track served from the prepared copy in the cache";
    }
  }

  switch (mode) {
    case "proxy":
      return "Streamed straight from the source";
    case "live":
      return "Joined live as the data arrives — seeking opens the stream at the new position";
    default:
      return "Served from the merged copy in the cache";
  }
}
