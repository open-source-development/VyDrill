/**
 * The Converter screen (architecture §7.3).
 *
 * Probes a local file with FFprobe and offers conversion, remux and audio
 * extraction targets. Estimates are only shown when they are defensible.
 *
 * Two things the screen has to get right:
 *
 * * a **codec** is not an **encoder** — the screen offers the codec keys the
 *   engine knows (``h264``, ``hevc``, ``vp9``) and the engine picks the
 *   encoder the installed FFmpeg actually has;
 * * only the containers and codecs this machine can really produce are
 *   offered, so a choice never fails at the last moment.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileVideo, FolderOpen, Waypoints } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  EmptyState,
  Label,
  Select,
  Skeleton,
  cn,
} from "@/components/ui";
import { PasteButton } from "@/components/PasteMenu";
import { usePasteMenu } from "@/hooks/usePasteMenu";
import { insertAtCaret } from "@/lib/clipboard";
import { api } from "@/services/ipc";
import { formatBitrate, formatBytes, formatDuration } from "@/lib/format";
import {
  bitrateAdvice,
  bitrateLabel,
  buildBitrateOptions,
  roundBitrate,
} from "@/lib/audio";
import type {
  AudioFormatSpec,
  JobConfig,
  MediaProbeResult,
  Settings,
  VideoCodecSpec,
  VideoContainerSpec,
} from "@/types";

type Operation = "transcode" | "remux" | "audio";

export function Converter() {
  const [path, setPath] = useState("");
  const pathRef = useRef<HTMLInputElement | null>(null);

  // The web view has no context menu of its own, so VyDrill supplies one.
  const pasteMenu = usePasteMenu();
  const [probe, setProbe] = useState<MediaProbeResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [operation, setOperation] = useState<Operation>("remux");
  const [container, setContainer] = useState("mp4");
  const [audioFormat, setAudioFormat] = useState("mp3");
  const [audioBitrate, setAudioBitrate] = useState("");
  const [videoCodec, setVideoCodec] = useState("h264");
  const [height, setHeight] = useState("");
  const [outputDir, setOutputDir] = useState("");
  const [audioFormats, setAudioFormats] = useState<Record<string, AudioFormatSpec>>({});
  const [containers, setContainers] = useState<VideoContainerSpec[]>([]);
  const [codecs, setCodecs] = useState<VideoCodecSpec[]>([]);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [enhance, setEnhance] = useState(false);

  useEffect(() => {
    void api
      .capabilities()
      .then((result) => {
        setAudioFormats(result.audio_formats);
        setContainers(result.video_containers);
        setCodecs(result.video_codecs);
        // The first audio format the machine can produce becomes the
        // default, together with the rate its encoder prefers.
        const first = Object.values(result.audio_formats)[0];
        if (first) {
          setAudioFormat((current) =>
            current in result.audio_formats ? current : Object.keys(result.audio_formats)[0],
          );
          setAudioBitrate((current) => current || first.default_bitrate || "");
        }
      })
      .catch(() => undefined);

    void api
      .getSettings()
      .then((r) => {
        setSettings(r.settings);
        setOutputDir(r.settings.output_dir);
      })
      .catch(() => undefined);
  }, []);

  /** The rate the chosen file carries, in kbps. */
  const sourceBitrate = roundBitrate(operation === "audio" ? probe?.bit_rate : null);

  /** The bitrate choices for the chosen output format. */
  const bitrateOptions = useMemo(() => {
    const spec = audioFormats[audioFormat];
    if (!spec) return [];
    return buildBitrateOptions(spec.bitrates, sourceBitrate);
  }, [audioFormats, audioFormat, sourceBitrate]);

  /** What the chosen bitrate actually does, said plainly. */
  const bitrateNote = useMemo(() => {
    const spec = audioFormats[audioFormat];
    if (!spec) return null;
    return bitrateAdvice(bitrateOptions, sourceBitrate, spec.lossless);
  }, [audioFormats, audioFormat, bitrateOptions, sourceBitrate]);

  /** The containers the installed FFmpeg can write. */
  const usableContainers = useMemo(
    () => containers.filter((spec) => spec.key !== "copy"),
    [containers],
  );

  /** The codecs the chosen container accepts and this machine can encode. */
  const usableCodecs = useMemo(() => {
    const containerSpec = usableContainers.find((spec) => spec.key === container);
    const allowed = containerSpec?.video_codecs;
    return codecs.filter((spec) => !allowed || allowed.includes(spec.key));
  }, [codecs, container, usableContainers]);

  // A codec the chosen container does not accept would fail at the last
  // moment, so the first usable one is chosen instead.
  useEffect(() => {
    if (usableCodecs.length === 0) return;
    if (!usableCodecs.some((spec) => spec.key === videoCodec)) {
      setVideoCodec(usableCodecs[0].key);
    }
  }, [usableCodecs, videoCodec]);

  /** The container the source file already uses. */
  const sourceExtension = useMemo(() => {
    if (!path) return "";
    const match = /\.([A-Za-z0-9]{1,5})$/.exec(path.trim());
    return match ? match[1].toLowerCase() : "";
  }, [path]);

  /**
   * Whether the source carries a picture at all.
   *
   * An audio file cannot be turned into a video: there is nothing to put in
   * the frame, and every player would show a black screen. The video
   * operations are therefore refused for such a file, and the audio one is
   * offered instead.
   */
  const hasVideo = useMemo(() => (probe?.video_streams.length ?? 0) > 0, [probe]);
  const hasAudio = useMemo(() => (probe?.audio_streams.length ?? 0) > 0, [probe]);

  // A file without a picture can only be turned into an audio file.
  useEffect(() => {
    if (!probe) return;
    if (!hasVideo && operation !== "audio") setOperation("audio");
  }, [hasVideo, operation, probe]);

  const sameContainer = operation === "remux" && sourceExtension === container;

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
    try {
      const result = await api.selectFile("Choose a media file", "media");
      if (result.path) await inspect(result.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [inspect]);

  const pickFolder = useCallback(async () => {
    try {
      const result = await api.selectDirectory("Choose the output folder");
      if (result.path) setOutputDir(result.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  /** The name the converted file will have. */
  const outputName = useMemo(() => {
    if (!probe) return "";
    const stem = probe.path.split(/[\\/]/).pop()?.replace(/\.[^.]+$/, "") || "output";
    const extension =
      operation === "audio" ? audioFormat : operation === "transcode" ? container : container;
    return `${stem}.${extension}`;
  }, [audioFormat, container, operation, probe]);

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
        audio_bitrate: operation === "audio" ? audioBitrate || null : null,
        audio_codec: null,
        audio_enhance: operation === "audio" && enhance ? "normalise" : null,
        audio_stream_index: 0,
        video_codec: operation === "transcode" ? videoCodec : null,
        video_height: operation === "transcode" && height ? Number(height) : null,
        fps: null,
        video_bitrate: null,
        crf: null,
        preset: null,
        custom_format: null,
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
  }, [
    probe,
    operation,
    container,
    audioFormat,
    audioBitrate,
    enhance,
    videoCodec,
    height,
    outputDir,
    settings,
  ]);

  return (
    <div className="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
      <Card>
        <CardHeader
          title="Source file"
          description="Choose a local file to inspect and convert."
        />
        <CardBody className="space-y-3">
          <div className="flex gap-2">
            <input
              ref={pathRef}
              value={path}
              onChange={(event) => setPath(event.target.value)}
              onContextMenu={(event) => pasteMenu.open(event, setPath)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && path.trim()) void inspect(path.trim());
              }}
              placeholder="/path/to/video.mp4"
              spellCheck={false}
              aria-label="Local file path"
              className="h-10 min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 font-mono text-xs text-text outline-none placeholder:text-muted/60 focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <PasteButton
              onPaste={(text) => {
                const field = pathRef.current;
                if (field) insertAtCaret(field, text, setPath);
              }}
            />
            <Button
              variant="outline"
              onClick={() => void pickFile()}
              icon={<FolderOpen className="size-4" aria-hidden />}
            >
              Browse
            </Button>
            <Button onClick={() => void inspect(path.trim())} disabled={!path.trim() || loading}>
              Inspect
            </Button>
          </div>
          {pasteMenu.menu}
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
                      {String(stream.pixel_format ?? stream.pix_fmt ?? "")
                        ? ` · ${String(stream.pixel_format ?? stream.pix_fmt)}`
                        : ""}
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
                <div className="grid gap-2 @2xl:grid-cols-3">
                  {(
                    [
                      { id: "remux", label: "Remux", hint: "No re-encoding" },
                      { id: "transcode", label: "Transcode", hint: "Re-encode video" },
                      { id: "audio", label: "Extract audio", hint: "Audio file only" },
                    ] as const
                  ).map((option) => {
                    // A file without a picture cannot become a video, and a
                    // file without sound cannot become an audio file.
                    const blocked =
                      (option.id === "audio" && !hasAudio) ||
                      (option.id !== "audio" && !hasVideo);
                    return (
                      <button
                        key={option.id}
                        type="button"
                        disabled={blocked}
                        aria-pressed={operation === option.id}
                        title={
                          blocked
                            ? option.id === "audio"
                              ? "This file has no audio track."
                              : "This file has no video track."
                            : undefined
                        }
                        onClick={() => setOperation(option.id)}
                        className={cn(
                          "rounded-lg border px-3 py-2.5 text-left",
                          blocked
                            ? "cursor-not-allowed border-border bg-surface-sunken opacity-50"
                            : operation === option.id
                              ? "border-primary bg-primary-soft"
                              : "border-border bg-surface transition-colors hover:bg-surface-sunken",
                        )}
                      >
                        <p className="text-xs font-medium">{option.label}</p>
                        <p className="mt-0.5 text-[10px] text-muted">
                          {blocked
                            ? option.id === "audio"
                              ? "no audio track"
                              : "no video track"
                            : option.hint}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid gap-4 @2xl:grid-cols-2">
                {operation !== "audio" ? (
                  <div>
                    <Label>Target container</Label>
                    <Select value={container} onChange={(event) => setContainer(event.target.value)}>
                      {usableContainers.map((spec) => (
                        <option key={spec.key} value={spec.key}>
                          {spec.label}
                        </option>
                      ))}
                    </Select>
                    {usableContainers.find((spec) => spec.key === container)?.note ? (
                      <p className="mt-1.5 text-[11px] text-muted">
                        {usableContainers.find((spec) => spec.key === container)?.note}
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {operation === "transcode" ? (
                  <>
                    <div>
                      <Label hint="the encoder is chosen for you">Video codec</Label>
                      <Select
                        value={videoCodec}
                        onChange={(event) => {
                          const next = event.target.value;
                          setVideoCodec(next);
                          // A copied stream cannot be resized, so the size is
                          // forgotten rather than sent along with it.
                          if (next === "copy") setHeight("");
                        }}
                      >
                        {usableCodecs.map((spec) => (
                          <option key={spec.key} value={spec.key}>
                            {spec.label}
                          </option>
                        ))}
                      </Select>
                      {usableCodecs.find((spec) => spec.key === videoCodec)?.note ? (
                        <p className="mt-1.5 text-[11px] text-muted">
                          {usableCodecs.find((spec) => spec.key === videoCodec)?.note}
                        </p>
                      ) : null}
                    </div>
                    <div>
                      <Label hint="blank = keep source" htmlFor="converter-resolution">
                        Resolution
                      </Label>
                      <Select
                        id="converter-resolution"
                        value={height}
                        disabled={videoCodec === "copy"}
                        onChange={(event) => setHeight(event.target.value)}
                      >
                        <option value="">Keep source</option>
                        {[2160, 1440, 1080, 720, 480, 360, 240, 144].map((h) => (
                          <option key={h} value={h}>
                            {h}p
                          </option>
                        ))}
                      </Select>
                      {videoCodec === "copy" ? (
                        <p className="mt-1.5 text-[11px] text-muted">
                          The size cannot be changed while the video is copied untouched — FFmpeg
                          cannot scale a stream it does not decode. Choose a codec to re-encode
                          with, or use Remux to keep the original size.
                        </p>
                      ) : null}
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
                          const next = event.target.value;
                          setAudioFormat(next);
                          setAudioBitrate(audioFormats[next]?.default_bitrate ?? "");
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
                        <Select
                          value={audioBitrate}
                          onChange={(event) => setAudioBitrate(event.target.value)}
                        >
                          <option value="">Default — the encoder's own choice</option>
                          {bitrateOptions.map((option) => (
                            <option key={option.rate} value={option.rate}>
                              {bitrateLabel(option)}
                            </option>
                          ))}
                        </Select>
                        {bitrateNote ? (
                          <p className="mt-1.5 text-[11px] text-muted">{bitrateNote}</p>
                        ) : null}
                      </div>
                    ) : null}
                    <div className="@2xl:col-span-2">
                      <Checkbox
                        label="Enhance the audio"
                        description="Levels the loudness to -14 LUFS, the target the streaming services use, so a quiet recording and a loud one end up at the same volume. The audio is re-encoded for it."
                        checked={enhance}
                        onChange={(event) => setEnhance(event.target.checked)}
                      />
                    </div>
                  </>
                ) : null}

                <div className={operation === "transcode" ? "" : "@2xl:col-span-2"}>
                  <Label htmlFor="converter-output-dir">Save the result to</Label>
                  <div className="flex flex-col gap-2 @3xl:flex-row">
                    <input
                      id="converter-output-dir"
                      value={outputDir}
                      onChange={(event) => setOutputDir(event.target.value)}
                      spellCheck={false}
                      placeholder="Choose the folder the result is written to"
                      aria-label="Output folder"
                      className="h-9 min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 font-mono text-xs text-text outline-none focus:border-primary focus:ring-2 focus:ring-primary/25"
                    />
                    <Button
                      variant="outline"
                      onClick={() => void pickFolder()}
                      icon={<FolderOpen className="size-4" aria-hidden />}
                    >
                      Choose folder…
                    </Button>
                  </div>
                  {!outputDir ? (
                    <p className="mt-1.5 text-[11px] text-muted">
                      A conversion needs a folder to write into. Pick one above.
                    </p>
                  ) : outputName ? (
                    <p className="mt-1.5 text-[11px] text-muted">
                      The result will be written as{" "}
                      <span className="break-all font-mono">{outputName}</span> in{" "}
                      <span className="break-all font-mono">{outputDir}</span>.
                    </p>
                  ) : null}
                </div>
              </div>

              {sameContainer ? (
                <Alert tone="info">
                  The source is already a {container.toUpperCase()} file. Remuxing into the same
                  container copies it without changing anything — choose another container, or
                  switch to Transcode to re-encode it.
                </Alert>
              ) : null}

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
                  disabled={!outputDir || !probe}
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
