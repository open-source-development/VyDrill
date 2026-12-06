/**
 * The tempo, the beat and the onsets.
 *
 * The music engine follows the pulse of a recording so it can show a beat
 * grid, keep a loop on the beat and change the tempo without losing the
 * groove.  The plan in ``docs/MUSIC_STUDIO.md`` describes the method: the energy of
 * the sound is measured over short windows, sudden changes are picked out
 * as onsets, and the repeating pattern of those onsets gives the tempo.
 */

import { computeSpectrogram } from "./fft";

/** The onsets of a recording and the curve they were read from. */
export interface OnsetAnalysis {
  /** The times of the onsets, in seconds. */
  onsets: number[];
  /** How much is happening at each step of the curve. */
  envelope: Float32Array<ArrayBufferLike>;
  /** How many steps of the curve there are in a second. */
  envelopeRate: number;
}

/**
 * Find the onsets of a recording.
 *
 * The spectral flux — how much louder the spectrum has become since the
 * previous frame — is the curve that is measured.  A moving average is
 * subtracted from it, so only the moments that stand out above their own
 * surroundings are kept.
 */
export function detectOnsets(
  samples: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  windowSize = 2048,
  hopSize = 512,
): OnsetAnalysis {
  const spectrum = computeSpectrogram(samples, windowSize, hopSize);
  const envelopeRate = sampleRate / hopSize;
  const envelope = new Float32Array(spectrum.frames);

  // The flux: only the bins that became louder count.
  for (let frame = 1; frame < spectrum.frames; frame += 1) {
    const current = frame * spectrum.bins;
    const previous = current - spectrum.bins;
    let flux = 0;
    for (let bin = 0; bin < spectrum.bins; bin += 1) {
      const difference = spectrum.data[current + bin] - spectrum.data[previous + bin];
      if (difference > 0) flux += difference;
    }
    envelope[frame] = flux;
  }

  // Subtract a moving average, so a loud passage does not raise the bar
  // for the whole recording.
  const window = Math.max(2, Math.round(envelopeRate * 0.4));
  const onsets: number[] = [];
  let previousOnset = -Infinity;
  for (let frame = 1; frame < spectrum.frames - 1; frame += 1) {
    const from = Math.max(0, frame - window);
    const to = Math.min(spectrum.frames, frame + window);
    let average = 0;
    for (let index = from; index < to; index += 1) average += envelope[index];
    average /= Math.max(1, to - from);
    const value = envelope[frame];
    const isPeak = value > average * 1.5 && value > 0 && value >= envelope[frame - 1] && value > envelope[frame + 1];
    if (!isPeak) continue;
    // Two onsets closer than a fiftieth of a second are one event.
    const time = frame / envelopeRate;
    if (time - previousOnset < 0.02) continue;
    previousOnset = time;
    onsets.push(time);
  }

  return { onsets, envelope, envelopeRate };
}

/**
 * Estimate the tempo of a recording.
 *
 * The curve of onsets is compared with itself at a growing delay, and the
 * delay that matches best gives the beat.  A small preference is given to
 * the neighbourhood of 120 beats a minute, because that is where most
 * people tap their foot, and because a recording at half or twice the
 * tempo is just as valid a reading of the same pattern.
 */
export function estimateBpm(envelope: Float32Array<ArrayBufferLike>, envelopeRate: number): number {
  if (envelope.length < 4 || envelopeRate <= 0) return 0;

  const mean = envelope.reduce((sum, value) => sum + value, 0) / envelope.length;
  const centered = new Float32Array(envelope.length);
  for (let index = 0; index < envelope.length; index += 1) {
    centered[index] = envelope[index] - mean;
  }

  let bestBpm = 0;
  let bestScore = -Infinity;
  for (let bpm = 60; bpm <= 200; bpm += 0.5) {
    const period = (60 / bpm) * envelopeRate;
    const whole = Math.floor(period);
    const fraction = period - whole;
    let score = 0;
    for (let lag = whole; lag < Math.min(centered.length - 1, whole + 2); lag += 1) {
      const weight = lag === whole ? 1 - fraction : fraction;
      let correlation = 0;
      for (let index = 0; index + lag < centered.length; index += 1) {
        correlation += centered[index] * centered[index + lag];
      }
      score += correlation * weight;
    }
    // The preference for the neighbourhood of 120 beats a minute.
    const distance = Math.log2(bpm / 120);
    score /= Math.max(1, centered.length - whole);
    score *= Math.exp(-0.6 * distance * distance);
    if (score > bestScore) {
      bestScore = score;
      bestBpm = bpm;
    }
  }
  return bestBpm;
}

/**
 * Lay a beat grid over a recording.
 *
 * The first strong onset is taken as the first beat and the grid follows
 * from the tempo.  The grid is then pulled onto the onsets that are close
 * to it, so a recording that drifts is still followed correctly.
 */
export function buildBeatGrid(
  bpm: number,
  onsets: number[],
  duration: number,
): number[] {
  if (bpm <= 0 || duration <= 0) return [];
  const interval = 60 / bpm;
  const beats: number[] = [];

  // The first onset is the first beat.
  const first = onsets.length > 0 ? onsets[0] : 0;
  for (let time = first; time <= duration; time += interval) {
    // Pull the beat onto the nearest onset when there is one.
    let chosen = time;
    let bestDistance = interval * 0.2;
    for (const onset of onsets) {
      const distance = Math.abs(onset - time);
      if (distance < bestDistance) {
        bestDistance = distance;
        chosen = onset;
      }
    }
    beats.push(chosen);
  }
  return beats;
}

/**
 * The tempo of a recording, together with its beat grid.
 */
export interface TempoAnalysis {
  /** The tempo in beats a minute. */
  bpm: number;
  /** The times of the beats, in seconds. */
  beats: number[];
  /** The onsets the tempo was read from. */
  onsets: number[];
}

/** Read the tempo and the beat grid out of a recording. */
export function analyseTempo(
  samples: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  duration: number,
): TempoAnalysis {
  const { onsets, envelope, envelopeRate } = detectOnsets(samples, sampleRate);
  const bpm = estimateBpm(envelope, envelopeRate);
  return { bpm, beats: buildBeatGrid(bpm, onsets, duration), onsets };
}
