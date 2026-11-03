/**
 * The Converter screen (architecture §7.3).
 *
 * Probes a local file with FFprobe and offers conversion, remux and audio
 * extraction targets. Estimates are only shown when they are defensible.
 */

import { useCallback, useState } from "react";
import { FileVideo, FolderOpen, Waypoints } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Label,
  Select,
  Skeleton,
} from "@/components/ui";
import { api, isDesktop } from "@/services/ipc";
import { formatBitrate, formatBytes, formatDuration } from "@/lib/format";
import type { AudioFormatSpec, JobConfig, MediaProbeResult, Settings } from "@/types";

type Operation = "transcode" | "remux" | "audio";

export function Converter() {
  const [path, setPath] = useState("");
  const [probe, setProbe] = useState<MediaProbeResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [operation, setOperation] = useState<Operation>("remux");
  const [container, setContainer] = useState("mp4");
  const [audioFormat, setAudioFormat] = useState("mp3");
  const [audioBitrate, setAudioBitrate] = useState("320");
  const [videoCodec, setVideoCodec] = useState("libx264");
  const [height, setHeight] = useState("");
  const [outputDir, setOutputDir] = useState("");
  const [audioFormats, setAudioFormats] = useState<Record<string, AudioFormatSpec>>({});
  const [settings, setSettings] = useState<Settings | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  void api.capabilities().then((r) => setAudioFormats(r.audio_formats)).catch(() => {});
  void api.getSettings().then((r) => {
    setSettings(r.settings);
    setOutputDir(r.settings.output_dir);
  }).catch(() => {});

  const inspect = useCallback(async (target: string) => {
    setLoading(true);
    setError(null);
    setSubmitted(false);
    try {
      const { probe: result } = await api.probe(target);
      setProbe(result);
      setPath(target);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setProbe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  const pickFile = useCallback(async () => {
    if (!isDesktop()) {
      setError("File picking is available in the desktop app. Enter a path manually here.");
      return;
    }
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const selection = await open({
        multiple: false,
        filters: [
          {
            name: "Media",
            extensions: ["mp4", "mkv", "webm", "mov", "avi", "mpg", "flv", "mp3", "m4a", "wav", "flac", "opus", "ogg"],
          },
        ],
      });
      if (typeof selection === "string") await inspect(selection);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [inspect]);

  const convert = useCallback(async () => {
    if (!probe) return;
    setSubmitting(true);
    setError(null);
    try {
      const config: JobConfig = {
        url: `file://${probe.path}`,
        output_dir: outputDir,
        filename_template: "{title}.{ext}",
        container: operation === "audio" ? null : container,
        video_format_id: null,
        audio_format_id: null,
        processing_mode:
          operation === "audio" ? "AUDIO_EXTRACT" : operation === "remux" ? "REMUX" : "TRANSCODE",
        audio_format: operation === "audio" ? audioFormat : null,
        audio_bitrate: operation === "audio" ? audioBitrate : null,
        video_codec: operation === "transcode" ? videoCodec : null,
        video_height: operation === "transcode" && height ? Number(height) : null,
        fps: null,
        embed_thumbnail: false,
        embed_metadata: settings?.embed_metadata ?? true,
        embed_subtitles: false,
        subtitle_langs: [],
        write_subs: false,
        playlist: false,
        playlist_items: [],
        overwrite: settings?.collision_policy ?? "ask",
        limit_rate: null,
        proxy: null,
        cookies_from_browser: null,
        extra: { local_source: probe.path, conversion: true },
      };

      await api.convert(probe.path, config);
      setSubmitted(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  }, [probe, operation, container, audioFormat, audioBitrate, videoCodec, height, outputDir, settings]);

  return (
    <div className="mx-auto max-w-4xl space-y-4 p-6">
      <Card>
        <CardHeader
          title="Source file"
          description="Choose a local file to inspect and convert."
        />
        <CardBody className="space-y-3">
          <div className="flex gap-2">
            <input
              value={path}
              onChange={(event) => setPath(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && path.trim()) void inspect(path.trim());
              }}
              placeholder="/path/to/video.mp4"
              spellCheck={false}
              aria-label="Local file path"
              className="h-10 min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 font-mono text-xs text-text outline-none placeholder:text-muted/60 focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <Button variant="outline" onClick={() => void pickFile()} icon={<FolderOpen className="size-4" aria-hidden />}>
              Browse
            </Button>
            <Button onClick={() => void inspect(path.trim())} disabled={!path.trim() || loading}>
              Inspect
            </Button>
          </div>
          {error ? <Alert tone="error">{error}</Alert> : null}
        </CardBody>
      </Card>

      {loading ? (
        <Card>
          <CardBody className="space-y-2">
            <Skeleton className="h-5 w-52" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-3/4" />
          </CardBody>
        </Card>
      ) : null}

      {probe ? (
        <>
          <Card>
            <CardHeader title="Source details" description="Read from FFprobe." />
            <CardBody className="space-y-2.5 text-xs">
              <div className="flex flex-wrap gap-2">
                <Badge tone="primary">{probe.format_name ?? "unknown"}</Badge>
                {probe.width && probe.height ? (
                  <Badge tone="neutral">
                    {probe.width}x{probe.height}
                  </Badge>
                ) : null}
                <Badge tone="neutral">{formatDuration(probe.duration)}</Badge>
                <Badge tone="neutral">{formatBytes(probe.size_bytes)}</Badge>
                {probe.bit_rate ? (
                  <Badge tone="neutral">{formatBitrate(probe.bit_rate)}</Badge>
                ) : null}
              </div>

              {probe.video_streams.length > 0 ? (
                <div className="rounded-lg border border-border p-3">
                  <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted">
                    Video streams
                  </p>
                  {probe.video_streams.map((stream, index) => (
                    <p key={index} className="font-mono text-[11px] text-muted">
                      {String(stream.codec_name ?? "?")} · {String(stream.width ?? "?")}x
                      {String(stream.height ?? "?")} · {String(stream.fps ?? "?")} fps
                      {stream.pix_fmt ? ` · ${String(stream.pix_fmt)}` : ""}
                    </p>
                  ))}
                </div>
              ) : null}

              {probe.audio_streams.length > 0 ? (
                <div className="rounded-lg border border-border p-3">
                  <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted">
                    Audio streams
                  </p>
                  {probe.audio_streams.map((stream, index) => (
                    <p key={index} className="font-mono text-[11px] text-muted">
                      {String(stream.codec_name ?? "?")} · {String(stream.sample_rate ?? "?")} Hz
                      {stream.channels ? ` · ${String(stream.channels)} ch` : ""}
                      {stream.language ? ` · ${String(stream.language)}` : ""}
                    </p>
                  ))}
                </div>
              ) : null}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Conversion" description="Choose what to produce." />
            <CardBody className="space-y-4">
              <div>
                <Label>Operation</Label>
                <div className="grid gap-2 sm:grid-cols-3">
                  {(
                    [
                      { id: "remux", label: "Remux", hint: "No re-encoding" },
                      { id: "transcode", label: "Transcode", hint: "Re-encode video" },
                      { id: "audio", label: "Extract audio", hint: "Audio file only" },
                    ] as const
                  ).map((option) => (
                    <button
                      key={option.id}
                      type="button"
                      onClick={() => setOperation(option.id)}
                      className={
                        operation === option.id
                          ? "rounded-lg border border-primary bg-primary-soft px-3 py-2.5 text-left"
                          : "rounded-lg border border-border bg-surface px-3 py-2.5 text-left transition-colors hover:bg-surface-sunken"
                      }
                    >
                      <p className="text-xs font-medium">{option.label}</p>
                      <p className="mt-0.5 text-[10px] text-muted">{option.hint}</p>
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                {operation === "remux" ? (
                  <div>
                    <Label>Target container</Label>
                    <Select value={container} onChange={(event) => setContainer(event.target.value)}>
                      {["mp4", "mkv", "webm", "mov", "avi"].map((name) => (
                        <option key={name} value={name}>
                          {name.toUpperCase()}
                        </option>
                      ))}
                    </Select>
                  </div>
                ) : null}

                {operation === "transcode" ? (
                  <>
                    <div>
                      <Label>Video codec</Label>
                      <Select value={videoCodec} onChange={(event) => setVideoCodec(event.target.value)}>
                        <option value="libx264">H.264 / AVC (libx264)</option>
                        <option value="libx265">H.265 / HEVC (libx265)</option>
                        <option value="libvpx-vp9">VP9 (libvpx-vp9)</option>
                        <option value="libsvtav1">AV1 (libsvtav1)</option>
                      </Select>
                    </div>
                    <div>
                      <Label hint="blank = keep source">Resolution</Label>
                      <Select value={height} onChange={(event) => setHeight(event.target.value)}>
                        <option value="">Keep source</option>
                        {[2160, 1440, 1080, 720, 480, 360, 240, 144].map((h) => (
                          <option key={h} value={h}>
                            {h}p
                          </option>
                        ))}
                      </Select>
                    </div>
                  </>
                ) : null}

                {operation === "audio" ? (
                  <>
                    <div>
                      <Label>Audio format</Label>
                      <Select
                        value={audioFormat}
                        onChange={(event) => {
                          setAudioFormat(event.target.value);
                          setAudioBitrate(audioFormats[event.target.value]?.default_bitrate ?? "");
                        }}
                      >
                        {Object.entries(audioFormats).map(([key, spec]) => (
                          <option key={key} value={key}>
                            {spec.label}
                          </option>
                        ))}
                      </Select>
                    </div>
                    {audioFormats[audioFormat] && !audioFormats[audioFormat].lossless ? (
                      <div>
                        <Label hint="kbps">Bitrate</Label>
                        <Select value={audioBitrate} onChange={(event) => setAudioBitrate(event.target.value)}>
                          <option value="">Default</option>
                          {audioFormats[audioFormat].bitrates.map((rate) => (
                            <option key={rate} value={rate}>
                              {rate} kbps
                            </option>
                          ))}
                        </Select>
                      </div>
                    ) : null}
                  </>
                ) : null}

                <div>
                  <Label>Output folder</Label>
                  <input
                    value={outputDir}
                    onChange={(event) => setOutputDir(event.target.value)}
                    spellCheck={false}
                    className="h-9 w-full rounded-lg border border-border bg-surface px-3 font-mono text-xs text-text outline-none focus:border-primary focus:ring-2 focus:ring-primary/25"
                  />
                </div>
              </div>

              {operation === "transcode" ? (
                <Alert tone="warning">
                  Transcoding decodes and re-encodes the video. Quality may change slightly and
                  the process is CPU-intensive. Use Remux when the target container accepts the
                  existing codecs.
                </Alert>
              ) : null}

              {submitted ? (
                <Alert tone="success">Conversion queued. Track it on the Queue screen.</Alert>
              ) : null}

              <div className="flex justify-end">
                <Button
                  onClick={convert}
                  loading={submitting}
                  disabled={!outputDir}
                  icon={<Waypoints className="size-4" aria-hidden />}
                >
                  Add conversion to queue
                </Button>
              </div>
            </CardBody>
          </Card>
        </>
      ) : null}

      {!probe && !loading ? (
        <Card>
          <EmptyState
            icon={<FileVideo className="size-5" aria-hidden />}
            title="No file selected"
            description="Choose a local media file to inspect its streams and convert it. VyDrill uses FFprobe to read the source and FFmpeg to write the result."
          />
        </Card>
      ) : null}
    </div>
  );
}
