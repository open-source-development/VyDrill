/**
 * Choosing an audio bitrate.
 *
 * A source rarely offers every bitrate a codec can carry. YouTube offers a
 * handful of audio tracks — usually around 130 kbps for the ordinary ones —
 * and nothing above that. The user still wants a 320 kbps or a 640 kbps
 * file, and VyDrill can produce one: the audio is **re-encoded** at the
 * rate that was asked for.
 *
 * Two things have to be said plainly, and this module is where both of them
 * are said:
 *
 * * A **lossy** re-encode above the source's bitrate does not bring back
 *   detail the source never had. It produces a bigger file at the same
 *   quality. The genuine way to keep every bit of the original is a
 *   **lossless** format — FLAC or WAV.
 * * A rate the source itself carries is not an enhancement: it is what the
 *   source already holds.
 *
 * The options therefore carry the source's own rate alongside the ladder
 * the installed FFmpeg can really deliver, so the user can see both the
 * starting point and the ceiling.
 */

/** One entry of the bitrate dropdown. */
export interface BitrateOption {
  /** The rate, in kbps. */
  rate: string;
  /** Whether the source itself carries this rate. */
  source: boolean;
  /** Whether the rate is above what the source carries. */
  enhanced: boolean;
}

/**
 * Round a source bitrate to a whole number of kbps.
 *
 * The rates a source reports are rarely round — 129.796 kbps is what a
 * 130 kbps track really measures — and the ladder is built from round
 * numbers.
 */
export function roundBitrate(bitrate: number | null | undefined): number | null {
  if (bitrate === null || bitrate === undefined) return null;
  if (!Number.isFinite(bitrate) || bitrate <= 0) return null;
  return Math.round(bitrate);
}

/**
 * Build the bitrate choices for a format.
 *
 * Args:
 *   ladder: The rates the installed FFmpeg can deliver for this format.
 *   sourceBitrate: The rate the source itself carries, in kbps.
 *
 * Returns:
 *   The choices, lowest first. The source's own rate is included even when
 *   it is not on the ladder, so the user can see what they started with.
 */
export function buildBitrateOptions(
  ladder: string[],
  sourceBitrate: number | null | undefined,
): BitrateOption[] {
  const source = roundBitrate(sourceBitrate);
  const rates = new Set<string>();
  for (const rate of ladder) {
    const value = Number(rate);
    if (Number.isFinite(value) && value > 0) rates.add(String(value));
  }
  if (source !== null) rates.add(String(source));

  return [...rates]
    .map(Number)
    .sort((a, b) => a - b)
    .map((rate) => ({
      rate: String(rate),
      source: source !== null && rate === source,
      enhanced: source !== null && rate > source,
    }));
}

/**
 * The sentence shown under the bitrate dropdown.
 *
 * It says what the choice actually does, in the terms the user cares
 * about: whether the file is bigger than the source, and whether anything
 * was gained.
 */
export function bitrateAdvice(
  options: BitrateOption[],
  sourceBitrate: number | null | undefined,
  lossless: boolean,
): string | null {
  if (lossless) {
    return "Lossless: every bit of the original is kept. The file is larger, and nothing is lost.";
  }
  const source = roundBitrate(sourceBitrate);
  if (source === null) {
    return "A rate above the source's is produced by re-encoding the audio.";
  }
  const higher = options.filter((option) => option.enhanced).length;
  if (higher === 0) {
    return `The source carries ${source} kbps. Every rate below it is produced by re-encoding, and a lower rate cannot hold more than the source has.`;
  }
  return `The source carries ${source} kbps. A higher rate is produced by re-encoding: the file is bigger, not better — a lossy re-encode cannot restore detail the source never had. FLAC or WAV keeps every bit.`;
}

/**
 * The label of one bitrate option.
 */
export function bitrateLabel(option: BitrateOption): string {
  if (option.source) return `${option.rate} kbps — the source's own rate`;
  if (option.enhanced) return `${option.rate} kbps — enhanced (re-encoded)`;
  return `${option.rate} kbps`;
}
