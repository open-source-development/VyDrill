/**
 * The Downloader screen (architecture §7.3).
 *
 * Workflow: paste a URL -> inspect -> review metadata and available formats ->
 * choose a quality / container / profile -> set the destination -> enqueue.
 *
 * Only formats the source actually reports are offered, and only containers
 * the installed FFmpeg can mux are enabled. Source stream selection is always
 * distinguished from conversion.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  Download,
  Film,
  Info,
  Music,
} from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  EmptyState,
  Input,
  Label,
  Select,
  Skeleton,
  cn,
} from "@/components/ui";
import { DurationChip, UrlInput } from "@/components/JobBits";
import { api, isDesktop } from "@/services/ipc";
import { formatBytes, formatBitrate, truncate } from "@/lib/format";
import type {
  AudioFormatSpec,
  JobConfig,
  MediaFormat,
  MediaInfo,
  Profile,
  Settings,
} from "@/types";

type Stage = "idle" | "inspecting" | "ready" | "error";

export function Downloader() {
  const [url, setUrl] = useState("");
  const [stage, setStage] = useState<Stage>("idle");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [outputAudioFormats, setOutputAudioFormats] = useState<Record<string, AudioFormatSpec>>({});
  const [videoContainers, setVideoContainers] = useState<string[]>([]);
  const [enqueueing, setEnqueueing] = useState(false);
  const [enqueued, setEnqueued] = useState<string | null>(null);

  // Selection state.
  const [profileKey, setProfileKey] = useState<string>("");
  const [videoFormatId, setVideoFormatId] = useState<string>("");
  const [audioFormatId, setAudioFormatId] = useState<string>("");
  const [container, setContainer] = useState<string>("");
  const [outputFormat, setOutputFormat] = useState<string>("");
  const [audioBitrate, setAudioBitrate] = useState<string>("");
  const [outputDir, setOutputDir] = useState<string>("");
  const [filenameTemplate, setFilenameTemplate] = useState<string>("{title}.{ext}");
  const [embedThumbnail, setEmbedThumbnail] = useState(false);
  const [writeSubs, setWriteSubs] = useState(false);

  // Load settings, profiles and capabilities on mount.
  useEffect(() => {
    void (async () => {
      try {
        const [settingsResult, profilesResult, capsResult] = await Promise.all([
          api.getSettings(),
          api.listProfiles(),
          api.capabilities(),
        ]);
        setSettings(settingsResult.settings);
        setProfiles(profilesResult.profiles);
        setOutputAudioFormats(capsResult.audio_formats);
        setVideoContainers(capsResult.video_containers);
        setOutputDir(settingsResult.settings.output_dir);
        setFilenameTemplate(settingsResult.settings.filename_template);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    })();
  }, []);

  const inspect = useCallback(async () => {
    const target = url.trim();
    if (!target) return;

    setStage("inspecting");
    setError(null);
    setEnqueued(null);

    try {
      const result = await api.discover(target);
      if (result.kind === "playlist") {
        setError(
          "That URL is a playlist. Open the Playlist screen to choose individual items.",
        );
        setStage("error");
        return;
      }
      const media = result.media!;
      setInfo(media);

      // Default to the highest available quality.
      const bestVideo = [...media.formats]
        .filter((f) => f.kind === "VIDEO" || f.kind === "VIDEO_ONLY")
        .sort((a, b) => (b.height ?? 0) - (a.height ?? 0))[0];
      const bestAudio = [...media.formats]
        .filter((f) => f.kind === "AUDIO" || f.kind === "AUDIO_ONLY")
        .sort((a, b) => (b.abr ?? 0) - (a.abr ?? 0))[0];

      setVideoFormatId(bestVideo?.format_id ?? "");
      setAudioFormatId(bestAudio?.format_id ?? "");
      setContainer("mp4");
      setOutputFormat("");
      setAudioBitrate("");
      setProfileKey("");
      setStage("ready");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStage("error");
    }
  }, [url]);

  const applyProfile = useCallback(
    (key: string) => {
      setProfileKey(key);
      const profile = profiles.find((p) => p.key === key);
      if (!profile || !info) return;

      if (profile.audio_only) {
        setVideoFormatId("");
        setOutputFormat(profile.audio_format ?? "mp3");
        setAudioBitrate(profile.audio_bitrate ?? "");
        setContainer("");
        return;
      }

      const maxHeight = profile.max_height ?? Infinity;
      const video = [...info.formats]
        .filter((f) => (f.kind === "VIDEO" || f.kind === "VIDEO_ONLY") && (f.height ?? 0) <= maxHeight)
        .sort((a, b) => (b.height ?? 0) - (a.height ?? 0))[0];
      const audio = [...info.formats]
        .filter((f) => f.kind === "AUDIO" || f.kind === "AUDIO_ONLY")
        .sort((a, b) => (b.abr ?? 0) - (a.abr ?? 0))[0];

      if (video) setVideoFormatId(video.format_id);
      if (audio) setAudioFormatId(audio.format_id);
      setContainer(profile.container ?? "mp4");
      setOutputFormat("");
    },
    [info, profiles],
  );

  const enqueue = useCallback(async () => {
    if (!info) return;
    setEnqueueing(true);
    setError(null);

    const audioOnly = !videoFormatId && Boolean(outputFormat);
    const config: JobConfig = {
      url: info.url || url.trim(),
      output_dir: outputDir,
      filename_template: filenameTemplate,
      container: audioOnly ? null : container || null,
      video_format_id: videoFormatId || null,
      audio_format_id: audioFormatId || null,
      processing_mode: audioOnly
        ? "AUDIO_EXTRACT"
        : videoFormatId && audioFormatId
          ? "MERGE"
          : "DIRECT",
      audio_format: audioOnly ? outputFormat || null : null,
      audio_bitrate: audioOnly ? audioBitrate || null : null,
      video_codec: null,
      video_height: null,
      fps: null,
      embed_thumbnail: embedThumbnail,
      embed_metadata: settings?.embed_metadata ?? true,
      embed_subtitles: false,
      subtitle_langs: [],
      write_subs: writeSubs,
      playlist: false,
      playlist_items: [],
      overwrite: settings?.collision_policy ?? "ask",
      limit_rate: settings?.bandwidth_limit ?? null,
      proxy: settings?.proxy ?? null,
      cookies_from_browser: settings?.cookies_from_browser ?? null,
      extra: {},
    };

    try {
      const result = await api.createJob(config, { title: info.title });
      setEnqueued(result.job_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setEnqueueing(false);
    }
  }, [
    info,
    url,
    outputDir,
    filenameTemplate,
    container,
    videoFormatId,
    audioFormatId,
    outputFormat,
    audioBitrate,
    embedThumbnail,
    writeSubs,
    settings,
  ]);

  const videoFormats = useMemo(
    () =>
      (info?.formats ?? [])
        .filter((f) => f.kind === "VIDEO" || f.kind === "VIDEO_ONLY")
        .sort((a, b) => (b.height ?? 0) - (a.height ?? 0)),
    [info],
  );

  const sourceAudioFormats = useMemo(
    () =>
      (info?.formats ?? [])
        .filter((f) => f.kind === "AUDIO" || f.kind === "AUDIO_ONLY")
        .sort((a, b) => (b.abr ?? 0) - (a.abr ?? 0)),
    [info],
  );

  const selectedVideo = videoFormats.find((f) => f.format_id === videoFormatId);
  const selectedAudio = sourceAudioFormats.find((f) => f.format_id === audioFormatId);
  const willMerge = Boolean(videoFormatId && audioFormatId && selectedVideo?.kind === "VIDEO_ONLY");
  const isAudioOnly = !videoFormatId && Boolean(outputFormat);

  /** A human-readable preview of the filename that will be produced. */
  const filenamePreview = (() => {
    const extension = isAudioOnly ? outputFormat || "mp3" : container || "mp4";
    return (filenameTemplate || "{title}.{ext}")
      .replace("{title}", info?.title ?? "")
      .replace("{creator}", info?.creator ?? "")
      .replace("{quality}", `${selectedVideo?.height ?? ""}p`)
      .replace("{height}", String(selectedVideo?.height ?? ""))
      .replace("{date}", new Date().toISOString().slice(0, 10))
      .replace("{upload_date}", info?.upload_date ?? "")
      .replace("{index}", "1")
      .replace("{id}", info?.source_key ?? "")
      .replace("{ext}", extension);
  })();

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-6">
      {/* -- URL entry -- */}
      <Card>
        <CardBody>
          <UrlInput
            value={url}
            onChange={setUrl}
            onSubmit={inspect}
            disabled={stage === "inspecting"}
            error={stage === "error" ? error : null}
            hint="VyDrill only downloads content you own or are permitted to download."
          />
        </CardBody>
      </Card>

      {stage === "inspecting" ? (
        <Card>
          <CardBody className="space-y-3">
            <Skeleton className="h-5 w-64" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-4/5" />
            <Skeleton className="h-24 w-full" />
          </CardBody>
        </Card>
      ) : null}

      {stage === "ready" && info ? (
        <>
          {/* -- Metadata -- */}
          <Card>
            <div className="flex gap-4 p-5">
              {info.thumbnail ? (
                <img
                  src={info.thumbnail}
                  alt=""
                  className="h-24 w-40 shrink-0 rounded-lg object-cover"
                  onError={(event) => {
                    event.currentTarget.style.display = "none";
                  }}
                />
              ) : null}
              <div className="min-w-0 flex-1">
                <h2 className="truncate text-base font-semibold">{info.title}</h2>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                  {info.creator ? <span>{info.creator}</span> : null}
                  <DurationChip seconds={info.duration} />
                  {info.extractor ? <span>via {info.extractor}</span> : null}
                </div>
                {info.description ? (
                  <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-muted">
                    {truncate(info.description, 240)}
                  </p>
                ) : null}
              </div>
            </div>
          </Card>

          {/* -- Profiles -- */}
          {profiles.length > 0 ? (
            <Card>
              <CardHeader
                title="Smart profile"
                description="Applies a policy to the available source streams."
              />
              <CardBody>
                <div className="flex flex-wrap gap-2">
                  {profiles.map((profile) => (
                    <button
                      key={profile.key}
                      type="button"
                      onClick={() => applyProfile(profile.key)}
                      className={cn(
                        "rounded-lg border px-3 py-2 text-left transition-colors",
                        profileKey === profile.key
                          ? "border-primary bg-primary-soft"
                          : "border-border bg-surface hover:bg-surface-sunken",
                      )}
                    >
                      <p className="text-xs font-medium">{profile.name}</p>
                      <p className="mt-0.5 max-w-56 text-[10px] leading-snug text-muted">
                        {profile.description}
                      </p>
                    </button>
                  ))}
                </div>
              </CardBody>
            </Card>
          ) : null}

          {/* -- Format selection -- */}
          <Card>
            <CardHeader
              title="Quality and format"
              description="Only streams the source actually provides are listed."
            />
            <CardBody className="space-y-5">
              {/* Audio-only toggle */}
              <div className="flex items-center justify-between rounded-lg border border-border px-3.5 py-2.5">
                <div className="flex items-center gap-2.5">
                  <Music className="size-4 text-muted" aria-hidden />
                  <div>
                    <p className="text-sm font-medium">Audio only</p>
                    <p className="text-[11px] text-muted">
                      Extract the audio stream without the video
                    </p>
                  </div>
                </div>
                <Checkbox
                  id="audio-only"
                  checked={isAudioOnly}
                  onChange={(event) => {
                    if (event.target.checked) {
                      setVideoFormatId("");
                      setOutputFormat(outputFormat || "mp3");
                    } else {
                      setOutputFormat("");
                      setVideoFormatId(videoFormats[0]?.format_id ?? "");
                    }
                  }}
                  label=""
                  className="[&>label]:hidden"
                />
              </div>

              {/* Video stream */}
              {!isAudioOnly ? (
                <div>
                  <Label hint={`${videoFormats.length} available`}>Video quality</Label>
                  {videoFormats.length === 0 ? (
                    <Alert tone="warning" icon={<AlertTriangle className="size-4" />}>
                      The source did not report any video streams for this item.
                    </Alert>
                  ) : (
                    <div className="max-h-64 space-y-1 overflow-y-auto pr-1">
                      {videoFormats.map((format) => (
                        <FormatOption
                          key={format.format_id}
                          format={format}
                          selected={format.format_id === videoFormatId}
                          onSelect={() => {
                            setVideoFormatId(format.format_id);
                            setProfileKey("");
                          }}
                        />
                      ))}
                    </div>
                  )}
                </div>
              ) : null}

              {/* Audio stream */}
              {!isAudioOnly && sourceAudioFormats.length > 0 ? (
                <div>
                  <Label hint={`${sourceAudioFormats.length} available`}>
                    Audio track {willMerge ? "(merged with video)" : ""}
                  </Label>
                  <div className="max-h-48 space-y-1 overflow-y-auto pr-1">
                    {sourceAudioFormats.map((format) => (
                      <FormatOption
                        key={format.format_id}
                        format={format}
                        selected={format.format_id === audioFormatId}
                        onSelect={() => {
                          setAudioFormatId(format.format_id);
                          setProfileKey("");
                        }}
                      />
                    ))}
                  </div>
                </div>
              ) : null}

              {/* Output settings */}
              <div className="grid gap-4 sm:grid-cols-2">
                {isAudioOnly ? (
                  <>
                    <div>
                      <Label>Output format</Label>
                      <Select
                        value={outputFormat}
                        onChange={(event) => {
                          setOutputFormat(event.target.value);
                          const spec = outputAudioFormats[event.target.value];
                          setAudioBitrate(spec?.default_bitrate ?? "");
                        }}
                      >
                        <option value="">Select a format…</option>
                        {Object.entries(outputAudioFormats).map(([key, spec]) => (
                          <option key={key} value={key}>
                            {spec.label}
                            {spec.lossless ? " — lossless" : spec.max_bitrate ? ` · up to ${spec.max_bitrate} kbps` : ""}
                          </option>
                        ))}
                      </Select>
                      {outputFormat && outputAudioFormats[outputFormat]?.note ? (
                        <p className="mt-1.5 text-[11px] text-muted">
                          {outputAudioFormats[outputFormat].note}
                        </p>
                      ) : null}
                    </div>

                    {outputAudioFormats[outputFormat] && !outputAudioFormats[outputFormat].lossless ? (
                      <div>
                        <Label hint="kbps">Bitrate</Label>
                        <Select
                          value={audioBitrate}
                          onChange={(event) => setAudioBitrate(event.target.value)}
                        >
                          <option value="">Default</option>
                          {outputAudioFormats[outputFormat].bitrates.map((rate) => (
                            <option key={rate} value={rate}>
                              {rate} kbps
                            </option>
                          ))}
                        </Select>
                      </div>
                    ) : null}
                  </>
                ) : (
                  <div>
                    <Label hint="container">Output container</Label>
                    <Select
                      value={container}
                      onChange={(event) => {
                        setContainer(event.target.value);
                        setProfileKey("");
                      }}
                    >
                      {videoContainers.map((name) => (
                        <option key={name} value={name}>
                          {name.toUpperCase()}
                        </option>
                      ))}
                    </Select>
                  </div>
                )}

                <div>
                  <Label>Output folder</Label>
                  <Input
                    value={outputDir}
                    onChange={(event) => setOutputDir(event.target.value)}
                    placeholder="/path/to/downloads"
                    spellCheck={false}
                  />
                  {!isDesktop() ? (
                    <p className="mt-1.5 text-[11px] text-muted">
                      Folder picking is available in the desktop app.
                    </p>
                  ) : null}
                </div>

                <div className="sm:col-span-2">
                  <Label hint="{title}, {creator}, {quality}, {date}, {index}">
                    Filename template
                  </Label>
                  <Input
                    value={filenameTemplate}
                    onChange={(event) => setFilenameTemplate(event.target.value)}
                    spellCheck={false}
                  />
                  <p className="mt-1.5 text-[11px] text-muted">
                    Preview:{" "}
                    <span className="font-mono">{filenamePreview}</span>
                  </p>
                </div>
              </div>

              {/* Extras */}
              <div className="space-y-2.5 border-t border-border pt-4">
                <Checkbox
                  label="Embed thumbnail"
                  description="Writes the source thumbnail into the output file's cover art."
                  checked={embedThumbnail}
                  onChange={(event) => setEmbedThumbnail(event.target.checked)}
                />
                <Checkbox
                  label="Download subtitles"
                  description="Saves subtitles as a separate sidecar file when the source offers them."
                  checked={writeSubs}
                  onChange={(event) => setWriteSubs(event.target.checked)}
                />
              </div>

              {/* Processing summary */}
              <div className="flex items-start gap-2.5 rounded-lg border border-border bg-surface-sunken px-3.5 py-3">
                <Info className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
                <div className="text-[11px] leading-relaxed text-muted">
                  {isAudioOnly ? (
                    <>
                      The best available audio stream will be extracted and encoded to{" "}
                      <strong className="text-text">
                        {(outputAudioFormats[outputFormat]?.label ?? outputFormat).toUpperCase()}
                      </strong>
                      {audioBitrate ? ` at ${audioBitrate} kbps` : ""}. The video stream is
                      discarded.
                    </>
                  ) : willMerge ? (
                    <>
                      Separate video ({selectedVideo?.quality_label}) and audio (
                      {selectedAudio?.quality_label}) streams will be downloaded and{" "}
                      <strong className="text-text">merged</strong> into {container.toUpperCase()}
                      . Streams are copied without re-encoding where the container allows it.
                    </>
                  ) : (
                    <>
                      A single combined stream will be downloaded directly as{" "}
                      <strong className="text-text">{container.toUpperCase()}</strong>. No
                      re-encoding is performed.
                    </>
                  )}
                </div>
              </div>

              {enqueued ? (
                <Alert tone="success" icon={<Check className="size-4" />}>
                  Added to the queue. Track progress on the Queue screen.
                </Alert>
              ) : null}
              {error ? (
                <Alert tone="error" icon={<AlertTriangle className="size-4" />}>
                  {error}
                </Alert>
              ) : null}
            </CardBody>
          </Card>

          {/* -- Enqueue -- */}
          <div className="flex items-center justify-between gap-4 pb-4">
            <p className="text-[11px] text-muted">
              {selectedVideo?.height ? `${selectedVideo.height}p source quality` : "Audio only"}
              {selectedVideo?.fps && selectedVideo.fps >= 50
                ? ` · ${Math.round(selectedVideo.fps)} fps`
                : ""}
            </p>
            <Button
              size="lg"
              onClick={enqueue}
              loading={enqueueing}
              disabled={!outputDir || (isAudioOnly ? !outputFormat : !videoFormatId)}
              icon={<Download className="size-4" aria-hidden />}
            >
              Add to queue
            </Button>
          </div>
        </>
      ) : null}

      {stage === "idle" ? (
        <Card>
          <EmptyState
            icon={<Film className="size-5" aria-hidden />}
            title="Nothing inspected yet"
            description="Paste a YouTube video or playlist URL above to see its available qualities, codecs and sizes. VyDrill shows only what the source genuinely offers."
          />
        </Card>
      ) : null}
    </div>
  );
}

/** One selectable source format. */
function FormatOption({
  format,
  selected,
  onSelect,
}: {
  format: MediaFormat;
  selected: boolean;
  onSelect: () => void;
}) {
  const size = format.filesize ?? format.filesize_approx;

  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={cn(
        "flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors",
        selected
          ? "border-primary bg-primary-soft"
          : "border-border bg-surface hover:bg-surface-sunken",
      )}
    >
      <span
        className={cn(
          "flex size-4 shrink-0 items-center justify-center rounded-full border",
          selected ? "border-primary bg-primary text-primary-foreground" : "border-border-strong",
        )}
      >
        {selected ? <Check className="size-2.5" aria-hidden /> : null}
      </span>

      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="text-xs font-medium">{format.quality_label}</span>
          {format.resolution ? (
            <span className="font-mono text-[10px] text-muted">{format.resolution}</span>
          ) : null}
          {format.fps && format.fps > 30 ? (
            <span className="text-[10px] text-muted">{Math.round(format.fps)} fps</span>
          ) : null}
          {format.kind === "VIDEO_ONLY" ? (
            <Badge tone="info" className="px-1.5 py-0 text-[10px]">
              video only
            </Badge>
          ) : null}
          {format.kind === "AUDIO_ONLY" ? (
            <Badge tone="info" className="px-1.5 py-0 text-[10px]">
              audio only
            </Badge>
          ) : null}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted">
          {format.vcodec ? <span>{format.vcodec}</span> : null}
          {format.acodec && format.kind !== "AUDIO_ONLY" ? <span>{format.acodec}</span> : null}
          {format.abr ? <span>{formatBitrate(format.abr * 1000)}</span> : null}
          {format.vbr ? <span>{formatBitrate(format.vbr)}</span> : null}
          {format.ext ? <span className="uppercase">{format.ext}</span> : null}
          {size ? <span>{formatBytes(size)}</span> : null}
          {format.format_note ? <span>{format.format_note}</span> : null}
        </span>
      </span>
    </button>
  );
}
