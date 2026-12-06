/**
 * The notes, the frequencies and the pitches.
 *
 * The music engine shows the note a singer is on, how far it is from the
 * equal-tempered note beside it, and how far it is from the middle of the
 * range.  Everything here follows the definitions in the project's music
 * planning document: a note is a frequency, a MIDI number counts from A4 at
 * 440 Hz, and the deviation in cents says whether the note is sharp or flat.
 *
 * Two detectors live here.  The YIN detector is the careful one: it is slow,
 * and it is used where one note has to be read exactly right.  The spectral
 * detector reads the note out of the autocorrelation of the frame, which is
 * worked out with a transform, and it is fast enough to be run over a whole
 * recording.
 */

import { hannWindow, nextPowerOfTwo, transform } from "./fft";

/** The frequency of A4, the note the whole system is measured against. */
export const A4_FREQUENCY = 440;

/** The MIDI number of A4. */
export const A4_MIDI = 69;

/** The twelve pitch classes, from C to B. */
export const PITCH_CLASSES = [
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

/** A note read out of the sound. */
export interface DetectedPitch {
  /** The fundamental frequency in hertz. */
  frequency: number;
  /** The MIDI number of the nearest equal-tempered note. */
  midi: number;
  /** The name of that note, such as "A4". */
  note: string;
  /** How far the note is from the equal-tempered note, in cents. */
  cents: number;
  /**
   * How clearly the note was heard, from 0 to 1.
   *
   * A low value means the sound was noise, a chord or a quiet passage
   * rather than one clear note.
   */
  clarity: number;
}

/** The MIDI number of a frequency. */
export function frequencyToMidi(frequency: number): number {
  if (frequency <= 0) return Number.NaN;
  return A4_MIDI + 12 * Math.log2(frequency / A4_FREQUENCY);
}

/** The frequency of a MIDI number. */
export function midiToFrequency(midi: number): number {
  return A4_FREQUENCY * 2 ** ((midi - A4_MIDI) / 12);
}

/** The name of a MIDI number, such as "A4" or "C#3". */
export function midiToNoteName(midi: number): string {
  if (!Number.isFinite(midi)) return "—";
  const rounded = Math.round(midi);
  const pitchClass = ((rounded % 12) + 12) % 12;
  const octave = Math.floor(rounded / 12) - 1;
  return `${PITCH_CLASSES[pitchClass]}${octave}`;
}

/**
 * How far a note is from the equal-tempered note beside it.
 *
 * A positive number means the note is sharp, a negative one means it is
 * flat, and both are counted in cents: a hundred cents is a semitone.
 *
 * A note that lies exactly between two notes is counted as sharp of the
 * lower one, so that the answer never changes from one moment to the next.
 */
export function centsFromMidi(midi: number): number {
  if (!Number.isFinite(midi)) return Number.NaN;
  const lower = Math.ceil(midi - 0.5);
  return (midi - lower) * 100;
}

/** The frequency multiplier of a shift, in semitones. */
export function semitonesToRatio(semitones: number): number {
  return 2 ** (semitones / 12);
}

/**
 * Find the fundamental of one frame of sound.
 *
 * This is the YIN algorithm: it compares the frame with itself at a growing
 * delay and looks for the first delay whose difference has fallen below a
 * threshold.  The delay that wins is the period of the note, and the
 * frequency follows from it.
 *
 * The result carries a clarity: a clear note gives a value close to one, a
 * chord or a noisy passage gives a low one.
 */
export function detectPitch(
  frame: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  threshold = 0.15,
): DetectedPitch | null {
  const size = frame.length;
  if (size < 4 || sampleRate <= 0) return null;

  // The lowest note the engine reports: about 30 Hz. Anything below that is
  // noise, not a note.
  const minimumPeriod = Math.max(2, Math.floor(sampleRate / 1000));
  const maximumPeriod = Math.min(size - 2, Math.floor(sampleRate / 30));
  if (maximumPeriod <= minimumPeriod) return null;

  const difference = new Float32Array(maximumPeriod);
  for (let period = minimumPeriod; period < maximumPeriod; period += 1) {
    let sum = 0;
    for (let index = 0; index < size - maximumPeriod; index += 1) {
      const delta = frame[index] - frame[index + period];
      sum += delta * delta;
    }
    difference[period] = sum;
  }

  // The cumulative mean normalized difference.
  const normalized = new Float32Array(maximumPeriod);
  let running = 0;
  normalized[0] = 1;
  for (let period = 1; period < maximumPeriod; period += 1) {
    running += difference[period];
    normalized[period] = running === 0 ? 1 : (difference[period] * period) / running;
  }

  // The first delay that falls below the threshold, refined by the dip
  // that follows it.
  let chosen = -1;
  for (let period = minimumPeriod; period < maximumPeriod; period += 1) {
    if (normalized[period] < threshold) {
      while (period + 1 < maximumPeriod && normalized[period + 1] < normalized[period]) {
        period += 1;
      }
      chosen = period;
      break;
    }
  }
  if (chosen < 0) {
    // Nothing crossed the threshold: there is no clear period, so there is
    // no note to report.
    return null;
  }

  // A parabolic refinement around the chosen delay.
  let period = chosen;
  if (chosen > minimumPeriod && chosen + 1 < maximumPeriod) {
    const before = normalized[chosen - 1];
    const middle = normalized[chosen];
    const after = normalized[chosen + 1];
    const denominator = 2 * (2 * middle - after - before);
    if (Math.abs(denominator) > 1e-12) {
      const shift = (after - before) / denominator;
      period = chosen + Math.max(-1, Math.min(1, shift));
    }
  }

  const frequency = sampleRate / period;
  if (!Number.isFinite(frequency) || frequency < 20 || frequency > 4000) return null;

  const midi = frequencyToMidi(frequency);
  if (!Number.isFinite(midi)) return null;

  const clarity = Math.max(0, Math.min(1, 1 - normalized[chosen]));
  return {
    frequency,
    midi,
    note: midiToNoteName(midi),
    cents: centsFromMidi(midi),
    clarity,
  };
}

/**
 * Read the note out of every frame of a signal.
 *
 * Only the frames whose note was heard clearly are kept, so the display
 * shows the melody rather than every noise in the recording.
 */
export function detectPitchTrack(
  samples: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  frameSize = 2048,
  hopSize = 512,
  minimumClarity = 0.6,
): Array<{ time: number; pitch: DetectedPitch }> {
  const track: Array<{ time: number; pitch: DetectedPitch }> = [];
  if (samples.length < frameSize) return track;

  for (let start = 0; start + frameSize <= samples.length; start += hopSize) {
    const pitch = detectPitch(samples.subarray(start, start + frameSize), sampleRate);
    if (pitch === null || pitch.clarity < minimumClarity) continue;
    track.push({ time: start / sampleRate, pitch });
  }
  return track;
}

/**
 * The autocorrelation of a signal.
 *
 * The correlation of a signal with itself is the measure of how much the
 * signal resembles itself one period later — which is exactly what a note
 * is.  It is worked out with a transform, which is far quicker than
 * comparing every sample with every other one.
 */
export function autocorrelation(samples: Float32Array<ArrayBufferLike>): Float32Array {
  const length = samples.length;
  if (length === 0) return new Float32Array(0);
  const size = nextPowerOfTwo(length * 2);
  const real = new Float32Array(size);
  const imaginary = new Float32Array(size);
  for (let index = 0; index < length; index += 1) {
    real[index] = samples[index] ?? 0;
  }
  transform(real, imaginary);

  // The power spectrum is real and symmetric, so the transform of it is
  // real as well, and it is the autocorrelation multiplied by the size.
  const power = new Float32Array(size);
  for (let index = 0; index < size; index += 1) {
    power[index] = real[index] * real[index] + imaginary[index] * imaginary[index];
  }
  const correlationImaginary = new Float32Array(size);
  // The transform writes its answer into the array it is given, so the
  // real part of the answer is the power spectrum itself.
  transform(power, correlationImaginary);

  const correlation = new Float32Array(size);
  for (let index = 0; index < size; index += 1) {
    correlation[index] = power[index] / size;
  }
  return correlation;
}

/**
 * Find the fundamental of one frame of sound, quickly.
 *
 * The frame is correlated with itself, and the first delay at which the
 * correlation stands clearly above the noise is the period of the note.
 * This is the same idea the YIN detector uses, but the correlation is
 * worked out with a transform instead of by comparing every sample with
 * every other one — which is what makes it fast enough to run over a whole
 * recording.
 */
export function detectPitchSpectral(
  frame: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  threshold = 0.3,
): DetectedPitch | null {
  const size = frame.length;
  if (size < 64 || sampleRate <= 0) return null;

  const windowed = new Float32Array(size);
  const window = hannWindow(size);
  for (let index = 0; index < size; index += 1) {
    windowed[index] = (frame[index] ?? 0) * window[index];
  }
  const correlation = autocorrelation(windowed);

  // The lowest note the engine reports: about 60 Hz.
  const minimumPeriod = Math.max(2, Math.floor(sampleRate / 1200));
  const maximumPeriod = Math.min(size - 2, Math.floor(sampleRate / 60));
  if (maximumPeriod <= minimumPeriod) return null;

  const energy = correlation[0] ?? 0;
  if (energy <= 1e-12) return null;

  let chosen = -1;
  for (let period = minimumPeriod; period < maximumPeriod; period += 1) {
    const value = (correlation[period] ?? 0) / energy;
    if (value < threshold) continue;
    if ((correlation[period - 1] ?? 0) >= (correlation[period] ?? 0)) continue;
    if ((correlation[period + 1] ?? 0) > (correlation[period] ?? 0)) continue;
    chosen = period;
    break;
  }
  if (chosen < 0) return null;

  // A parabolic refinement around the chosen delay.
  let period = chosen;
  const before = correlation[chosen - 1] ?? 0;
  const middle = correlation[chosen] ?? 0;
  const after = correlation[chosen + 1] ?? 0;
  const denominator = 2 * (2 * middle - after - before);
  if (Math.abs(denominator) > 1e-18) {
    const shift = (after - before) / denominator;
    period = chosen + Math.max(-1, Math.min(1, shift));
  }

  const frequency = sampleRate / period;
  if (!Number.isFinite(frequency) || frequency < 50 || frequency > 2000) return null;

  const midi = frequencyToMidi(frequency);
  if (!Number.isFinite(midi)) return null;

  const clarity = Math.max(0, Math.min(1, (correlation[chosen] ?? 0) / energy));
  return {
    frequency,
    midi,
    note: midiToNoteName(midi),
    cents: centsFromMidi(midi),
    clarity,
  };
}

/**
 * Read the note out of every frame of a recording, quickly.
 *
 * The result is the melody of the recording: the moments at which a note
 * was heard, and how clear it was.
 */
export function detectPitchTrackSpectral(
  samples: Float32Array<ArrayBufferLike>,
  sampleRate: number,
  frameSize = 2048,
  hopSize = 1024,
  minimumClarity = 0.35,
): Array<{ time: number; pitch: DetectedPitch }> {
  const track: Array<{ time: number; pitch: DetectedPitch }> = [];
  if (samples.length < frameSize) return track;

  for (let start = 0; start + frameSize <= samples.length; start += hopSize) {
    const frame = samples.subarray(start, start + frameSize);
    // The quiet parts are not notes.
    let loudness = 0;
    for (let index = 0; index < frame.length; index += 1) {
      const value = frame[index] ?? 0;
      loudness += value * value;
    }
    if (Math.sqrt(loudness / frame.length) < 0.002) continue;

    const pitch = detectPitchSpectral(frame, sampleRate);
    if (pitch === null || pitch.clarity < minimumClarity) continue;
    track.push({ time: start / sampleRate, pitch });
  }
  return track;
}
