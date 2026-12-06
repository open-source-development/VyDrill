/**
 * The Fourier transform the music engine is built on.
 *
 * Everything the engine measures — the tempo, the beat, the note, the key,
 * the chords and the separated stems — is read out of the spectrum of the
 * sound.  The transform here is a plain iterative radix-2 fast Fourier
 * transform: it works on typed arrays, allocates nothing per call and runs
 * on every device the application supports, including the old WebViews.
 */

/** The smallest power of two that is at least `size`. */
export function nextPowerOfTwo(size: number): number {
  let power = 1;
  while (power < size) power *= 2;
  return power;
}

/**
 * Transform a complex signal in place.
 *
 * The signal is given as two arrays — the real and the imaginary part — so
 * the caller never has to build an object for every frame.
 */
export function transform(real: Float32Array<ArrayBufferLike>, imaginary: Float32Array<ArrayBufferLike>): void {
  const size = real.length;
  if (size !== imaginary.length) {
    throw new Error("The real and the imaginary part must have the same length.");
  }
  if (size <= 1) return;
  if ((size & (size - 1)) !== 0) {
    throw new Error("The transform needs a power of two.");
  }

  // Rearrange the samples into bit-reversed order.
  for (let index = 1, reversed = 0; index < size; index += 1) {
    let bit = size >> 1;
    for (; reversed & bit; bit >>= 1) reversed ^= bit;
    reversed ^= bit;
    if (index < reversed) {
      const realValue = real[index];
      real[index] = real[reversed];
      real[reversed] = realValue;
      const imaginaryValue = imaginary[index];
      imaginary[index] = imaginary[reversed];
      imaginary[reversed] = imaginaryValue;
    }
  }

  // Work through the butterflies, smallest stage first.
  for (let length = 2; length <= size; length <<= 1) {
    const angle = (-2 * Math.PI) / length;
    const stepReal = Math.cos(angle);
    const stepImaginary = Math.sin(angle);
    const half = length >> 1;
    for (let start = 0; start < size; start += length) {
      let factorReal = 1;
      let factorImaginary = 0;
      for (let offset = 0; offset < half; offset += 1) {
        const even = start + offset;
        const odd = even + half;
        const oddReal = real[odd] * factorReal - imaginary[odd] * factorImaginary;
        const oddImaginary = real[odd] * factorImaginary + imaginary[odd] * factorReal;
        real[odd] = real[even] - oddReal;
        imaginary[odd] = imaginary[even] - oddImaginary;
        real[even] += oddReal;
        imaginary[even] += oddImaginary;
        const nextReal = factorReal * stepReal - factorImaginary * stepImaginary;
        factorImaginary = factorReal * stepImaginary + factorImaginary * stepReal;
        factorReal = nextReal;
      }
    }
  }
}

/** A Hann window, which spreads each frame's energy evenly across its bins. */
export function hannWindow(size: number): Float32Array {
  const window = new Float32Array(size);
  if (size === 1) {
    window[0] = 1;
    return window;
  }
  for (let index = 0; index < size; index += 1) {
    window[index] = 0.5 * (1 - Math.cos((2 * Math.PI * index) / size));
  }
  return window;
}

/**
 * The magnitude of every bin of one frame.
 *
 * Only the first half of the spectrum is returned: the other half is the
 * mirror image and carries no new information.
 */
export function magnitudeSpectrum(
  samples: Float32Array<ArrayBufferLike>,
  window: Float32Array<ArrayBufferLike>,
): Float32Array {
  const size = window.length;
  const real = new Float32Array(size);
  const imaginary = new Float32Array(size);
  for (let index = 0; index < size; index += 1) {
    real[index] = (samples[index] ?? 0) * window[index];
  }
  transform(real, imaginary);
  const bins = size >> 1;
  const magnitudes = new Float32Array(bins);
  for (let bin = 0; bin < bins; bin += 1) {
    magnitudes[bin] = Math.hypot(real[bin], imaginary[bin]);
  }
  return magnitudes;
}

/**
 * Transform a complex signal back, as it was.
 *
 * The transform above goes one way; this one comes back.  It is the same
 * work with the sign of the exponent turned round, which is done by
 * turning the signal inside out and dividing by its length.
 */
export function inverseTransform(
  real: Float32Array<ArrayBufferLike>,
  imaginary: Float32Array<ArrayBufferLike>,
): void {
  const size = real.length;
  if (size === 0) return;
  const turned = new Float32Array(size);
  for (let index = 0; index < size; index += 1) {
    turned[index] = -imaginary[index];
  }
  transform(real, turned);
  for (let index = 0; index < size; index += 1) {
    real[index] /= size;
    imaginary[index] = -turned[index] / size;
  }
}

/** A spectrum read out of a signal, one frame after the other. */
export interface Spectrogram {
  /** How many frames the signal was cut into. */
  frames: number;
  /** How many bins every frame carries. */
  bins: number;
  /** How many samples separate two frames. */
  hopSize: number;
  /** How many samples every frame covers. */
  windowSize: number;
  /** The magnitudes, frame after frame. */
  data: Float32Array<ArrayBufferLike>;
}

/**
 * Cut a signal into overlapping frames and take the spectrum of each.
 *
 * The last frame is padded with silence, so every frame has the same size
 * and the transform always has a power of two to work with.
 */
export function computeSpectrogram(
  samples: Float32Array<ArrayBufferLike>,
  windowSize = 2048,
  hopSize = 512,
): Spectrogram {
  if (hopSize <= 0) throw new Error("The hop must be at least one sample.");
  const bins = windowSize >> 1;
  const frames = Math.max(1, Math.ceil(Math.max(0, samples.length - windowSize) / hopSize) + 1);
  const data = new Float32Array(frames * bins);
  const window = hannWindow(windowSize);
  const frame = new Float32Array(windowSize);

  for (let index = 0; index < frames; index += 1) {
    const start = index * hopSize;
    const available = Math.max(0, Math.min(windowSize, samples.length - start));
    for (let offset = 0; offset < available; offset += 1) {
      frame[offset] = samples[start + offset];
    }
    for (let offset = available; offset < windowSize; offset += 1) {
      frame[offset] = 0;
    }
    const magnitudes = magnitudeSpectrum(frame, window);
    data.set(magnitudes, index * bins);
  }

  return { frames, bins, hopSize, windowSize, data };
}
