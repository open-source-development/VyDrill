/**
 * Changing the speed and the pitch of a recording.
 *
 * The DJ controls of the player offer two things that sound alike and are
 * not:
 *
 * * the **tempo** — how fast the music moves.  The music keeps its pitch,
 *   so a loop can be made to fit the beat of the track it is mixed with;
 * * the **pitch** — how high or low the music sounds.  The music keeps its
 *   tempo, so a melody can be transposed without changing how it is sung.
 *
 * The tempo is changed by a time-stretch.  The planning document suggests
 * a library such as Rubber Band or SoundTouch for it; the application ships
 * without native libraries, so the stretch is carried out here with a phase
 * vocoder:
 *
 * 1. the recording is cut into overlapping frames and each frame is turned
 *    into its spectrum;
 * 2. the phase of every frequency is carried forward at the speed the music
 *    is to move at, which keeps the frequencies — and therefore the pitch —
 *    exactly as they were; and
 * 3. the frames are put back together at the new spacing.
 *
 * The pitch is changed by playing the recording faster and then stretching
 * it back to its original length: the sound comes out higher, and the
 * stretch keeps the music moving at its own tempo.
 */

import { hannWindow, inverseTransform, transform } from "./fft";

/** The length of one frame of the transform, in samples. */
const FRAME_SIZE = 2048;

/** How far one frame is moved when the recording is stretched. */
const SYNTHESIS_HOP = FRAME_SIZE / 4;

/**
 * Play a recording at another speed.
 *
 * The result is shorter when the ratio is above one and longer when it is
 * below one.  The pitch follows the speed: the recording sounds higher when
 * it is shorter, exactly as a record sounds when it is played faster.
 */
export function resample(samples: Float32Array<ArrayBufferLike>, ratio: number): Float32Array<ArrayBufferLike> {
  if (!(ratio > 0)) throw new Error("The ratio must be positive.");
  if (Math.abs(ratio - 1) < 1e-9) return samples.slice();
  const length = Math.max(1, Math.round(samples.length / ratio));
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const position = index * ratio;
    const lower = Math.floor(position);
    const fraction = position - lower;
    const first = samples[lower] ?? 0;
    const second = samples[lower + 1] ?? first;
    output[index] = first + (second - first) * fraction;
  }
  return output;
}

/**
 * Stretch a recording without changing its pitch.
 *
 * The rate is the speed the result is played at: a rate of 1.1 makes the
 * recording ten per cent shorter, and a rate of 0.9 makes it ten per cent
 * longer.  The pitch is left exactly as it was.
 */
export function timeStretch(
  samples: Float32Array<ArrayBufferLike>,
  rate: number,
): Float32Array<ArrayBufferLike> {
  if (!(rate > 0)) throw new Error("The rate must be positive.");
  if (Math.abs(rate - 1) < 1e-9) return samples.slice();
  if (samples.length < FRAME_SIZE * 2) return resample(samples, 1);

  const analysisHop = SYNTHESIS_HOP * rate;
  const bins = FRAME_SIZE / 2;
  const window = hannWindow(FRAME_SIZE);
  const outputLength = Math.ceil(samples.length / rate) + FRAME_SIZE;
  const output = new Float32Array(outputLength);
  const weights = new Float32Array(outputLength);

  let previousPhase = new Float32Array(bins);
  const synthesisPhase = new Float32Array(bins);

  const real = new Float32Array(FRAME_SIZE);
  const imaginary = new Float32Array(FRAME_SIZE);
  const magnitudes = new Float32Array(bins);
  const phases = new Float32Array(bins);

  let frame = 0;
  for (let position = 0; position + FRAME_SIZE <= samples.length; position += analysisHop) {
    // The spectrum of the frame.
    for (let index = 0; index < FRAME_SIZE; index += 1) {
      real[index] = (samples[position + index] ?? 0) * window[index];
      imaginary[index] = 0;
    }
    transform(real, imaginary);
    for (let bin = 0; bin < bins; bin += 1) {
      magnitudes[bin] = Math.hypot(real[bin], imaginary[bin]);
      phases[bin] = Math.atan2(imaginary[bin], real[bin]);
    }

    // Carry the phase of every frequency forward at the new speed.  The
    // difference between the phase that was expected and the phase that
    // was found is the true frequency of the tone, and it is carried
    // forward at that frequency — which is what keeps the pitch.
    for (let bin = 0; bin < bins; bin += 1) {
      const expected = previousPhase[bin] ?? 0;
      const omega = (2 * Math.PI * bin) / FRAME_SIZE;
      let deviation = (phases[bin] ?? 0) - expected - omega * analysisHop;
      // The deviation is wrapped into a single turn, so that a phase that
      // has gone round does not throw the frequency out.
      deviation -= 2 * Math.PI * Math.round(deviation / (2 * Math.PI));
      const trueFrequency = omega + deviation / analysisHop;
      synthesisPhase[bin] = (synthesisPhase[bin] ?? 0) + trueFrequency * SYNTHESIS_HOP;
    }

    // The frame is put back together with the new phases.
    for (let bin = 0; bin < bins; bin += 1) {
      const magnitude = magnitudes[bin] ?? 0;
      const phase = synthesisPhase[bin] ?? 0;
      const cosine = Math.cos(phase);
      const sine = Math.sin(phase);
      real[bin] = magnitude * cosine;
      imaginary[bin] = magnitude * sine;
      if (bin > 0) {
        real[FRAME_SIZE - bin] = magnitude * cosine;
        imaginary[FRAME_SIZE - bin] = -magnitude * sine;
      }
    }
    real[0] = magnitudes[0] ?? 0;
    imaginary[0] = 0;
    real[bins] = 0;
    imaginary[bins] = 0;
    inverseTransform(real, imaginary);

    // The frame is laid over the ones that are already there.
    const synthesisPosition = frame * SYNTHESIS_HOP;
    for (let index = 0; index < FRAME_SIZE; index += 1) {
      const sample = real[index] ?? 0;
      output[synthesisPosition + index] += sample * window[index];
      weights[synthesisPosition + index] += window[index] * window[index];
    }

    previousPhase = phases.slice();
    frame += 1;
  }

  const length = Math.min(outputLength, frame * SYNTHESIS_HOP + FRAME_SIZE);
  const result = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const weight = weights[index];
    result[index] = weight > 1e-6 ? output[index] / weight : 0;
  }
  return result;
}

/**
 * Move a recording up or down the scale without changing its tempo.
 *
 * The number is in semitones: twelve is an octave, one is a semitone.
 */
export function pitchShift(
  samples: Float32Array<ArrayBufferLike>,
  semitones: number,
): Float32Array<ArrayBufferLike> {
  if (Math.abs(semitones) < 1e-9) return samples.slice();
  const ratio = Math.pow(2, semitones / 12);
  const shifted = resample(samples, ratio);
  return timeStretch(shifted, 1 / ratio);
}

/**
 * Move a recording up or down the scale and change its tempo at the same
 * time — the order the planning document asks for.
 */
export function transpose(
  samples: Float32Array<ArrayBufferLike>,
  semitones: number,
  tempoRatio: number,
): Float32Array<ArrayBufferLike> {
  const stretched =
    Math.abs(tempoRatio - 1) < 1e-9
      ? samples.slice()
      : timeStretch(samples, tempoRatio);
  return pitchShift(stretched, semitones);
}

/** The average of two channels, which is what most of the analysis wants. */
export function toMono(channels: Float32Array<ArrayBufferLike>[]): Float32Array<ArrayBufferLike> {
  if (channels.length === 0) return new Float32Array(0);
  const length = channels[0]?.length ?? 0;
  const output = new Float32Array(length);
  for (const channel of channels) {
    for (let index = 0; index < length; index += 1) {
      output[index] += (channel[index] ?? 0) / channels.length;
    }
  }
  return output;
}
