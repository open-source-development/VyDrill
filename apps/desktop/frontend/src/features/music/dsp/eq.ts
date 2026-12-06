/**
 * The equaliser and the filters of the music engine.
 *
 * The DJ controls of the player offer the three bands every mixer has — low,
 * middle and high — and two filters that cut the sound at a chosen
 * frequency.  The coefficients of the filters are worked out here, so that
 * the same numbers can be handed to the Web Audio filters and used by the
 * tests without a browser.
 */

/** The filters the engine can build. */
export type BiquadType = "lowshelf" | "peaking" | "highshelf" | "lowpass" | "highpass";

/** The five coefficients of a biquad filter. */
export interface BiquadCoefficients {
  b0: number;
  b1: number;
  b2: number;
  a1: number;
  a2: number;
}

/**
 * The frequency of the three bands of the equaliser.
 *
 * They are the same bands every club mixer uses: the low band carries the
 * bass, the middle band the voices and the guitars, and the high band the
 * cymbals and the air.
 */
export const EQ_BANDS = {
  low: { frequency: 200, q: 0.9 },
  mid: { frequency: 1000, q: 0.9 },
  high: { frequency: 4000, q: 0.9 },
} as const;

/** The three bands of the equaliser, by name. */
export type EqBand = keyof typeof EQ_BANDS;

/** The levels of the three bands, in decibels. */
export type EqLevels = Record<EqBand, number>;

/** The equaliser at its neutral setting. */
export const NEUTRAL_EQ: EqLevels = { low: 0, mid: 0, high: 0 };

/**
 * Work out the coefficients of a biquad filter.
 *
 * The formulas are the ones in the Audio EQ Cookbook by Robert Bristow-Johnson.
 */
export function biquadCoefficients(
  type: BiquadType,
  sampleRate: number,
  frequency: number,
  q = 0.707,
  gainDb = 0,
): BiquadCoefficients {
  if (sampleRate <= 0) throw new Error("The sample rate must be positive.");
  const nyquist = sampleRate / 2;
  const clamped = Math.min(Math.max(frequency, 1), nyquist * 0.99);
  const omega = (2 * Math.PI * clamped) / sampleRate;
  const sine = Math.sin(omega);
  const cosine = Math.cos(omega);
  const amplitude = Math.pow(10, gainDb / 40);

  if (type === "lowpass" || type === "highpass") {
    const alpha = sine / (2 * q);
    const denominator = 1 + alpha;
    if (type === "lowpass") {
      const b0 = ((1 - cosine) / 2) / denominator;
      const b1 = (1 - cosine) / denominator;
      const b2 = b0;
      return {
        b0,
        b1,
        b2,
        a1: (-2 * cosine) / denominator,
        a2: (1 - alpha) / denominator,
      };
    }
    const b0 = ((1 + cosine) / 2) / denominator;
    const b1 = -(1 + cosine) / denominator;
    const b2 = b0;
    return {
      b0,
      b1,
      b2,
      a1: (-2 * cosine) / denominator,
      a2: (1 - alpha) / denominator,
    };
  }

  const alpha = sine / (2 * q);
  if (type === "peaking") {
    const denominator = 1 + alpha / amplitude;
    return {
      b0: (1 + alpha * amplitude) / denominator,
      b1: (-2 * cosine) / denominator,
      b2: (1 - alpha * amplitude) / denominator,
      a1: (-2 * cosine) / denominator,
      a2: (1 - alpha / amplitude) / denominator,
    };
  }

  // The shelves use the slope of the shelf, which is one by default.
  const shelfAlpha = (sine / 2) * Math.sqrt(2);
  const root = Math.sqrt(amplitude);

  if (type === "lowshelf") {
    const b0 =
      amplitude *
      ((amplitude + 1) - (amplitude - 1) * cosine + 2 * root * shelfAlpha);
    const b1 = 2 * amplitude * ((amplitude - 1) - (amplitude + 1) * cosine);
    const b2 =
      amplitude *
      ((amplitude + 1) - (amplitude - 1) * cosine - 2 * root * shelfAlpha);
    const denominator = (amplitude + 1) + (amplitude - 1) * cosine + 2 * root * shelfAlpha;
    return {
      b0: b0 / denominator,
      b1: b1 / denominator,
      b2: b2 / denominator,
      a1: (-2 * ((amplitude - 1) + (amplitude + 1) * cosine)) / denominator,
      a2: ((amplitude + 1) + (amplitude - 1) * cosine - 2 * root * shelfAlpha) / denominator,
    };
  }

  // High shelf.
  const b0 =
    amplitude *
    ((amplitude + 1) + (amplitude - 1) * cosine + 2 * root * shelfAlpha);
  const b1 = -2 * amplitude * ((amplitude - 1) + (amplitude + 1) * cosine);
  const b2 =
    amplitude *
    ((amplitude + 1) + (amplitude - 1) * cosine - 2 * root * shelfAlpha);
  const denominator = (amplitude + 1) - (amplitude - 1) * cosine + 2 * root * shelfAlpha;
  return {
    b0: b0 / denominator,
    b1: b1 / denominator,
    b2: b2 / denominator,
    a1: (2 * ((amplitude - 1) - (amplitude + 1) * cosine)) / denominator,
    a2: ((amplitude + 1) - (amplitude - 1) * cosine - 2 * root * shelfAlpha) / denominator,
  };
}

/**
 * Run a biquad filter over a signal.
 *
 * The filter is written in its direct form, which is the same form the Web
 * Audio filters use.  The result is written into a new array.
 */
export function applyBiquad(
  samples: Float32Array<ArrayBufferLike>,
  coefficients: BiquadCoefficients,
): Float32Array {
  const output = new Float32Array(samples.length);
  let x1 = 0;
  let x2 = 0;
  let y1 = 0;
  let y2 = 0;
  for (let index = 0; index < samples.length; index += 1) {
    const input = samples[index];
    const outputValue =
      coefficients.b0 * input +
      coefficients.b1 * x1 +
      coefficients.b2 * x2 -
      coefficients.a1 * y1 -
      coefficients.a2 * y2;
    x2 = x1;
    x1 = input;
    y2 = y1;
    y1 = outputValue;
    output[index] = outputValue;
  }
  return output;
}

/** The gain a level in decibels stands for. */
export function decibelsToGain(decibels: number): number {
  return Math.pow(10, decibels / 20);
}

/**
 * The coefficients of the three bands of the equaliser.
 *
 * They are returned in the order the filters are put in the chain, so that
 * the caller can lay them out without knowing the order itself.
 */
export function equalizerCoefficients(
  levels: EqLevels,
  sampleRate: number,
): BiquadCoefficients[] {
  return [
    biquadCoefficients("lowshelf", sampleRate, EQ_BANDS.low.frequency, EQ_BANDS.low.q, levels.low),
    biquadCoefficients("peaking", sampleRate, EQ_BANDS.mid.frequency, EQ_BANDS.mid.q, levels.mid),
    biquadCoefficients("highshelf", sampleRate, EQ_BANDS.high.frequency, EQ_BANDS.high.q, levels.high),
  ];
}
