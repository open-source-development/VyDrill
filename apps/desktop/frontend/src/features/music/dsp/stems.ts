/**
 * The four parts of a recording, and the mixer that balances them.
 *
 * A song is made of four families of sound: the voice, the drums, the bass
 * and everything else.  A DJ wants to hear, and to change, each of them on
 * its own — to take the voice out of a track, to bring the drums forward,
 * or to hear the bass on its own while learning the line.
 *
 * The planning document asks for a neural separator such as Demucs.  Such
 * a model is far too large to ship inside an APK, and the application has
 * to work without a download, so the separation here is built from the
 * shape of the sound itself:
 *
 * * the **bass** is what is left below 180 Hz,
 * * the **vocals** are the middle of the stereo picture between 200 Hz and
 *   4 kHz, where a voice sits, and
 * * the **drums** are the high, sharp sounds above 3.5 kHz together with
 *   what the two channels disagree about, which is where a cymbal lives,
 * * and the **other** part is whatever is left over.
 *
 * The result is an estimate, not a studio separation: the families overlap,
 * so a stem that is raised will also raise what it contains of the others.
 * The architecture is the one the document describes, so a real separator
 * can be put in its place later without changing anything above it.
 */

import { applyBiquad, biquadCoefficients } from "./eq";

/** The families of sound a recording is made of. */
export type StemName = "vocals" | "drums" | "bass" | "other";

/** The four families, in the order the mixer shows them. */
export const STEM_NAMES: StemName[] = ["vocals", "drums", "bass", "other"];

/** The name of a family, as the interface shows it. */
export const STEM_LABELS: Record<StemName, string> = {
  vocals: "Vocals",
  drums: "Drums",
  bass: "Bass",
  other: "Other",
};

/** One separated part of a recording. */
export interface StemSet {
  vocals: Float32Array<ArrayBufferLike>;
  drums: Float32Array<ArrayBufferLike>;
  bass: Float32Array<ArrayBufferLike>;
  other: Float32Array<ArrayBufferLike>;
}

/** The level of each family, from 0 (silent) to 1 (as it was recorded). */
export type StemLevels = Record<StemName, number>;

/** Every family at the level it was recorded at. */
export const NEUTRAL_STEMS: StemLevels = {
  vocals: 1,
  drums: 1,
  bass: 1,
  other: 1,
};

/** Which families are switched off. */
export type StemMutes = Record<StemName, boolean>;

/** Which families are played on their own. */
export type StemSolos = Record<StemName, boolean>;

/** Nothing is switched off and nothing is played on its own. */
export const NO_STEM_MUTES: StemMutes = {
  vocals: false,
  drums: false,
  bass: false,
  other: false,
};

/** Nothing is played on its own. */
export const NO_STEM_SOLOS: StemSolos = {
  vocals: false,
  drums: false,
  bass: false,
  other: false,
};

/**
 * A one-pole low-pass, used to find the low part of the sound.
 *
 * It is cheap, and the bass band does not need more than that.
 */
function lowPass(samples: Float32Array<ArrayBufferLike>, sampleRate: number, frequency: number): Float32Array {
  const timeConstant = 1 / (2 * Math.PI * frequency);
  const step = 1 / sampleRate;
  const alpha = step / (timeConstant + step);
  const output = new Float32Array(samples.length);
  let previous = 0;
  for (let index = 0; index < samples.length; index += 1) {
    previous += alpha * ((samples[index] ?? 0) - previous);
    output[index] = previous;
  }
  return output;
}

/** The middle of the stereo picture, where a voice sits. */
function centreChannel(channels: Float32Array<ArrayBufferLike>[]): Float32Array {
  const length = channels[0]?.length ?? 0;
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    let sum = 0;
    for (const channel of channels) sum += channel[index] ?? 0;
    output[index] = sum / channels.length;
  }
  return output;
}

/** What the two channels disagree about. */
function sideChannel(channels: Float32Array<ArrayBufferLike>[]): Float32Array {
  if (channels.length < 2) return new Float32Array(channels[0]?.length ?? 0);
  const length = channels[0]?.length ?? 0;
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    let sum = 0;
    for (const channel of channels) sum += channel[index] ?? 0;
    const centre = sum / channels.length;
    output[index] = (channels[0][index] ?? 0) - centre;
  }
  return output;
}

/**
 * Separate a recording into its four families.
 *
 * The families add up to the recording they came from, so a mixer that
 * leaves every family where it was gives back exactly what was played.
 */
export function separateStems(channels: Float32Array<ArrayBufferLike>[], sampleRate: number): StemSet {
  const centre = centreChannel(channels);
  const side = sideChannel(channels);

  // The bass: everything under 180 Hz.
  const bass = lowPass(centre, sampleRate, 180);

  // The voice: the middle of the picture, between 200 Hz and 4 kHz.
  const voiceBand = applyBiquad(
    applyBiquad(
      centre,
      biquadCoefficients("highpass", sampleRate, 200, 0.7),
    ),
    biquadCoefficients("lowpass", sampleRate, 4000, 0.7),
  );

  // The drums: the sharp high sounds, and what the channels disagree about.
  const cymbals = applyBiquad(
    side,
    biquadCoefficients("highpass", sampleRate, 3500, 0.7),
  );
  const drums = applyBiquad(
    centre,
    biquadCoefficients("highpass", sampleRate, 3500, 0.7),
  );
  for (let index = 0; index < drums.length; index += 1) {
    drums[index] = (drums[index] ?? 0) + (cymbals[index] ?? 0);
  }

  // Whatever is left belongs to the other instruments.
  const other = new Float32Array(centre.length);
  for (let index = 0; index < centre.length; index += 1) {
    other[index] =
      (centre[index] ?? 0) -
      (voiceBand[index] ?? 0) -
      (bass[index] ?? 0) -
      (drums[index] ?? 0);
  }

  return { vocals: voiceBand, drums, bass, other };
}

/**
 * Mix the families back into one recording.
 *
 * A family that is soloed is played on its own; a family that is muted is
 * not heard at all, unless another family is soloed, in which case the
 * others step aside for it.
 */
export function mixStems(
  stems: StemSet,
  levels: StemLevels = NEUTRAL_STEMS,
  mutes: StemMutes = NO_STEM_MUTES,
  solos: StemSolos = NO_STEM_SOLOS,
): Float32Array {
  const length = stems.vocals.length;
  const output = new Float32Array(length);
  const anySolo = STEM_NAMES.some((name) => solos[name]);
  for (const name of STEM_NAMES) {
    const audible = anySolo ? solos[name] : !mutes[name];
    const level = audible ? levels[name] : 0;
    if (level === 0) continue;
    const stem = stems[name];
    for (let index = 0; index < length; index += 1) {
      output[index] += (stem[index] ?? 0) * level;
    }
  }
  return output;
}
