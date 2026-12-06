import { describe, expect, it, vi } from "vitest";

import {
  ANDROID_DEFAULT_MAX_FPS,
  ANDROID_DEFAULT_MAX_HEIGHT,
  MODERN_CHROMIUM_MAJOR,
  chromiumMajor,
  isAndroidPlayback,
  requiresLegacyPlayback,
} from "@/features/stream/compatibility";

describe("the WebView compatibility path", () => {
  it("recognises the Chromium version in an Android user agent", () => {
    expect(
      chromiumMajor(
        "Mozilla/5.0 (Linux; Android 5.0.2) AppleWebKit/537.36 Chrome/37.0.0.0 Mobile Safari/537.36",
      ),
    ).toBe(37);
  });

  it("recognises Chromium as well as Chrome", () => {
    expect(
      chromiumMajor(
        "Mozilla/5.0 (Linux; Android 5.0.2) AppleWebKit/537.36 Chromium/37.0.0.0 Mobile Safari/537.36",
      ),
    ).toBe(37);
  });

  it("keeps a current Chromium release on the modern path", () => {
    const major = MODERN_CHROMIUM_MAJOR;
    expect(major).toBe(111);
    expect(
      chromiumMajor(
        `Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/${major}.0.0.0 Mobile Safari/537.36`,
      ),
    ).toBe(major);
  });

  it("keeps Chromium 107 on the compatibility playback path", () => {
    const userAgent =
      "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/107.0.0.0 Mobile Safari/537.36";
    const userAgentSpy = vi
      .spyOn(navigator, "userAgent", "get")
      .mockReturnValue(userAgent);

    try {
      expect(requiresLegacyPlayback()).toBe(true);
    } finally {
      userAgentSpy.mockRestore();
    }
  });

  it("treats an Android WebView without a version as legacy", () => {
    const userAgent =
      "Mozilla/5.0 (Linux; Android 15; Mobile) AppleWebKit/537.36";

    expect(requiresLegacyPlayback(userAgent)).toBe(true);
  });

  it("does not mistake a desktop browser for the legacy player", () => {
    const userAgent =
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/90.0.0.0 Safari/537.36";

    expect(requiresLegacyPlayback(userAgent)).toBe(false);
  });

  it("uses the oldest Chromium token named by an Android WebView", () => {
    const userAgent =
      "Mozilla/5.0 (Linux; Android 15; Mobile) AppleWebKit/537.36 Chrome/137.0.0.0 Chromium/107.0.0.0";

    expect(chromiumMajor(userAgent)).toBe(107);
    expect(requiresLegacyPlayback(userAgent)).toBe(true);
  });

  it("recognises an Android WebView from its user agent", () => {
    expect(
      isAndroidPlayback(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      ),
    ).toBe(true);
    expect(
      isAndroidPlayback(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/137.0.0.0 Safari/537.36",
      ),
    ).toBe(false);
  });

  it("pins a practical phone quality and frame rate", () => {
    expect(ANDROID_DEFAULT_MAX_HEIGHT).toBe(720);
    expect(ANDROID_DEFAULT_MAX_FPS).toBe(30);
  });
});
