import { describe, expect, it } from "vitest";

import {
  estimateSize,
  formatBitrate,
  formatBytes,
  formatDuration,
  formatEta,
  formatRelativeTime,
  formatSpeed,
  processingModeLabel,
  truncate,
} from "@/lib/format";

describe("formatBytes", () => {
  it("formats binary units", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(1024 * 1024)).toBe("1.0 MB");
    expect(formatBytes(1024 * 1024 * 1024)).toBe("1.0 GB");
  });

  it("returns a dash for missing values", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(undefined)).toBe("—");
  });
});

describe("formatDuration", () => {
  it("formats minutes and seconds", () => {
    expect(formatDuration(0)).toBe("0:00");
    expect(formatDuration(59)).toBe("0:59");
    expect(formatDuration(61)).toBe("1:01");
    expect(formatDuration(599)).toBe("9:59");
  });

  it("includes hours when present", () => {
    expect(formatDuration(3661)).toBe("1:01:01");
  });

  it("returns a dash for missing or negative values", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(-1)).toBe("—");
  });
});

describe("formatSpeed", () => {
  it("formats a transfer rate", () => {
    expect(formatSpeed(1024 * 1024)).toBe("1.0 MB/s");
  });

  it("returns a dash when the speed is unknown", () => {
    expect(formatSpeed(null)).toBe("—");
    expect(formatSpeed(0)).toBe("—");
  });
});

describe("formatEta", () => {
  it("shows a calculation message while the speed is unknown", () => {
    expect(formatEta(null)).toBe("Calculating");
    expect(formatEta(-1)).toBe("Calculating");
  });

  it("formats seconds, minutes and hours", () => {
    expect(formatEta(30)).toBe("30s");
    expect(formatEta(90)).toBe("1m 30s");
    expect(formatEta(7200)).toBe("2h 0m");
  });
});

describe("formatBitrate", () => {
  it("switches to Mbps above one million", () => {
    expect(formatBitrate(500_000)).toBe("500 kbps");
    expect(formatBitrate(2_500_000)).toBe("2.5 Mbps");
  });
});

describe("estimateSize", () => {
  it("estimates from a bitrate and duration", () => {
    // 1 Mbps for 10 seconds is roughly 1.25 MB.
    expect(estimateSize(1_000_000, 10)).toBe("1.2 MB");
  });

  it("refuses to guess without both values", () => {
    expect(estimateSize(null, 10)).toBe("Size unavailable");
    expect(estimateSize(1_000_000, null)).toBe("Size unavailable");
  });
});

describe("truncate", () => {
  it("leaves short strings alone", () => {
    expect(truncate("short", 10)).toBe("short");
  });

  it("adds an ellipsis without exceeding the limit", () => {
    const result = truncate("a much longer string", 10);
    expect(result).toBe("a much lo…");
    // The ellipsis counts towards the limit.
    expect(result.length).toBe(10);
  });
});

describe("processingModeLabel", () => {
  it("uses human-readable labels", () => {
    expect(processingModeLabel("DIRECT")).toBe("Direct download");
    expect(processingModeLabel("MERGE")).toBe("Merge streams");
    expect(processingModeLabel("TRANSCODE")).toBe("Transcode");
  });

  it("falls back to the raw value", () => {
    expect(processingModeLabel("SOMETHING_NEW")).toBe("SOMETHING_NEW");
  });
});

describe("formatRelativeTime", () => {
  it("describes recent timestamps", () => {
    const now = Date.now() / 1000;
    expect(formatRelativeTime(now)).toBe("just now");
    expect(formatRelativeTime(now - 120)).toContain("ago");
  });

  it("returns a dash for missing values", () => {
    expect(formatRelativeTime(null)).toBe("—");
  });
});
