import { describe, expect, it } from "vitest";

import { sine, strongestFrequency } from "../testing/signals";
import { pitchShift, resample, timeStretch, toMono, transpose } from "./timeStretch";

describe("playing a recording at another speed", () => {
  it("makes the recording shorter when it is played faster", () => {
    const samples = sine(440, 1, 44100, 0.5);
    const faster = resample(samples, 2);
    expect(faster.length).toBeCloseTo(samples.length / 2, -1);
  });

  it("makes the recording longer when it is played slower", () => {
    const samples = sine(440, 1, 44100, 0.5);
    const slower = resample(samples, 0.5);
    expect(slower.length).toBeCloseTo(samples.length * 2, -1);
  });

  it("leaves the recording alone when the speed is the same", () => {
    const samples = sine(440, 0.2, 44100, 0.5);
    const same = resample(samples, 1);
    expect(same.length).toBe(samples.length);
    expect(same[10]).toBeCloseTo(samples[10] ?? 0, 6);
  });
});

describe("stretching a recording", () => {
  it("makes the recording shorter without changing its pitch", () => {
    const samples = sine(440, 2, 44100, 0.5);
    const stretched = timeStretch(samples, 1.5);
    // The result is two thirds as long, give or take the overlap.
    expect(stretched.length).toBeLessThan(samples.length * 0.8);
    expect(stretched.length).toBeGreaterThan(samples.length * 0.55);
    expect(strongestFrequency(stretched, 44100)).toBeCloseTo(440, -1);
  });

  it("makes the recording longer without changing its pitch", () => {
    const samples = sine(440, 1, 44100, 0.5);
    const stretched = timeStretch(samples, 0.5);
    expect(stretched.length).toBeGreaterThan(samples.length * 1.8);
    expect(strongestFrequency(stretched, 44100)).toBeCloseTo(440, -1);
  });

  it("leaves the recording alone when the tempo is the same", () => {
    const samples = sine(440, 0.2, 44100, 0.5);
    const same = timeStretch(samples, 1);
    expect(same.length).toBe(samples.length);
  });
});

describe("transposing a recording", () => {
  it("moves the note up an octave", () => {
    const samples = sine(220, 2, 44100, 0.5);
    const shifted = pitchShift(samples, 12);
    expect(strongestFrequency(shifted, 44100)).toBeCloseTo(440, -1);
  });

  it("moves the note down an octave", () => {
    const samples = sine(440, 2, 44100, 0.5);
    const shifted = pitchShift(samples, -12);
    expect(strongestFrequency(shifted, 44100)).toBeCloseTo(220, -1);
  });

  it("keeps the length of the recording", () => {
    const samples = sine(220, 2, 44100, 0.5);
    const shifted = pitchShift(samples, 5);
    const ratio = shifted.length / samples.length;
    expect(ratio).toBeGreaterThan(0.85);
    expect(ratio).toBeLessThan(1.2);
  });

  it("changes the tempo and the pitch together", () => {
    const samples = sine(220, 2, 44100, 0.5);
    const changed = transpose(samples, 12, 1.5);
    expect(changed.length).toBeLessThan(samples.length * 0.8);
    expect(strongestFrequency(changed, 44100)).toBeCloseTo(440, -1);
  });
});

describe("the channels", () => {
  it("averages two channels into one", () => {
    const left = new Float32Array([1, 1, 1]);
    const right = new Float32Array([0, 0, 0]);
    const mono = toMono([left, right]);
    expect(mono[0]).toBeCloseTo(0.5, 6);
  });
});
