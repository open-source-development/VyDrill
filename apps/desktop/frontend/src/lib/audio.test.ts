import { describe, expect, it } from "vitest";

import {
  bitrateAdvice,
  bitrateLabel,
  buildBitrateOptions,
  roundBitrate,
} from "@/lib/audio";

describe("roundBitrate", () => {
  it("rounds a source rate to whole kilobits", () => {
    // A 130 kbps track really measures 129.796 kbps.
    expect(roundBitrate(129.796)).toBe(130);
  });

  it("returns nothing when there is no rate", () => {
    expect(roundBitrate(null)).toBeNull();
    expect(roundBitrate(undefined)).toBeNull();
    expect(roundBitrate(0)).toBeNull();
    expect(roundBitrate(-5)).toBeNull();
  });
});

describe("buildBitrateOptions", () => {
  it("offers the ladder the build can deliver", () => {
    const options = buildBitrateOptions(["128", "256", "320"], 130);
    expect(options.map((option) => option.rate)).toEqual(["128", "130", "256", "320"]);
  });

  it("includes the source's own rate even when it is not on the ladder", () => {
    const options = buildBitrateOptions(["128", "256"], 387);
    expect(options.map((option) => option.rate)).toContain("387");
  });

  it("marks the rate the source itself carries", () => {
    const options = buildBitrateOptions(["128", "256"], 130);
    const source = options.find((option) => option.rate === "130");
    expect(source?.source).toBe(true);
    expect(source?.enhanced).toBe(false);
  });

  it("marks a rate above the source as an enhancement", () => {
    const options = buildBitrateOptions(["128", "256", "640"], 130);
    const higher = options.find((option) => option.rate === "640");
    expect(higher?.enhanced).toBe(true);
    expect(higher?.source).toBe(false);
  });

  it("does not call a lower rate an enhancement", () => {
    const options = buildBitrateOptions(["128"], 320);
    expect(options[0].enhanced).toBe(false);
    expect(options[0].source).toBe(false);
  });

  it("works without a known source rate", () => {
    const options = buildBitrateOptions(["128", "256"], null);
    expect(options.map((option) => option.rate)).toEqual(["128", "256"]);
    expect(options.every((option) => !option.enhanced && !option.source)).toBe(true);
  });

  it("keeps the list in ascending order", () => {
    const options = buildBitrateOptions(["320", "128", "256"], 130);
    const rates = options.map((option) => Number(option.rate));
    expect([...rates].sort((a, b) => a - b)).toEqual(rates);
  });
});

describe("bitrateLabel", () => {
  it("says where an enhanced rate comes from", () => {
    const options = buildBitrateOptions(["320"], 130);
    const enhanced = options.find((option) => option.enhanced);
    expect(enhanced).toBeDefined();
    expect(bitrateLabel(enhanced!)).toContain("enhanced");
    expect(bitrateLabel(enhanced!)).toContain("re-encoded");
  });

  it("says when a rate is the source's own", () => {
    const options = buildBitrateOptions(["320"], 130);
    const source = options.find((option) => option.source);
    expect(bitrateLabel(source!)).toContain("source");
  });
});

describe("bitrateAdvice", () => {
  it("tells the truth about a lossless format", () => {
    const options = buildBitrateOptions([], 130);
    const advice = bitrateAdvice(options, 130, true);
    expect(advice).toContain("Lossless");
    expect(advice).toContain("every bit");
  });

  it("says that a higher lossy rate does not restore detail", () => {
    const options = buildBitrateOptions(["320", "640"], 130);
    const advice = bitrateAdvice(options, 130, false);
    expect(advice).toContain("130");
    expect(advice).toContain("re-encoding");
    expect(advice).toContain("cannot restore");
    expect(advice).toContain("FLAC");
  });

  it("says so when there is nothing above the source", () => {
    const options = buildBitrateOptions(["64", "128"], 320);
    const advice = bitrateAdvice(options, 320, false);
    expect(advice).toContain("320");
    expect(advice).not.toContain("FLAC");
  });
});
