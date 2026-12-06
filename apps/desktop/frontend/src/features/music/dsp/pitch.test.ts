import { describe, expect, it } from "vitest";

import { sine } from "../testing/signals";
import {
  centsFromMidi,
  detectPitch,
  detectPitchSpectral,
  detectPitchTrackSpectral,
  frequencyToMidi,
  midiToFrequency,
  midiToNoteName,
} from "./pitch";

describe("the notes", () => {
  it("counts the MIDI number of a frequency", () => {
    expect(frequencyToMidi(440)).toBeCloseTo(69, 6);
    expect(frequencyToMidi(261.63)).toBeCloseTo(60, 1);
  });

  it("counts the frequency of a MIDI number", () => {
    expect(midiToFrequency(69)).toBeCloseTo(440, 6);
    expect(midiToFrequency(81)).toBeCloseTo(880, 6);
  });

  it("writes the name of a MIDI number", () => {
    expect(midiToNoteName(69)).toBe("A4");
    expect(midiToNoteName(60)).toBe("C4");
    expect(midiToNoteName(61)).toBe("C#4");
  });

  it("counts how far a note is from the note beside it", () => {
    expect(centsFromMidi(69)).toBeCloseTo(0, 6);
    expect(centsFromMidi(69.5)).toBeCloseTo(50, 6);
    expect(centsFromMidi(69.02)).toBeCloseTo(2, 6);
    expect(centsFromMidi(68.98)).toBeCloseTo(-2, 6);
  });
});

describe("the careful detector", () => {
  it("finds the note of a sine wave", () => {
    const frame = sine(220, 0.2, 44100, 0.5);
    const pitch = detectPitch(frame, 44100);
    expect(pitch).not.toBeNull();
    expect(pitch?.frequency).toBeCloseTo(220, 0);
    expect(pitch?.note).toBe("A3");
    expect(pitch?.clarity).toBeGreaterThan(0.5);
  });

  it("says nothing when there is no sound", () => {
    const silence = new Float32Array(4096);
    expect(detectPitch(silence, 44100)).toBeNull();
  });
});

describe("the quick detector", () => {
  it("finds the note of a sine wave", () => {
    const frame = sine(330, 0.2, 44100, 0.5);
    const pitch = detectPitchSpectral(frame, 44100);
    expect(pitch).not.toBeNull();
    expect(pitch?.frequency).toBeCloseTo(330, 0);
    expect(pitch?.note).toBe("E4");
  });

  it("finds the note of a chord's root", () => {
    const frame = sine(196, 0.2, 44100, 0.5);
    const pitch = detectPitchSpectral(frame, 44100);
    expect(pitch?.note).toBe("G3");
  });

  it("reads a melody out of a recording", () => {
    const samples = sine(440, 0.5, 44100, 0.5);
    const track = detectPitchTrackSpectral(samples, 44100, 2048, 1024, 0.2);
    expect(track.length).toBeGreaterThan(3);
    expect(track[0]?.pitch.note).toBe("A4");
  });
});
