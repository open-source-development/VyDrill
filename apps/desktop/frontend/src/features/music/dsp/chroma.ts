/**
 * The notes a recording is made of, and the chords they form.
 *
 * The music engine shows which key a song is in and which chord is playing
 * at any moment.  Both are read out of the *chroma* of the sound: the
 * energy of each of the twelve pitch classes, measured over time.
 *
 * The method is the one described in the project's music planning document:
 *
 * 1. the spectrum of every frame is measured,
 * 2. the energy of every bin is folded onto the pitch class it belongs to,
 * 3. the average distribution is compared with the major and minor key
 *    profiles, and
 * 4. every frame is matched against the chord templates.
 */

import { computeSpectrogram } from "./fft";

/** The twelve pitch classes, from C to B. */
export const CHROMA_CLASSES = [
  "C",
  "C#",
  "D",
  "D#",
  "E",
  "F",
  "F#",
  "G",
  "G#",
  "A",
  "A#",
  "B",
] as const;

/** The chroma of a recording: one row of twelve values per frame. */
export interface ChromaMatrix {
  /** How many frames the recording was cut into. */
  frames: number;
  /** The energy of every pitch class, frame after frame. */
  values: Float32Array<ArrayBufferLike>;
  /** How many frames there are in a second. */
  frameRate: number;
}

/**
 * Measure the chroma of a recording.
 *
 * Every bin of the spectrum is folded onto the pitch class of the note it
 * holds, and the twelve values of a frame are scaled so that they add up to
 * one.  The scaling does not change the shape of the distribution, but it
 * makes frames of different loudness comparable.
 */
export function computeChroma(
  samples: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  windowSize = 4096,
  hopSize = 2048,
): ChromaMatrix {
  const spectrum = computeSpectrogram(samples, windowSize, hopSize);
  const frameRate = sampleRate / hopSize;
  const values = new Float32Array(spectrum.frames * 12);

  // The pitch class of every bin of the spectrum.
  const binClasses = new Int8Array(spectrum.bins).fill(-1);
  for (let bin = 1; bin < spectrum.bins; bin += 1) {
    const frequency = (bin * sampleRate) / windowSize;
    if (frequency < 55 || frequency > 5000) continue;
    // The note is not exactly on the bin, so the class is taken from the
    // note that lies closest to the bin.
    const midi = Math.round(69 + 12 * Math.log2(frequency / 440));
    binClasses[bin] = ((midi % 12) + 12) % 12;
  }

  for (let frame = 0; frame < spectrum.frames; frame += 1) {
    const start = frame * spectrum.bins;
    let total = 0;
    for (let bin = 1; bin < spectrum.bins; bin += 1) {
      const pitchClass = binClasses[bin];
      if (pitchClass < 0) continue;
      const magnitude = spectrum.data[start + bin];
      values[start + pitchClass] += magnitude;
      total += magnitude;
    }
    if (total > 0) {
      for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
        values[start + pitchClass] /= total;
      }
    }
  }

  return { frames: spectrum.frames, values, frameRate };
}

/**
 * The average chroma of a recording.
 *
 * The frames that carry almost no sound are left out: silence has no key,
 * and including it would pull the average towards the middle.
 */
export function averageChroma(chroma: ChromaMatrix): Float32Array {
  const average = new Float32Array(12);
  let counted = 0;
  for (let frame = 0; frame < chroma.frames; frame += 1) {
    const start = frame * 12;
    let energy = 0;
    for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
      energy += chroma.values[start + pitchClass];
    }
    if (energy <= 0.05) continue;
    for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
      average[pitchClass] += chroma.values[start + pitchClass];
    }
    counted += 1;
  }
  if (counted > 0) {
    for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
      average[pitchClass] /= counted;
    }
  }
  return average;
}

/**
 * The profiles of the two scales, as Krumhansl and Kessler measured them.
 *
 * The numbers say how much each degree of the scale tends to stand out in
 * the chroma of a piece of music.
 */
const MAJOR_PROFILE = [
  6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88,
];

const MINOR_PROFILE = [
  6.33, 2.68, 3.52, 5.38, 2.6, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17,
];

/** A key the engine believes a recording is in. */
export interface KeyEstimate {
  /** The name of the key, such as "C" or "F#". */
  tonic: string;
  /** Whether the key is the major or the minor one. */
  scale: "major" | "minor";
  /** How well the recording fits the key, from 0 to 1. */
  confidence: number;
  /** The other keys that fit almost as well. */
  alternatives: Array<{ tonic: string; scale: "major" | "minor"; confidence: number }>;
}

/** The correlation of two twelve-value distributions. */
function correlate(a: ArrayLike<number>, b: ArrayLike<number>): number {
  let meanA = 0;
  let meanB = 0;
  for (let index = 0; index < 12; index += 1) {
    meanA += a[index];
    meanB += b[index];
  }
  meanA /= 12;
  meanB /= 12;

  let numerator = 0;
  let denominatorA = 0;
  let denominatorB = 0;
  for (let index = 0; index < 12; index += 1) {
    const differenceA = a[index] - meanA;
    const differenceB = b[index] - meanB;
    numerator += differenceA * differenceB;
    denominatorA += differenceA * differenceA;
    denominatorB += differenceB * differenceB;
  }
  if (denominatorA <= 0 || denominatorB <= 0) return 0;
  return numerator / Math.sqrt(denominatorA * denominatorB);
}

/**
 * Work out the key of a recording.
 *
 * Every one of the twelve keys of both scales is tried, by rotating the
 * profile until it lines up with the chroma.  The best fit wins, and the
 * others are kept so the interface can offer them.
 */
export function estimateKey(chroma: ChromaMatrix): KeyEstimate | null {
  const average = averageChroma(chroma);
  let total = 0;
  for (let index = 0; index < 12; index += 1) total += average[index];
  if (total <= 0) return null;

  const scores: Array<{ tonic: string; scale: "major" | "minor"; confidence: number }> = [];
  for (let tonic = 0; tonic < 12; tonic += 1) {
    for (const scale of ["major", "minor"] as const) {
      const profile = scale === "major" ? MAJOR_PROFILE : MINOR_PROFILE;
      const rotated = new Float32Array(12);
      for (let degree = 0; degree < 12; degree += 1) {
        rotated[degree] = average[(tonic + degree) % 12];
      }
      // The correlation runs from -1 to 1; the confidence is its distance
      // from zero, so a key that fits badly is reported as uncertain.
      const confidence = Math.max(0, correlate(rotated, profile));
      scores.push({
        tonic: CHROMA_CLASSES[tonic],
        scale,
        confidence,
      });
    }
  }

  scores.sort((left, right) => right.confidence - left.confidence);
  const best = scores[0];
  if (!best) return null;
  return {
    tonic: best.tonic,
    scale: best.scale,
    confidence: best.confidence,
    alternatives: scores.slice(1, 4),
  };
}

/** The intervals of a chord, counted in semitones from its root. */
const CHORD_TEMPLATES: Array<{ suffix: string; intervals: number[] }> = [
  { suffix: "", intervals: [0, 4, 7] },
  { suffix: "m", intervals: [0, 3, 7] },
  { suffix: "dim", intervals: [0, 3, 6] },
  { suffix: "aug", intervals: [0, 4, 8] },
  { suffix: "sus2", intervals: [0, 2, 7] },
  { suffix: "sus4", intervals: [0, 5, 7] },
  { suffix: "maj7", intervals: [0, 4, 7, 11] },
  { suffix: "m7", intervals: [0, 3, 7, 10] },
  { suffix: "7", intervals: [0, 4, 7, 10] },
  { suffix: "m7b5", intervals: [0, 3, 6, 10] },
  { suffix: "dim7", intervals: [0, 3, 6, 9] },
  { suffix: "add9", intervals: [0, 4, 7, 14] },
];

/** One chord, and the moment it was heard. */
export interface ChordEvent {
  /** When the chord starts, in seconds. */
  time: number;
  /** The name of the chord, such as "Am" or "G7". */
  chord: string;
  /** The notes that make up the chord. */
  notes: string[];
  /** How well the chord fits the sound, from 0 to 1. */
  confidence: number;
}

/**
 * Match one frame of chroma against every chord.
 *
 * The score is the energy the chord's own notes carry, less a share of the
 * energy of the notes that do not belong to it.  A chord that is not there
 * at all scores badly, and a bare note — the fifth of a chord, say — does
 * not win over the chord it belongs to.
 */
function scoreChord(vector: Float32Array<ArrayBufferLike>, intervals: number[]): number {
  let onChord = 0;
  let offChord = 0;
  for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
    const belongs = intervals.includes(pitchClass % 12);
    if (belongs) onChord += vector[pitchClass];
    else offChord += vector[pitchClass];
  }
  if (onChord <= 0) return 0;
  return onChord / (onChord + offChord * 1.4);
}

/**
 * Estimate the chords of a recording.
 *
 * Every frame is matched on its own, and the results are then gathered into
 * short stretches: a chord that lasts for a second is one chord, not four
 * hundred decisions.
 */
export function estimateChords(
  chroma: ChromaMatrix,
  windowSeconds = 0.5,
): ChordEvent[] {
  if (chroma.frames === 0) return [];

  const frameDuration = 1 / chroma.frameRate;
  const framesPerWindow = Math.max(1, Math.round(windowSeconds / frameDuration));

  const events: ChordEvent[] = [];
  let windowStart = 0;

  while (windowStart < chroma.frames) {
    const windowEnd = Math.min(chroma.frames, windowStart + framesPerWindow);
    const windowTime = windowStart * frameDuration;
    const vector = new Float32Array(12);
    let weight = 0;
    for (let frame = windowStart; frame < windowEnd; frame += 1) {
      const start = frame * 12;
      let energy = 0;
      for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
        energy += chroma.values[start + pitchClass];
      }
      if (energy <= 0.05) continue;
      weight += 1;
      for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
        vector[pitchClass] += chroma.values[start + pitchClass];
      }
    }
    windowStart = windowEnd;

    if (weight === 0) continue;
    for (let pitchClass = 0; pitchClass < 12; pitchClass += 1) {
      vector[pitchClass] /= weight;
    }

    let best: { chord: string; notes: string[]; score: number } | null = null;
    for (let root = 0; root < 12; root += 1) {
      for (const template of CHORD_TEMPLATES) {
        const intervals = template.intervals.map(
          (interval) => (root + interval) % 12,
        );
        const score = scoreChord(vector, intervals);
        if (!best || score > best.score) {
          best = {
            chord: `${CHROMA_CLASSES[root]}${template.suffix}`,
            notes: intervals.map(
              (interval) => `${CHROMA_CLASSES[interval]}${Math.floor(interval / 12)}`,
            ),
            score,
          };
        }
      }
    }
    if (!best || best.score < 0.25) continue;

    events.push({
      time: windowTime,
      chord: best.chord,
      notes: best.notes,
      confidence: best.score,
    });
  }

  return events;
}

/**
 * The chord that is playing at a given moment.
 *
 * The estimate that comes nearest to the moment is the one that is
 * reported; when there is none, nothing is.
 */
export function chordAt(events: ChordEvent[], time: number): ChordEvent | null {
  let found: ChordEvent | null = null;
  for (const event of events) {
    if (event.time > time) break;
    found = event;
  }
  return found;
}
