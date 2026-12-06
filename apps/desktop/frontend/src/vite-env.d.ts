/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * Which application this bundle is.
   *
   * ``youtube`` builds the YouTube-only player; anything else builds the
   * full application.
   */
  readonly VITE_APP_MODE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare module "abort-controller/dist/abort-controller.mjs" {
  /** The minimal AbortSignal surface used by the Fetch polyfill. */
  export class AbortSignal {
    readonly aborted: boolean;
  }

  /** The minimal AbortController surface used by the Fetch polyfill. */
  export class AbortController {
    readonly signal: AbortSignal;
    abort(): void;
  }

  export default AbortController;
}

/**
 * WebKit's older Picture-in-Picture API.
 *
 * WebKitGTK and WKWebView did not implement the standard Picture-in-Picture
 * API for a long time. They expose the same feature through presentation
 * modes on the video element instead, so VyDrill uses it as a fallback.
 */
type WebkitPresentationMode = "inline" | "fullscreen" | "picture-in-picture";

interface HTMLVideoElement {
  /** The presentation mode currently used by WebKit. */
  webkitPresentationMode?: WebkitPresentationMode;
  /** Whether WebKit can use the requested presentation mode. */
  webkitSupportsPresentationMode?: (mode: WebkitPresentationMode) => boolean;
  /** Switch WebKit to the requested presentation mode. */
  webkitSetPresentationMode?: (mode: WebkitPresentationMode) => void;
}
