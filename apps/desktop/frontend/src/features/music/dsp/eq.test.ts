import { describe, expect, it } from "vitest";

import { sine } from "../testing/signals";
import {
  applyBiquad,
  biquadCoefficients,
  decibelsToGain,
  equalizerCoefficients,
} from "./eq";

/** How much of a tone is left after a filter. */
function energyOf(samples: Float32Array): number {
  let energy = 0;
  for (const sample of samples) energy += sample * sample;
  return energy;
}

describe("the filters", () => {
  it("cuts the high tones with a low-pass", () => {
    const low = sine(200, 1, 44100, 0.5);
    const high = sine(8000, 1, 44100, 0.5);
    const coefficients = biquadCoefficients("lowpass", 44100, 1000, 0.7);
    const filtered = applyBiquad(high, coefficients);
    expect(energyOf(filtered)).toBeLessThan(energyOf(high) * 0.2);
    const kept = applyBiquad(low, coefficients);
    expect(energyOf(kept)).toBeGreaterThan(energyOf(low) * 0.5);
  });

  it("cuts the low tones with a high-pass", () => {
    const low = sine(100, 1, 44100, 0.5);
    const high = sine(4000, 1, 44100, 0.5);
    const coefficients = biquadCoefficients("highpass", 44100, 1000, 0.7);
    expect(energyOf(applyBiquad(low, coefficients))).toBeLessThan(energyOf(low) * 0.2);
    expect(energyOf(applyBiquad(high, coefficients))).toBeGreaterThan(
      energyOf(high) * 0.5,
    );
  });

  it("turns a band up with a peak", () => {
    const tone = sine(1000, 1, 44100, 0.5);
    const boosted = applyBiquad(tone, biquadCoefficients("peaking", 44100, 1000, 1, 6));
    const untouched = applyBiquad(tone, biquadCoefficients("peaking", 44100, 1000, 1, 0));
    expect(energyOf(boosted)).toBeGreaterThan(energyOf(untouched));
  });

  it("turns the low band up with a shelf", () => {
    const tone = sine(150, 1, 44100, 0.5);
    const boosted = applyBiquad(tone, biquadCoefficients("lowshelf", 44100, 200, 0.9, 6));
    const untouched = applyBiquad(tone, biquadCoefficients("lowshelf", 44100, 200, 0.9, 0));
    expect(energyOf(boosted)).toBeGreaterThan(energyOf(untouched));
  });
});

describe("the equaliser", () => {
  it("has three bands", () => {
    const coefficients = equalizerCoefficients({ low: 0, mid: 0, high: 0 }, 44100);
    expect(coefficients.length).toBe(3);
  });

  it("turns a level in decibels into a gain", () => {
    expect(decibelsToGain(0)).toBeCloseTo(1, 6);
    expect(decibelsToGain(6)).toBeCloseTo(2, 2);
    expect(decibelsToGain(-6)).toBeCloseTo(0.5, 2);
  });
});
