/**
 * The sounds the tests are made of.
 *
 * The music engine is tested with signals that are worked out rather than
 * recorded: a sine of a known frequency, a click of a known tempo, and a
 * chord of known notes.  What the engine makes of them can then be checked
 * against what was put in.
 */

import { hannWindow, magnitudeSpectrum } from "../dsp/fft";

/** A sine of a given frequency. */
export function sine(
  frequency: number,
  seconds: number,
  sampleRate = 44100,
  amplitude = 0.5,
): Float32Array {
  const length = Math.round(seconds * sampleRate);
  const samples = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    samples[index] = amplitude * Math.sin((2 * Math.PI * frequency * index) / sampleRate);
  }
  return samples;
}

/** A mix of sines — a chord, for instance. */
export function chord(
  frequencies: number[],
  seconds: number,
  sampleRate = 44100,
  amplitude = 0.4,
): Float32Array {
  const length = Math.round(seconds * sampleRate);
  const samples = new Float32Array(length);
  for (const frequency of frequencies) {
    for (let index = 0; index < length; index += 1) {
      samples[index] +=
        (amplitude / frequencies.length) *
        Math.sin((2 * Math.PI * frequency * index) / sampleRate);
    }
  }
  return samples;
}

/**
 * A track of clicks.
 *
 * Every click is a short burst of noise, which is what a drum is.
 */
export function clickTrack(
  bpm: number,
  seconds: number,
  sampleRate = 44100,
): Float32Array {
  const length = Math.round(seconds * sampleRate);
  const samples = new Float32Array(length);
  const interval = Math.round((60 / bpm) * sampleRate);
  const clickLength = Math.round(0.02 * sampleRate);
  let position = 0;
  let seed = 12345;
  while (position < length) {
    for (let index = 0; index < clickLength && position + index < length; index += 1) {
      // A small, reproducible burst of noise.
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const noise = (seed / 0x7fffffff) * 2 - 1;
      samples[position + index] += noise * (1 - index / clickLength) * 0.8;
    }
    position += interval;
  }
  return samples;
}

/** The sum of two signals. */
export function add(first: Float32Array, second: Float32Array): Float32Array {
  const length = Math.max(first.length, second.length);
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    output[index] = (first[index] ?? 0) + (second[index] ?? 0);
  }
  return output;
}

/** The frequency that carries the most energy, read out of a signal. */
export function strongestFrequency(
  samples: Float32Array,
  sampleRate = 44100,
): number {
  const size = 8192;
  if (samples.length < size) return 0;
  const start = Math.max(0, Math.floor(samples.length / 2) - size / 2);
  const window = hannWindow(size);
  const frame = new Float32Array(size);
  for (let index = 0; index < size; index += 1) {
    frame[index] = (samples[start + index] ?? 0) * window[index];
  }
  const magnitudes = magnitudeSpectrum(frame, window);
  let strongest = 0;
  let strongestValue = 0;
  for (let bin = 1; bin < magnitudes.length; bin += 1) {
    if ((magnitudes[bin] ?? 0) > strongestValue) {
      strongestValue = magnitudes[bin] ?? 0;
      strongest = bin;
    }
  }
  return (strongest * sampleRate) / size;
}

/** The greatest absolute value of a signal. */
export function peakOf(samples: Float32Array): number {
  let peak = 0;
  for (const sample of samples) {
    const value = Math.abs(sample);
    if (value > peak) peak = value;
  }
  return peak;
}
