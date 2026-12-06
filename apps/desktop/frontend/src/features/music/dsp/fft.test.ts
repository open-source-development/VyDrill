import { describe, expect, it } from "vitest";

import { computeSpectrogram, hannWindow, magnitudeSpectrum, nextPowerOfTwo, transform } from "./fft";

describe("the transform", () => {
  it("finds the bin a sine wave stands in", () => {
    const size = 1024;
    const sampleRate = 44100;
    const frequency = 1000;
    const real = new Float32Array(size);
    const imaginary = new Float32Array(size);
    for (let index = 0; index < size; index += 1) {
      real[index] = Math.sin((2 * Math.PI * frequency * index) / sampleRate);
    }

    transform(real, imaginary);

    // The bin of the frequency is size * frequency / sampleRate.
    const expected = Math.round((size * frequency) / sampleRate);
    let strongest = 0;
    let strongestValue = 0;
    for (let bin = 1; bin < size / 2; bin += 1) {
      const magnitude = Math.hypot(real[bin], imaginary[bin]);
      if (magnitude > strongestValue) {
        strongestValue = magnitude;
        strongest = bin;
      }
    }
    expect(strongest).toBe(expected);
  });

  it("refuses a length that is not a power of two", () => {
    expect(() => transform(new Float32Array(3), new Float32Array(3))).toThrow();
  });

  it("rounds a size up to a power of two", () => {
    expect(nextPowerOfTwo(1)).toBe(1);
    expect(nextPowerOfTwo(3)).toBe(4);
    expect(nextPowerOfTwo(1024)).toBe(1024);
    expect(nextPowerOfTwo(1025)).toBe(2048);
  });
});

describe("the window and the spectrum", () => {
  it("spreads the energy of a frame over its bins", () => {
    const window = hannWindow(8);
    expect(window[0]).toBeCloseTo(0, 5);
    expect(window[4]).toBeCloseTo(1, 5);
  });

  it("measures the magnitude of every bin", () => {
    const size = 1024;
    const sampleRate = 44100;
    const frequency = 2000;
    const samples = new Float32Array(size);
    for (let index = 0; index < size; index += 1) {
      samples[index] = Math.sin((2 * Math.PI * frequency * index) / sampleRate);
    }
    const magnitudes = magnitudeSpectrum(samples, hannWindow(size));
    expect(magnitudes.length).toBe(size / 2);
    const expected = Math.round((size * frequency) / sampleRate);
    let strongest = 0;
    let strongestValue = 0;
    for (let bin = 1; bin < magnitudes.length; bin += 1) {
      if ((magnitudes[bin] ?? 0) > strongestValue) {
        strongestValue = magnitudes[bin] ?? 0;
        strongest = bin;
      }
    }
    expect(strongest).toBe(expected);
  });
});

describe("the spectrogram", () => {
  it("cuts a signal into frames of the same size", () => {
    const samples = new Float32Array(10000);
    const spectrogram = computeSpectrogram(samples, 1024, 512);
    expect(spectrogram.windowSize).toBe(1024);
    expect(spectrogram.hopSize).toBe(512);
    expect(spectrogram.bins).toBe(512);
    expect(spectrogram.frames).toBeGreaterThan(1);
    expect(spectrogram.data.length).toBe(spectrogram.frames * spectrogram.bins);
  });
});
