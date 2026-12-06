import { describe, expect, it } from "vitest";

import { clickTrack, sine } from "./testing/signals";
import { analyseTrack, buildPeaks, chordPlayingAt, noteAt } from "./analysis";

/** A recording that behaves like an audio buffer. */
function recording(samples: Float32Array, sampleRate = 44100) {
  return {
    sampleRate,
    numberOfChannels: 1,
    length: samples.length,
    getChannelData: () => samples,
  };
}

describe("the analysis of a recording", () => {
  it("knows how long the recording is", () => {
    const analysis = analyseTrack(recording(sine(440, 1.5, 44100, 0.5)));
    expect(analysis.duration).toBeCloseTo(1.5, 2);
  });

  it("reads the tempo of a click track", () => {
    const analysis = analyseTrack(recording(clickTrack(120, 6, 44100)));
    expect(analysis.bpm).toBeGreaterThan(105);
    expect(analysis.bpm).toBeLessThan(135);
    expect(analysis.beats.length).toBeGreaterThan(4);
  });

  it("finds the key of a recording", () => {
    const analysis = analyseTrack(recording(sine(261.63, 2, 44100, 0.5)));
    expect(analysis.key).not.toBeNull();
  });

  it("draws the shape of the recording", () => {
    const peaks = buildPeaks([sine(440, 1, 44100, 0.5)], 20);
    expect(peaks.length).toBe(20);
    expect(Math.max(...peaks)).toBeCloseTo(1, 3);
  });
});

describe("what is playing at a moment", () => {
  it("says which note is sung", () => {
    const notes = [
      { time: 0, pitch: { frequency: 440, midi: 69, note: "A4", cents: 0, clarity: 0.9 } },
      { time: 2, pitch: { frequency: 493.88, midi: 71, note: "B4", cents: 0, clarity: 0.9 } },
    ];
    expect(noteAt(notes, 1)?.pitch.note).toBe("A4");
    expect(noteAt(notes, 3)?.pitch.note).toBe("B4");
    expect(noteAt(notes, -1)).toBeNull();
  });

  it("says which chord is played", () => {
    const chords = [
      { time: 0, chord: "C", notes: ["C"], confidence: 0.8 },
      { time: 4, chord: "G", notes: ["G"], confidence: 0.8 },
    ];
    expect(chordPlayingAt(chords, 2)?.chord).toBe("C");
    expect(chordPlayingAt(chords, 6)?.chord).toBe("G");
  });
});
