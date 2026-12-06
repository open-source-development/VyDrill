import { describe, expect, it } from "vitest";

import { chord, sine } from "../testing/signals";
import {
  averageChroma,
  CHROMA_CLASSES,
  chordAt,
  computeChroma,
  estimateChords,
  estimateKey,
} from "./chroma";

describe("the chroma", () => {
  it("puts the energy of a note on its pitch class", () => {
    // A4 is the ninth pitch class: C, C#, D, D#, E, F, F#, G, G#, A.
    const samples = sine(440, 1, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const average = averageChroma(chroma);
    const strongest = CHROMA_CLASSES.findIndex((name) => name === "A");
    let best = 0;
    for (let index = 1; index < 12; index += 1) {
      if ((average[index] ?? 0) > (average[best] ?? 0)) best = index;
    }
    expect(best).toBe(strongest);
  });

  it("keeps the twelve pitch classes apart", () => {
    const samples = chord([261.63, 329.63, 392.0], 1, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const average = averageChroma(chroma);
    const energy = (name: string) => {
      const index = CHROMA_CLASSES.findIndex((entry) => entry === name);
      return index < 0 ? 0 : average[index] ?? 0;
    };
    expect(energy("C")).toBeGreaterThan(energy("C#"));
    expect(energy("E")).toBeGreaterThan(energy("F"));
    expect(energy("G")).toBeGreaterThan(energy("G#"));
  });
});

describe("the key", () => {
  it("finds the key of a major chord", () => {
    const samples = chord([261.63, 329.63, 392.0], 2, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const key = estimateKey(chroma);
    expect(key).not.toBeNull();
    expect(key?.tonic).toBe("C");
    expect(key?.scale).toBe("major");
  });

  it("finds the key of a minor chord", () => {
    const samples = chord([261.63, 311.13, 392.0], 2, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const key = estimateKey(chroma);
    expect(key?.tonic).toBe("C");
    expect(key?.scale).toBe("minor");
  });

  it("offers the other keys that fit", () => {
    const samples = chord([261.63, 329.63, 392.0], 2, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const key = estimateKey(chroma);
    expect(key?.alternatives.length).toBeGreaterThan(0);
  });
});

describe("the chords", () => {
  it("reads a chord out of a recording", () => {
    const samples = chord([261.63, 329.63, 392.0], 2, 44100, 0.5);
    const chroma = computeChroma(samples, 44100);
    const chords = estimateChords(chroma);
    expect(chords.length).toBeGreaterThan(0);
    expect(chords[0]?.chord.startsWith("C")).toBe(true);
  });

  it("says which chord is playing at a moment", () => {
    const events = [
      { time: 0, chord: "C", notes: ["C"], confidence: 0.8 },
      { time: 4, chord: "G", notes: ["G"], confidence: 0.7 },
    ];
    expect(chordAt(events, 2)?.chord).toBe("C");
    expect(chordAt(events, 5)?.chord).toBe("G");
    expect(chordAt(events, 1)?.chord).toBe("C");
  });
});
