import { afterEach, describe, expect, it, vi } from "vitest";

import type { MediaFormat } from "@/types";

/** Build the smallest media format the quality name can be read from. */
function format(height: number | null, fps: number | null): MediaFormat {
  return {
    format_id: "22",
    kind: "VIDEO",
    container: "mp4",
    ext: "mp4",
    url: "https://example.test/22.mp4",
    width: height === null ? null : height * 2,
    height,
    fps,
    vcodec: "avc1.4D401F",
    acodec: "mp4a.40.2",
    abr: null,
    vbr: null,
    tbr: null,
    asr: null,
    language: null,
    filesize: null,
    filesize_approx: null,
    protocol: "https",
    format_note: null,
    has_drm: false,
    quality_label: `${height ?? 0}p`,
    resolution: null,
    extra: {},
  };
}

describe("the YouTube quality ladder", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("names the qualities the way YouTube does", async () => {
    vi.stubEnv("VITE_APP_MODE", "youtube");
    vi.resetModules();
    const { qualityLabel } = await import("./Stream");

    expect(qualityLabel(format(144, 24))).toBe("144p");
    expect(qualityLabel(format(240, 24))).toBe("240p");
    expect(qualityLabel(format(360, 30))).toBe("360p");
    expect(qualityLabel(format(720, 30))).toBe("720p");
    expect(qualityLabel(format(1080, 30))).toBe("1080p");
    expect(qualityLabel(format(1440, 30))).toBe("2K");
    expect(qualityLabel(format(2160, 30))).toBe("4K");
  });

  it("shows the frame rate of the high-speed qualities", async () => {
    vi.stubEnv("VITE_APP_MODE", "youtube");
    vi.resetModules();
    const { qualityLabel } = await import("./Stream");

    expect(qualityLabel(format(1080, 60))).toBe("1080p60");
    expect(qualityLabel(format(2160, 60))).toBe("4K60");
  });

  it("offers every rung of the ladder from the best downwards", async () => {
    vi.stubEnv("VITE_APP_MODE", "youtube");
    vi.resetModules();
    const { YOUTUBE_QUALITY_CHOICES } = await import("./Stream");

    expect(YOUTUBE_QUALITY_CHOICES.map((choice) => choice.value)).toEqual([
      0, 2160, 1440, 1080, 720, 480, 360, 240, 144,
    ]);
  });

  it("keeps the engine's own names in the full application", async () => {
    vi.resetModules();
    const { qualityLabel } = await import("./Stream");

    expect(qualityLabel(format(1440, 30))).toBe("1440p");
  });
});
