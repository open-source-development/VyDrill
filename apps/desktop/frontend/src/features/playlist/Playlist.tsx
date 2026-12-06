/**
 * The Playlist screen (architecture §7.3, §12.4).
 *
 * Discovers a playlist, lets the user select all, none, individual items or a
 * range, and enqueues the selection as a parent job with ordered children.
 * Each item keeps its own status so failed items can be retried alone.
 */

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckSquare,
  Download,
  FolderOpen,
  ListVideo,
  Square,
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
} from "@/components/ui";
import { DurationChip, UrlInput } from "@/components/JobBits";
import { api } from "@/services/ipc";
import { formatDuration } from "@/lib/format";
import type { JobConfig, PlaylistEntry, PlaylistInfo, Profile, Settings } from "@/types";

export function Playlist() {
  const [url, setUrl] = useState("");
  const [playlist, setPlaylist] = useState<PlaylistInfo | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [enqueueing, setEnqueueing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);
  /** The folder the items are being written into, for the shortcut. */
  const [resultFolder, setResultFolder] = useState<string | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [profileKey, setProfileKey] = useState("best");
  const [outputDir, setOutputDir] = useState("");
  const [template, setTemplate] = useState("{index}. {title}.{ext}");

  useEffect(() => {
    void api.getSettings().then((r) => {
      setSettings(r.settings);
      setOutputDir(r.settings.output_dir);
      setTemplate(r.settings.filename_template);
    });
    void api.listProfiles().then((r) => setProfiles(r.profiles));
  }, []);

  const discover = useCallback(async () => {
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const { playlist: info } = await api.discoverPlaylist(url.trim());
      setPlaylist(info);
      setSelected(new Set(info.entries.map((entry) => entry.source_key)));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setPlaylist(null);
    } finally {
      setLoading(false);
    }
  }, [url]);

  const toggle = (key: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const selectAll = () => {
    if (!playlist) return;
    setSelected(new Set(playlist.entries.map((entry) => entry.source_key)));
  };

  const selectNone = () => setSelected(new Set());

  const selectRange = () => {
    if (!playlist) return;
    setSelected(new Set(playlist.entries.slice(0, 10).map((entry) => entry.source_key)));
  };

  /**
   * Choose the folder the items are written into.
   *
   * A playlist is many files, so naming where they go each time is worth
   * doing. The folder is not made the default — a single video uses the
   * one the user chose in Settings.
   */
  const pickFolder = useCallback(async () => {
    try {
      const result = await api.selectDirectory("Choose the download folder");
      if (result.path) setOutputDir(result.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  const enqueue = useCallback(async () => {
    if (!playlist) return;
    setEnqueueing(true);
    setError(null);
    try {
      const config: JobConfig = {
        url: playlist.url,
        output_dir: outputDir,
        filename_template: template,
        container: null,
        video_format_id: null,
        audio_format_id: null,
        processing_mode: "DIRECT",
        audio_format: null,
        audio_bitrate: null,
        audio_codec: null,
        audio_enhance: null,
        audio_stream_index: 0,
        video_codec: null,
        video_height: null,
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
        playlist: true,
        playlist_items: Array.from(selected),
        overwrite: settings?.collision_policy ?? "ask",
        limit_rate: settings?.bandwidth_limit ?? null,
        proxy: settings?.proxy ?? null,
        cookies_from_browser: settings?.cookies_from_browser ?? null,
        extra: {},
      };

      const response = await api.enqueuePlaylist(playlist.url, config, Array.from(selected), {
        profile: profileKey || undefined,
      });
      setResult(`${response.total} item${response.total === 1 ? "" : "s"} added to the queue.`);
      setResultFolder(outputDir);
      setPlaylist(null);
      setSelected(new Set());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setEnqueueing(false);
    }
  }, [playlist, selected, outputDir, template, profileKey, settings]);

  const totalDuration = playlist?.entries.reduce((sum, entry) => sum + (entry.duration ?? 0), 0) ?? 0;

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-4 sm:p-6">
      <Card>
        <CardBody>
          <UrlInput
            value={url}
            onChange={setUrl}
            onSubmit={discover}
            disabled={loading}
            error={error}
            hint="Paste a playlist URL. Items keep their source order and can be retried independently."
          />
        </CardBody>
      </Card>

      {result ? (
        <Alert tone="success">
          <div className="flex flex-wrap items-center gap-2">
            <span>{result}</span>
            {resultFolder ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void api.reveal(resultFolder).catch(() => undefined)}
                icon={<FolderOpen className="size-3.5" aria-hidden />}
              >
                Open the folder
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}

      {loading ? (
        <Card>
          <CardBody className="space-y-2">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </CardBody>
        </Card>
      ) : null}

      {playlist ? (
        <>
          <Card>
            <CardHeader
              title={playlist.title}
              description={`${playlist.entries.length} items · ${formatDuration(totalDuration)} total`}
              actions={
                <div className="flex gap-1">
                  <Button size="sm" variant="ghost" onClick={selectAll}>
                    <CheckSquare className="size-3.5" aria-hidden /> All
                  </Button>
                  <Button size="sm" variant="ghost" onClick={selectNone}>
                    <Square className="size-3.5" aria-hidden /> None
                  </Button>
                  <Button size="sm" variant="ghost" onClick={selectRange}>
                    First 10
                  </Button>
                </div>
              }
            />
            <CardBody className="max-h-[min(26rem,45dvh)] overflow-y-auto overscroll-contain p-0">
              {playlist.entries.length === 0 ? (
                <EmptyState
                  icon={<ListVideo className="size-5" aria-hidden />}
                  title="This playlist is empty"
                  description="The source did not report any playable items."
                />
              ) : (
                <ul className="divide-y divide-border">
                  {playlist.entries.map((entry) => (
                    <PlaylistRow
                      key={entry.source_key}
                      entry={entry}
                      selected={selected.has(entry.source_key)}
                      onToggle={() => toggle(entry.source_key)}
                    />
                  ))}
                </ul>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Download options" description="Applied to every selected item." />
            <CardBody className="grid gap-4 @2xl:grid-cols-2">
              <div>
                <Label>Profile</Label>
                <Select value={profileKey} onChange={(event) => setProfileKey(event.target.value)}>
                  {profiles.map((profile) => (
                    <option key={profile.key} value={profile.key}>
                      {profile.name} — {profile.description}
                    </option>
                  ))}
                </Select>
              </div>

              <div>
                <Label hint="where the items are written">Output folder</Label>
                <div className="flex flex-col gap-2 @3xl:flex-row">
                  <Input
                    value={outputDir}
                    onChange={(event) => setOutputDir(event.target.value)}
                    spellCheck={false}
                    placeholder="/path/to/downloads"
                  />
                  <Button
                    variant="outline"
                    className="shrink-0"
                    onClick={() => void pickFolder()}
                    icon={<FolderOpen className="size-4" aria-hidden />}
                  >
                    Browse
                  </Button>
                </div>
                <p className="mt-1.5 text-[11px] text-muted">
                  All the selected items are written into this one folder, and the
                  Queue screen has a button that opens it.
                </p>
              </div>

              <div className="@2xl:col-span-2">
                <Label hint="{index}, {title}, {creator}, {quality}">Filename template</Label>
                <Input value={template} onChange={(event) => setTemplate(event.target.value)} spellCheck={false} />
              </div>
            </CardBody>
          </Card>

          <div className="flex items-center justify-between gap-4 pb-4">
            <p className="text-[11px] text-muted">
              {selected.size} of {playlist.entries.length} selected
            </p>
            <Button
              size="lg"
              onClick={enqueue}
              loading={enqueueing}
              disabled={selected.size === 0 || !outputDir}
              icon={<Download className="size-4" aria-hidden />}
            >
              Download {selected.size} item{selected.size === 1 ? "" : "s"}
            </Button>
          </div>
        </>
      ) : null}

      {!playlist && !loading ? (
        <Card>
          <EmptyState
            icon={<ListVideo className="size-5" aria-hidden />}
            title="No playlist loaded"
            description="Paste a playlist URL above. VyDrill preserves source order and gives every item its own job, so a failure never re-downloads the items that already succeeded."
          />
        </Card>
      ) : null}
    </div>
  );
}

function PlaylistRow({
  entry,
  selected,
  onToggle,
}: {
  entry: PlaylistEntry;
  selected: boolean;
  onToggle: () => void;
}) {
  return (
    <li className="flex items-center gap-3 px-4 py-2.5 hover:bg-surface-sunken/50">
      <Checkbox
        id={`playlist-select-${entry.source_key}`}
        checked={selected}
        onChange={onToggle}
        label=""
        className="[&>label]:hidden"
        aria-label={`Select ${entry.title}`}
      />
      <span className="w-6 shrink-0 text-right font-mono text-[11px] tabular-nums text-muted">
        {entry.ordinal + 1}
      </span>
      {entry.thumbnail ? (
        <img
          src={entry.thumbnail}
          alt=""
          className="hidden h-9 w-16 shrink-0 rounded object-cover @3xl:block"
          onError={(event) => {
            event.currentTarget.style.display = "none";
          }}
        />
      ) : null}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-xs font-medium">{entry.title}</span>
        {entry.creator ? (
          <span className="block truncate text-[10px] text-muted">{entry.creator}</span>
        ) : null}
      </span>
      {!entry.available ? (
        <Badge tone="warning">
          <AlertTriangle className="size-3" aria-hidden /> Unavailable
        </Badge>
      ) : null}
      <DurationChip seconds={entry.duration} />
    </li>
  );
}
