import { describe, expect, it } from "vitest";

import { selectDefaultVideoFormat } from "@/features/stream/playbackDefaults";
import type { MediaFormat, MediaKind } from "@/types";

function format(
  formatId: string,
  options: {
    kind?: MediaKind;
    height?: number;
    fps?: number | null;
    vcodec?: string;
    protocol?: string;
    hasDrm?: boolean;
  } = {},
): MediaFormat {
  const kind = options.kind ?? "VIDEO_ONLY";
  return {
    format_id: formatId,
    kind,
    container: "mp4",
    ext: "mp4",
    url: `https://example.test/${formatId}.mp4`,
    width: options.height ? options.height * 16 : null,
    height: options.height ?? null,
    fps: options.fps ?? null,
    vcodec: options.vcodec ?? "avc1.4D401F",
    acodec: kind === "VIDEO" ? "mp4a.40.2" : "none",
    abr: null,
    vbr: null,
    tbr: null,
    asr: null,
    language: null,
    filesize: null,
    filesize_approx: null,
    protocol: options.protocol ?? "https",
    format_note: null,
    has_drm: options.hasDrm ?? false,
    quality_label: options.height ? `${options.height}p` : "video",
    resolution: null,
    extra: {},
  };
}

describe("the first playback format", () => {
  it("keeps the desktop preference for a combined stream", () => {
    const formats = [
      format("combined", { kind: "VIDEO", height: 360, fps: 30 }),
      format("separate", { height: 1080, fps: 60 }),
    ];

    expect(selectDefaultVideoFormat(formats)).toBe("combined");
  });

  it("keeps a phone away from 4K and 60 frames by default", () => {
    const formats = [
      format("2160-h264", { height: 2160, fps: 60, vcodec: "avc1.640033" }),
      format("720-vp9", { height: 720, fps: 60, vcodec: "vp09.00.40.08" }),
      format("480-h264", { height: 480, fps: 30 }),
      format("360-h264", { height: 360, fps: 30 }),
    ];

    expect(
      selectDefaultVideoFormat(formats, {
        maxHeight: 720,
        maxFps: 30,
        preferCopyable: true,
      }),
    ).toBe("480-h264");
  });

  it("prefers a progressive copy over an HLS stream of the same quality", () => {
    const formats = [
      format("hls", {
        height: 720,
        fps: 30,
        protocol: "m3u8_native",
      }),
      format("progressive", { height: 720, fps: 30, protocol: "https" }),
    ];

    expect(
      selectDefaultVideoFormat(formats, {
        maxHeight: 720,
        maxFps: 30,
        preferCopyable: true,
      }),
    ).toBe("progressive");
  });

  it("never chooses a protected stream", () => {
    const formats = [
      format("protected", { height: 1080, fps: 60, hasDrm: true }),
      format("open", { height: 360, fps: 30 }),
    ];

    expect(
      selectDefaultVideoFormat(formats, {
        maxHeight: 720,
        maxFps: 30,
        preferCopyable: true,
      }),
    ).toBe("open");
  });

  it("uses a 60-frame copy rather than a lower-quality re-encode when needed", () => {
    const formats = [
      format("720-h264", { height: 720, fps: 60 }),
      format("360-vp9", { height: 360, fps: 30, vcodec: "vp09.00.21.08" }),
    ];

    expect(
      selectDefaultVideoFormat(formats, {
        maxHeight: 720,
        maxFps: 30,
        preferCopyable: true,
      }),
    ).toBe("720-h264");
  });
});
