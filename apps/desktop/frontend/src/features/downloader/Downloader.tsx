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
  FolderOpen,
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
import { api } from "@/services/ipc";
import { formatBytes, formatBitrate, truncate } from "@/lib/format";
import {
  bitrateAdvice,
  bitrateLabel,
  buildBitrateOptions,
  roundBitrate,
} from "@/lib/audio";
import type {
  AudioCodecSpec,
  AudioFormatSpec,
  JobConfig,
  MediaFormat,
  MediaInfo,
  Profile,
  Settings,
  VideoCodecSpec,
  VideoContainerSpec,
} from "@/types";

type Stage = "idle" | "inspecting" | "ready" | "error";

/** How the retrieved streams are turned into the final file. */
type Mode = "DIRECT" | "MERGE" | "REMUX" | "TRANSCODE" | "AUDIO_EXTRACT";

/**
 * The audio rates offered for a downloaded video.
 *
 * AAC is the audio codec every player understands, and it carries these
 * rates well. The list stops at 640 kbps: above that the file is much
 * bigger and the difference is inaudible.
 */
const VIDEO_AUDIO_RATES = ["128", "192", "256", "320", "640"];

export function Downloader() {
  const [url, setUrl] = useState("");
  const [stage, setStage] = useState<Stage>("idle");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [outputAudioFormats, setOutputAudioFormats] = useState<Record<string, AudioFormatSpec>>({});
  const [videoContainers, setVideoContainers] = useState<VideoContainerSpec[]>([]);
  const [videoCodecs, setVideoCodecs] = useState<VideoCodecSpec[]>([]);
  const [audioCodecs, setAudioCodecs] = useState<AudioCodecSpec[]>([]);
  const [enqueueing, setEnqueueing] = useState(false);
  const [enqueued, setEnqueued] = useState<string | null>(null);

  // Selection state.
  const [profileKey, setProfileKey] = useState<string>("");
  const [videoFormatId, setVideoFormatId] = useState<string>("");
  const [audioFormatId, setAudioFormatId] = useState<string>("");
  const [container, setContainer] = useState<string>("");
  const [outputFormat, setOutputFormat] = useState<string>("");
  const [audioBitrate, setAudioBitrate] = useState<string>("");
  const [enhanceAudio, setEnhanceAudio] = useState(false);
  const [outputDir, setOutputDir] = useState<string>("");
  const [filenameTemplate, setFilenameTemplate] = useState<string>("{title}.{ext}");
  const [embedThumbnail, setEmbedThumbnail] = useState(false);
  const [writeSubs, setWriteSubs] = useState(false);

  // Output processing state.
  const [mode, setMode] = useState<Mode>("DIRECT");
  const [videoCodec, setVideoCodec] = useState<string>("copy");
  const [audioCodec, setAudioCodec] = useState<string>("copy");
  const [videoHeight, setVideoHeight] = useState<string>("");
  const [fps, setFps] = useState<string>("");
  const [crf, setCrf] = useState<string>("");
  const [videoBitrate, setVideoBitrate] = useState<string>("");
  const [customFormat, setCustomFormat] = useState<string>("");
  const [showAdvanced, setShowAdvanced] = useState(false);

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
        setVideoCodecs(capsResult.video_codecs ?? []);
        setAudioCodecs(capsResult.audio_codecs ?? []);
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
      setContainer(videoContainers[0]?.key ?? "mp4");
      setOutputFormat("");
      setAudioBitrate("");
      setProfileKey("");
      setMode("DIRECT");
      setVideoCodec("copy");
      setAudioCodec("copy");
      setVideoHeight("");
      setFps("");
      setCrf("");
      setVideoBitrate("");
      setCustomFormat("");
      setStage("ready");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStage("error");
    }
  }, [url, videoContainers]);

  /**
   * Choose the folder the download is written into.
   *
   * The folder the user names becomes the default one, so the next
   * download does not have to be told where to go. The operating system's
   * own Downloads folder is the starting point, for the same reason.
   */
  const pickFolder = useCallback(async () => {
    try {
      const result = await api.selectDirectory("Choose the download folder");
      if (!result.path) return;
      setOutputDir(result.path);
      const updated = await api.updateSettings({ output_dir: result.path });
      setSettings(updated.settings);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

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

  /**
   * What happens to the sound of a downloaded video.
   *
   * The picture is copied over untouched in every case; only the sound is
   * ever re-encoded. The note is said here rather than at the bottom of
   * the summary so that the summary never says "no re-encoding" while the
   * sound is being levelled and carried at a new rate.
   */
  const audioNote = useMemo(() => {
    if (isAudioOnly) return "";
    if (enhanceAudio && audioBitrate) {
      return ` The sound is levelled to -14 LUFS and carried at ${audioBitrate} kbps ` +
        "(AAC, re-encoded); the picture is copied over untouched.";
    }
    if (enhanceAudio) {
      return " The sound is levelled to -14 LUFS (AAC, re-encoded); the picture is " +
        "copied over untouched.";
    }
    if (audioBitrate) {
      return ` The sound is carried at ${audioBitrate} kbps (AAC, re-encoded); the ` +
        "picture is copied over untouched.";
    }
    return "";
  }, [isAudioOnly, enhanceAudio, audioBitrate]);

  /**
   * The rate the source itself carries.
   *
   * The selected track knows its own rate; when no track is picked the best
   * one the source offers is the reference, because that is what VyDrill
   * will fetch.
   */
  const sourceBitrate = useMemo(() => {
    const chosen = selectedAudio ?? sourceAudioFormats[0];
    return roundBitrate(chosen?.abr);
  }, [selectedAudio, sourceAudioFormats]);

  /** The bitrate choices for the chosen output format. */
  const bitrateOptions = useMemo(() => {
    const spec = outputAudioFormats[outputFormat];
    if (!spec) return [];
    return buildBitrateOptions(spec.bitrates, sourceBitrate);
  }, [outputAudioFormats, outputFormat, sourceBitrate]);

  /** What the chosen bitrate actually does, said plainly. */
  const bitrateNote = useMemo(() => {
    const spec = outputAudioFormats[outputFormat];
    if (!spec) return null;
    return bitrateAdvice(bitrateOptions, sourceBitrate, spec.lossless);
  }, [outputAudioFormats, outputFormat, bitrateOptions, sourceBitrate]);

  const enqueue = useCallback(async () => {
    if (!info) return;
    setEnqueueing(true);
    setError(null);

    const audioOnly = !videoFormatId && Boolean(outputFormat);
    const processingMode: Mode = audioOnly
      ? "AUDIO_EXTRACT"
      : mode === "REMUX" || mode === "TRANSCODE"
        ? mode
        : willMerge
          ? "MERGE"
          : "DIRECT";

    const config: JobConfig = {
      url: info.url || url.trim(),
      output_dir: outputDir,
      filename_template: filenameTemplate,
      container: audioOnly ? null : container || null,
      video_format_id: videoFormatId || null,
      audio_format_id: audioFormatId || null,
      processing_mode: processingMode,
      audio_format: audioOnly ? outputFormat || null : null,
      audio_bitrate: audioBitrate || null,
      audio_codec: audioOnly ? null : audioCodec || "copy",
      audio_enhance: enhanceAudio ? "normalise" : null,
      audio_stream_index: 0,
      video_codec: processingMode === "TRANSCODE" ? videoCodec || "copy" : null,
      video_height: processingMode === "TRANSCODE" && videoHeight ? Number(videoHeight) : null,
      fps: processingMode === "TRANSCODE" && fps ? Number(fps) : null,
      video_bitrate:
        processingMode === "TRANSCODE" && videoBitrate ? videoBitrate : null,
      crf: processingMode === "TRANSCODE" && crf ? Number(crf) : null,
      preset: null,
      custom_format: customFormat.trim() || null,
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
      // The folder the download was told to use becomes the default one,
      // so the next single download goes there without being asked.
      if (outputDir && outputDir !== settings?.output_dir) {
        const updated = await api.updateSettings({ output_dir: outputDir });
        setSettings(updated.settings);
      }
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
    enhanceAudio,
    audioCodec,
    videoCodec,
    videoHeight,
    fps,
    crf,
    videoBitrate,
    customFormat,
    mode,
    willMerge,
    embedThumbnail,
    writeSubs,
    settings,
  ]);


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
    <div className="mx-auto max-w-5xl space-y-4 p-4 sm:p-6">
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
            <div className="flex gap-4 p-4 sm:p-5">
              {info.thumbnail ? (
                <img
                  src={info.thumbnail}
                  alt=""
                  className="h-20 w-28 shrink-0 rounded-lg object-cover @3xl:h-24 @3xl:w-40"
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
                    <div className="max-h-[min(16rem,35dvh)] space-y-1 overflow-y-auto overscroll-contain pr-1">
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
                  <div className="max-h-[min(12rem,30dvh)] space-y-1 overflow-y-auto overscroll-contain pr-1">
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
              <div className="grid gap-4 @2xl:grid-cols-2">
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
                        checked={enhanceAudio}
                        onChange={(event) => setEnhanceAudio(event.target.checked)}
                      />
                    </div>
                  </>
                ) : (
                  <>
                    <div>
                      <Label hint="how the file is produced">Processing</Label>
                      <Select
                        value={mode}
                        onChange={(event) => {
                          setMode(event.target.value as Mode);
                          setProfileKey("");
                        }}
                      >
                        <option value="DIRECT">Keep the source stream (no conversion)</option>
                        <option value="MERGE">Merge the best video and audio streams</option>
                        <option value="REMUX">Copy into another container (no re-encode)</option>
                        <option value="TRANSCODE">Re-encode to a codec of your choice</option>
                      </Select>
                    </div>

                    <div>
                      <Label hint="container">Output container</Label>
                      <Select
                        value={container}
                        onChange={(event) => {
                          setContainer(event.target.value);
                          setProfileKey("");
                        }}
                      >
                        {videoContainers.map((spec) => (
                          <option key={spec.key} value={spec.key}>
                            {spec.label}
                          </option>
                        ))}
                      </Select>
                      {container ? (
                        <p className="mt-1.5 text-[11px] text-muted">
                          {videoContainers.find((c) => c.key === container)?.note}
                        </p>
                      ) : null}
                    </div>

                    {/*
                      The audio of a downloaded video can be improved in the
                      same way an audio-only file can: levelled to the
                      streaming target, and carried at a higher rate than
                      the source offers. Only the audio is re-encoded — the
                      picture is copied over untouched.
                    */}
                    <div className="@2xl:col-span-2">
                      <Label hint="kbps">Audio quality</Label>
                      <Select
                        value={audioBitrate}
                        onChange={(event) => setAudioBitrate(event.target.value)}
                      >
                        <option value="">Keep the source's own audio (no re-encode)</option>
                        {VIDEO_AUDIO_RATES.map((rate) => (
                          <option key={rate} value={rate}>
                            {rate} kbps — AAC, re-encoded
                          </option>
                        ))}
                      </Select>
                      <p className="mt-1.5 text-[11px] text-muted">
                        {sourceBitrate
                          ? `The source carries ${sourceBitrate} kbps. A higher rate is ` +
                            "produced by re-encoding the audio: the file is bigger, not better — " +
                            "a lossy re-encode cannot restore detail the source never had."
                          : "A rate is produced by re-encoding the audio. The picture is copied over untouched."}
                      </p>
                    </div>

                    <div className="@2xl:col-span-2">
                      <Checkbox
                        label="Enhance the audio"
                        description="Levels the loudness to -14 LUFS, the target the streaming services use, so a quiet recording and a loud one end up at the same volume. The audio is re-encoded for it."
                        checked={enhanceAudio}
                        onChange={(event) => setEnhanceAudio(event.target.checked)}
                      />
                    </div>
                  </>
                )}

                <div>
                  <Label hint="your default — change it in Settings">Output folder</Label>
                  <Input
                    value={outputDir}
                    onChange={(event) => setOutputDir(event.target.value)}
                    placeholder="/path/to/downloads"
                    spellCheck={false}
                  />
                  <Button
                    variant="outline"
                    className="mt-2 shrink-0"
                    onClick={() => void pickFolder()}
                    icon={<FolderOpen className="size-4" aria-hidden />}
                  >
                    Browse
                  </Button>
                  <p className="mt-1.5 text-[11px] text-muted">
                    The download goes here. Pick a folder once and it is used from then
                    on — the operating system's own Downloads folder is the starting
                    point.
                  </p>
                </div>

                <div className="@2xl:col-span-2">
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
                    <span className="break-all font-mono">{filenamePreview}</span>
                  </p>
                </div>
              </div>

              {/* Transcode settings */}
              {mode === "TRANSCODE" && !isAudioOnly ? (
                <div className="grid gap-4 @2xl:grid-cols-2">
                  <div>
                    <Label hint="codec">Video codec</Label>
                    <Select
                      value={videoCodec}
                      onChange={(event) => setVideoCodec(event.target.value)}
                    >
                      {videoCodecs.map((spec) => (
                        <option key={spec.key} value={spec.key}>
                          {spec.label}
                          {spec.encoder ? ` — ${spec.encoder}` : ""}
                        </option>
                      ))}
                    </Select>
                    {videoCodecs.find((c) => c.key === videoCodec)?.note ? (
                      <p className="mt-1.5 text-[11px] text-muted">
                        {videoCodecs.find((c) => c.key === videoCodec)?.note}
                      </p>
                    ) : null}
                  </div>

                  <div>
                    <Label hint="codec">Audio codec</Label>
                    <Select
                      value={audioCodec}
                      onChange={(event) => setAudioCodec(event.target.value)}
                    >
                      {audioCodecs.map((spec) => (
                        <option key={spec.key} value={spec.key}>
                          {spec.label}
                          {spec.encoder ? ` — ${spec.encoder}` : ""}
                        </option>
                      ))}
                    </Select>
                  </div>

                  <div>
                    <Label hint="pixels">Height</Label>
                    <Select value={videoHeight} onChange={(event) => setVideoHeight(event.target.value)}>
                      <option value="">Keep source height</option>
                      {[2160, 1440, 1080, 720, 480, 360, 240].map((height) => (
                        <option key={height} value={height}>
                          {height}p
                        </option>
                      ))}
                    </Select>
                  </div>

                  <div>
                    <Label hint="frames per second">Frame rate</Label>
                    <Select value={fps} onChange={(event) => setFps(event.target.value)}>
                      <option value="">Keep source frame rate</option>
                      {["24", "25", "30", "50", "60"].map((rate) => (
                        <option key={rate} value={rate}>
                          {rate} fps
                        </option>
                      ))}
                    </Select>
                  </div>

                  <div>
                    <Label hint="0 = best quality">Constant quality (CRF)</Label>
                    <Input
                      value={crf}
                      onChange={(event) => setCrf(event.target.value.replace(/[^0-9]/g, ""))}
                      inputMode="numeric"
                      placeholder="e.g. 23"
                    />
                  </div>

                  <div>
                    <Label hint="e.g. 8M">Video bitrate</Label>
                    <Input
                      value={videoBitrate}
                      onChange={(event) => setVideoBitrate(event.target.value)}
                      placeholder="e.g. 8M"
                      spellCheck={false}
                    />
                  </div>
                </div>
              ) : null}

              {/* Advanced: raw format selector */}
              <div className="border-t border-border pt-4">
                <button
                  type="button"
                  onClick={() => setShowAdvanced((value) => !value)}
                  aria-expanded={showAdvanced}
                  className="text-[11px] font-medium text-primary hover:underline"
                >
                  {showAdvanced ? "Hide" : "Show"} advanced format selector
                </button>
                {showAdvanced ? (
                  <div className="mt-2 space-y-1.5">
                    <Label hint="yt-dlp format selector">Custom format selector</Label>
                    <Input
                      value={customFormat}
                      onChange={(event) => setCustomFormat(event.target.value)}
                      placeholder="bestvideo[height<=1080]+bestaudio"
                      spellCheck={false}
                    />
                    <p className="text-[11px] text-muted">
                      A raw yt-dlp selector, for example{" "}
                      <span className="font-mono">{"bv*[height<=1080]+ba"}</span>. When it is
                      set, it overrides the stream selection above.
                    </p>
                  </div>
                ) : null}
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
                  {customFormat.trim() ? (
                    <>
                      The source will be fetched with the custom selector{" "}
                      <span className="break-all font-mono text-text">{customFormat.trim()}</span>. This
                      overrides the stream selection above.
                    </>
                  ) : isAudioOnly ? (
                    <>
                      The best available audio stream will be extracted and encoded to{" "}
                      <strong className="text-text">
                        {(outputAudioFormats[outputFormat]?.label ?? outputFormat).toUpperCase()}
                      </strong>
                      {audioBitrate ? ` at ${audioBitrate} kbps` : ""}. The video stream is
                      discarded.
                      {audioBitrate && sourceBitrate && Number(audioBitrate) > sourceBitrate ? (
                        <>
                          {" "}
                          That rate is above the source's own {sourceBitrate} kbps, so the audio
                          is re-encoded: the file is bigger, and no detail the source did not
                          have can come back. Choose FLAC or WAV to keep every bit.
                        </>
                      ) : null}
                    </>
                  ) : mode === "TRANSCODE" ? (
                    <>
                      The selected streams will be re-encoded to{" "}
                      <strong className="text-text">
                        {(videoCodecs.find((c) => c.key === videoCodec)?.label ?? videoCodec).toUpperCase()}
                      </strong>{" "}
                      in a {container.toUpperCase()} container
                      {videoHeight ? ` at ${videoHeight}p` : ""}
                      {crf ? ` with quality CRF ${crf}` : ""}. Re-encoding takes longer and
                      cannot restore detail the source did not contain.
                    </>
                  ) : mode === "REMUX" ? (
                    <>
                      The selected streams will be copied into a{" "}
                      <strong className="text-text">{container.toUpperCase()}</strong> container
                      without re-encoding. Quality is unchanged; the container has to support
                      the source codecs.
                      {audioNote}
                    </>
                  ) : willMerge ? (
                    <>
                      Separate video ({selectedVideo?.quality_label}) and audio (
                      {selectedAudio?.quality_label}) streams will be downloaded and{" "}
                      <strong className="text-text">merged</strong> into {container.toUpperCase()}
                      . Streams are copied without re-encoding where the container allows it.
                      {audioNote}
                    </>
                  ) : (
                    <>
                      A single combined stream will be downloaded directly as{" "}
                      <strong className="text-text">{container.toUpperCase()}</strong>.
                      {audioNote || " No re-encoding is performed."}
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
              disabled={
                !outputDir ||
                (isAudioOnly ? !outputFormat : !videoFormatId && !customFormat.trim())
              }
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
