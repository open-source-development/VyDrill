/**
 * Which build of the interface this is.
 *
 * VyDrill ships two applications from the same code: the full application,
 * which handles every source the engine knows, and the YouTube player, a
 * smaller application that does one thing — play YouTube videos, with the
 * music mode, the picture-in-picture window, the background playback, the
 * quality list and the enhanced sound of the full application.
 *
 * The difference is decided at build time, so the YouTube application does
 * not carry the code of the other sources and cannot be pointed at them.
 */

/** The applications this interface can be built as. */
export type AppMode = "full" | "youtube";

/** The mode this bundle was built for. */
export const APP_MODE: AppMode =
  import.meta.env.VITE_APP_MODE === "youtube" ? "youtube" : "full";

/** Whether this is the YouTube-only application. */
export const IS_YOUTUBE_APP = APP_MODE === "youtube";

/** The name the application carries in its own interface. */
export const APP_TITLE = IS_YOUTUBE_APP ? "VyDrill YouTube" : "VyDrill";

/** A short description of what this application does. */
export const APP_TAGLINE = IS_YOUTUBE_APP
  ? "YouTube without adverts"
  : "From Stream to Storage";
