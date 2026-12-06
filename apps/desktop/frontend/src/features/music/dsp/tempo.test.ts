import { describe, expect, it } from "vitest";

import { clickTrack } from "../testing/signals";
import { analyseTempo, buildBeatGrid, detectOnsets, estimateBpm } from "./tempo";

describe("the onsets", () => {
  it("finds the moments a click track strikes", () => {
    const samples = clickTrack(120, 4, 44100);
    const { onsets } = detectOnsets(samples, 44100);
    expect(onsets.length).toBeGreaterThan(4);
    // The first click is at the beginning, and the next ones are half a
    // second later.
    expect(onsets[0]).toBeLessThan(0.2);
    expect(onsets[1]).toBeCloseTo(0.5, 1);
  });
});

describe("the tempo", () => {
  it("reads the tempo of a click track", () => {
    const samples = clickTrack(120, 6, 44100);
    const { envelope, envelopeRate } = detectOnsets(samples, 44100);
    const bpm = estimateBpm(envelope, envelopeRate);
    expect(bpm).toBeGreaterThan(110);
    expect(bpm).toBeLessThan(130);
  });

  it("reads the tempo of a slower click track", () => {
    const samples = clickTrack(90, 6, 44100);
    const { envelope, envelopeRate } = detectOnsets(samples, 44100);
    const bpm = estimateBpm(envelope, envelopeRate);
    expect(bpm).toBeGreaterThan(82);
    expect(bpm).toBeLessThan(98);
  });

  it("lays a beat grid over a recording", () => {
    const beats = buildBeatGrid(120, [0], 4);
    expect(beats[0]).toBe(0);
    expect(beats.length).toBeGreaterThan(6);
    expect(beats[1]).toBeCloseTo(0.5, 5);
  });

  it("gives the tempo and the beats together", () => {
    const samples = clickTrack(120, 4, 44100);
    const analysis = analyseTempo(samples, 44100, 4);
    expect(analysis.bpm).toBeGreaterThan(110);
    expect(analysis.beats.length).toBeGreaterThan(4);
  });
});
