/** Formatting helpers shared across the UI. */

/** Format a byte count with binary units. */
export function formatBytes(bytes: number | null | undefined, decimals = 1): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return "—";
  if (bytes === 0) return "0 B";

  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  const exponent = Math.min(
    units.length - 1,
    Math.floor(Math.log(Math.abs(bytes)) / Math.log(1024)),
  );
  const value = bytes / 1024 ** exponent;
  return `${value.toFixed(exponent === 0 ? 0 : decimals)} ${units[exponent]}`;
}

/** Format a duration in seconds as `H:MM:SS` or `M:SS`. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  if (seconds < 0) return "—";

  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;

  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

/** Format a transfer speed. */
export function formatSpeed(bytesPerSecond: number | null | undefined): string {
  if (!bytesPerSecond || bytesPerSecond <= 0) return "—";
  return `${formatBytes(bytesPerSecond, 1)}/s`;
}

/** Format an estimated time remaining. */
export function formatEta(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds) || seconds < 0) {
    return "Calculating";
  }
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${hours}h ${minutes}m`;
}

/** Format a relative time such as "3 minutes ago". */
export function formatRelativeTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return "—";
  const delta = Date.now() / 1000 - epochSeconds;
  const abs = Math.abs(delta);

  if (abs < 45) return "just now";
  if (abs < 3600) return `${Math.round(abs / 60)}m ${delta >= 0 ? "ago" : "from now"}`;
  if (abs < 86400) return `${Math.round(abs / 3600)}h ${delta >= 0 ? "ago" : "from now"}`;
  if (abs < 604800) return `${Math.round(abs / 86400)}d ${delta >= 0 ? "ago" : "from now"}`;

  return new Date(epochSeconds * 1000).toLocaleDateString();
}

/** Format an absolute timestamp. */
export function formatDateTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return "—";
  return new Date(epochSeconds * 1000).toLocaleString();
}

/** Format a bitrate in kbps. */
export function formatBitrate(bitsPerSecond: number | null | undefined): string {
  if (!bitsPerSecond) return "—";
  if (bitsPerSecond >= 1_000_000) {
    return `${(bitsPerSecond / 1_000_000).toFixed(1)} Mbps`;
  }
  return `${Math.round(bitsPerSecond / 1000)} kbps`;
}

/** Estimate the output size from a bitrate and duration. */
export function estimateSize(
  bitrate: number | null | undefined,
  duration: number | null | undefined,
): string {
  if (!bitrate || !duration) return "Size unavailable";
  return formatBytes((bitrate / 8) * duration);
}

/** Truncate a string with an ellipsis. */
export function truncate(value: string, max = 60): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

/** Human-readable label for a processing mode. */
export function processingModeLabel(mode: string): string {
  const labels: Record<string, string> = {
    DIRECT: "Direct download",
    MERGE: "Merge streams",
    REMUX: "Remux (no re-encode)",
    TRANSCODE: "Transcode",
    AUDIO_EXTRACT: "Audio extraction",
  };
  return labels[mode] ?? mode;
}
