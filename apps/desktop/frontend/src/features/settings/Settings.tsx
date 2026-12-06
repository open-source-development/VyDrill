/**
 * The Settings screen (architecture §7.3).
 *
 * Theme, output paths, concurrency, naming, binaries and privacy. Every
 * change is validated on the backend as well as here.
 */

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Check, FolderOpen, Monitor, Moon, Sun } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  Input,
  Label,
  Select,
  Skeleton,
  cn,
} from "@/components/ui";
import { api } from "@/services/ipc";
import { useTheme } from "@/themes/ThemeProvider";
import type { AppStatus, Settings, ThemeMode } from "@/types";

export function SettingsScreen() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const { setMode } = useTheme();

  useEffect(() => {
    void api.getSettings().then((r) => setSettings(r.settings)).catch(() => {});
    void api.status().then(setStatus).catch(() => {});
  }, []);

  const update = useCallback(async (patch: Partial<Settings>) => {
    if (!settings) return;
    const next = { ...settings, ...patch };
    setSettings(next); // optimistic
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const result = await api.updateSettings(patch);
      setSettings(result.settings);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setSettings(settings); // roll back
    } finally {
      setSaving(false);
    }
  }, [settings]);

  const pickFolder = async () => {
    try {
      const result = await api.selectDirectory("Choose the download folder");
      if (result.path) await update({ output_dir: result.path });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  if (!settings) {
    return (
      <div className="mx-auto max-w-3xl space-y-4 p-4 sm:p-6">
        <Card>
          <CardBody className="space-y-2">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-40 w-full" />
          </CardBody>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 sm:p-6 pb-10">
      {error ? <Alert tone="error">{error}</Alert> : null}
      {saved ? (
        <Alert tone="success" icon={<Check className="size-4" />}>
          Settings saved.
        </Alert>
      ) : null}

      {/* -- Appearance -- */}
      <Card>
        <CardHeader title="Appearance" description="Theme and display preferences." />
        <CardBody className="space-y-4">
          <div>
            <Label>Theme</Label>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  { id: "light", label: "Light", icon: Sun },
                  { id: "dark", label: "Dark", icon: Moon },
                  { id: "system", label: "System", icon: Monitor },
                ] as const
              ).map((option) => (
                <button
                  key={option.id}
                  type="button"
                  onClick={() => {
                    setMode(option.id as ThemeMode);
                    void update({ theme: option.id as ThemeMode });
                  }}
                  className={cn(
                    "flex flex-col items-center gap-1.5 rounded-lg border px-3 py-3 transition-colors",
                    settings.theme === option.id
                      ? "border-primary bg-primary-soft"
                      : "border-border bg-surface hover:bg-surface-sunken",
                  )}
                >
                  <option.icon className="size-4" aria-hidden />
                  <span className="text-xs font-medium">{option.label}</span>
                </button>
              ))}
            </div>
          </div>

          <Checkbox
            label="Show notifications"
            description="Notify the operating system when a job finishes."
            checked={settings.notifications}
            onChange={(event) => void update({ notifications: event.target.checked })}
          />
          <Checkbox
            label="Confirm before deleting"
            description="Ask for confirmation before permanent deletions."
            checked={settings.confirm_before_delete}
            onChange={(event) => void update({ confirm_before_delete: event.target.checked })}
          />
        </CardBody>
      </Card>

      {/* -- Storage -- */}
      <Card>
        <CardHeader title="Storage" description="Where downloads and files are written." />
        <CardBody className="space-y-4">
          <div>
            <Label hint="used by every single download">Default output folder</Label>
            <div className="flex gap-2">
              <Input
                value={settings.output_dir}
                onChange={(event) => setSettings({ ...settings, output_dir: event.target.value })}
                onBlur={(event) => void update({ output_dir: event.target.value })}
                spellCheck={false}
                placeholder="/path/to/downloads"
              />
              <Button variant="outline" onClick={() => void pickFolder()} icon={<FolderOpen className="size-4" aria-hidden />}>
                Browse
              </Button>
            </div>
            <p className="mt-1.5 text-[11px] text-muted">
              A single video is written here without asking. The system&apos;s own
              Downloads folder is{" "}
              {settings.default_output_dir ? (
                <span className="break-all font-mono text-text">{settings.default_output_dir}</span>
              ) : null}
              {settings.default_output_dir ? " — " : ""}
              {settings.default_output_dir &&
              settings.default_output_dir !== settings.output_dir ? (
                <button
                  type="button"
                  onClick={() => void update({ output_dir: settings.default_output_dir! })}
                  className="font-medium text-primary hover:underline"
                >
                  Use it
                </button>
              ) : null}
            </p>
          </div>

          <div>
            <Label hint="{title}, {creator}, {quality}, {date}, {index}">
              Filename template
            </Label>
            <Input
              value={settings.filename_template}
              onChange={(event) => setSettings({ ...settings, filename_template: event.target.value })}
              onBlur={(event) => void update({ filename_template: event.target.value })}
              spellCheck={false}
            />
          </div>

          <div>
            <Label>When a file already exists</Label>
            <Select
              value={settings.collision_policy}
              onChange={(event) =>
                void update({ collision_policy: event.target.value as Settings["collision_policy"] })
              }
            >
              <option value="ask">Ask me</option>
              <option value="auto-number">Add a number (video (1).mp4)</option>
              <option value="skip">Skip the download</option>
              <option value="overwrite">Overwrite</option>
            </Select>
          </div>
        </CardBody>
      </Card>

      {/* -- Performance -- */}
      <Card>
        <CardHeader
          title="Performance"
          description="Concurrency is conservative by default to protect CPU, memory and disk."
        />
        <CardBody className="space-y-4">
          <div className="grid gap-4 @2xl:grid-cols-2">
            <div>
              <Label hint="recommended: 2">Simultaneous downloads</Label>
              <Select
                value={String(settings.download_concurrency)}
                onChange={(event) => void update({ download_concurrency: Number(event.target.value) })}
              >
                {[1, 2, 3, 4, 6, 8].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <Label hint="recommended: 1">Simultaneous transcodes</Label>
              <Select
                value={String(settings.transcode_concurrency)}
                onChange={(event) => void update({ transcode_concurrency: Number(event.target.value) })}
              >
                {[1, 2, 3, 4].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          <div>
            <Label hint="leave empty for unlimited">Bandwidth limit</Label>
            <Input
              value={settings.bandwidth_limit ?? ""}
              onChange={(event) =>
                setSettings({ ...settings, bandwidth_limit: event.target.value || null })
              }
              onBlur={(event) => void update({ bandwidth_limit: event.target.value || null })}
              placeholder="e.g. 2M for 2 MB/s"
              spellCheck={false}
            />
          </div>
        </CardBody>
      </Card>

      {/* -- Embeds -- */}
      <Card>
        <CardHeader title="Metadata and subtitles" />
        <CardBody className="space-y-3">
          <Checkbox
            label="Write metadata"
            description="Embed title, artist, description and creation date."
            checked={settings.embed_metadata}
            onChange={(event) => void update({ embed_metadata: event.target.checked })}
          />
          <Checkbox
            label="Embed thumbnail"
            description="Write the source thumbnail as cover art."
            checked={settings.embed_thumbnail}
            onChange={(event) => void update({ embed_thumbnail: event.target.checked })}
          />
          <Checkbox
            label="Download subtitles"
            description="Save subtitles alongside the media when the source provides them."
            checked={settings.write_subtitles}
            onChange={(event) => void update({ write_subtitles: event.target.checked })}
          />
        </CardBody>
      </Card>

      {/* -- Binaries -- */}
      <Card>
        <CardHeader
          title="External binaries"
          description="VyDrill bundles FFmpeg and FFprobe. Override only if you need a specific build."
        />
        <CardBody className="space-y-4">
          <div className="space-y-2">
            {status?.binaries.binaries.map((binary) => (
              <div
                key={binary.name}
                className="flex items-center gap-3 rounded-lg border border-border px-3 py-2"
              >
                <Badge tone={binary.found ? "success" : "error"}>
                  {binary.found ? "Ready" : "Missing"}
                </Badge>
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium">{binary.name}</p>
                  <p className="truncate font-mono text-[10px] text-muted">
                    {binary.version ?? binary.error ?? "Not found"}
                  </p>
                </div>
                {binary.path ? (
                  <Badge tone="neutral" className="shrink-0">
                    {binary.source}
                  </Badge>
                ) : null}
              </div>
            ))}
          </div>

          <div className="grid gap-4 @2xl:grid-cols-2">
            <div>
              <Label>Custom ffmpeg path</Label>
              <Input
                value={settings.user_ffmpeg_path ?? ""}
                onChange={(event) =>
                  setSettings({ ...settings, user_ffmpeg_path: event.target.value || null })
                }
                onBlur={(event) => void update({ user_ffmpeg_path: event.target.value || null })}
                placeholder="Leave empty to use the bundled build"
                spellCheck={false}
              />
            </div>
            <div>
              <Label>Custom ffprobe path</Label>
              <Input
                value={settings.user_ffprobe_path ?? ""}
                onChange={(event) =>
                  setSettings({ ...settings, user_ffprobe_path: event.target.value || null })
                }
                onBlur={(event) => void update({ user_ffprobe_path: event.target.value || null })}
                placeholder="Leave empty to use the bundled build"
                spellCheck={false}
              />
            </div>
          </div>
        </CardBody>
      </Card>

      {/* -- JavaScript runtime -- */}
      <Card>
        <CardHeader
          title="JavaScript runtime"
          description="Some sites ask a JavaScript engine to unlock their formats. VyDrill uses one that is already installed — it never installs anything on its own."
        />
        <CardBody className="space-y-4">
          <div className="flex items-center gap-3 rounded-lg border border-border px-3 py-2">
            <Badge tone={status?.javascript.available ? "success" : "warning"}>
              {status?.javascript.available ? "Ready" : "Not found"}
            </Badge>
            <div className="min-w-0 flex-1">
              <p className="text-xs font-medium">
                {status?.javascript.name
                  ? status.javascript.name
                  : "No runtime detected"}
              </p>
              <p className="truncate font-mono text-[10px] text-muted">
                {status?.javascript.version ??
                  status?.javascript.error ??
                  "Looking for Deno, Node.js, Bun or QuickJS…"}
              </p>
            </div>
            {status?.javascript.path ? (
              <Badge tone="neutral" className="shrink-0">
                path
              </Badge>
            ) : null}
          </div>

          {/*
            The challenge solver is the other half of the same arrangement:
            the runtime executes it. Without it YouTube answers with a ladder
            of still pictures instead of the video, so it is reported here
            rather than only in the failure message.
          */}
          <div className="flex items-center gap-3 rounded-lg border border-border px-3 py-2">
            <Badge tone={status?.javascript.solver_available ? "success" : "warning"}>
              {status?.javascript.solver_available ? "Ready" : "Not found"}
            </Badge>
            <div className="min-w-0 flex-1">
              <p className="text-xs font-medium">Challenge solver</p>
              <p className="truncate font-mono text-[10px] text-muted">
                {status?.javascript.solver_available
                  ? `${status.javascript.solver_package} ${
                      status.javascript.solver_version ?? ""
                    }`.trim()
                  : (status?.javascript.solver_error ??
                    `Install it with: pip install ${status?.javascript.solver_package}`)}
              </p>
            </div>
          </div>

          {status?.javascript.solver_available === false &&
          status?.javascript.available ? (
            <Alert tone="warning" icon={<AlertTriangle className="size-4" />}>
              Without the challenge solver, sites such as YouTube answer with still
              images instead of a video, and the download fails. Install it with:{" "}
              <code className="font-mono">pip install {status.javascript.solver_package}</code>
            </Alert>
          ) : null}

          <div>
            <Label hint="Deno, Node.js 22+, Bun or QuickJS">Custom runtime path</Label>
            <Input
              value={settings.user_javascript_path ?? ""}
              onChange={(event) =>
                setSettings({ ...settings, user_javascript_path: event.target.value || null })
              }
              onBlur={(event) => void update({ user_javascript_path: event.target.value || null })}
              placeholder="Leave empty to use the first runtime found on PATH"
              spellCheck={false}
            />
          </div>
        </CardBody>
      </Card>

      {/* -- Privacy -- */}
      <Card>
        <CardHeader
          title="Privacy"
          description="VyDrill has no account system and sends no telemetry by default."
        />
        <CardBody className="space-y-3">
          <div className="flex items-center gap-2">
            <Badge tone="success">No telemetry</Badge>
            <span className="text-xs text-muted">
              URLs, file paths and media metadata stay on this machine.
            </span>
          </div>
          <Checkbox
            label="Use cookies from a browser"
            description="Advanced: import session cookies to access content you are already signed in to. Cookies are never logged or exported."
            checked={Boolean(settings.cookies_from_browser)}
            onChange={(event) =>
              void update({ cookies_from_browser: event.target.checked ? "chrome" : null })
            }
          />
        </CardBody>
      </Card>

      {saving ? (
        <p className="text-center text-[11px] text-muted" aria-live="polite">
          Saving…
        </p>
      ) : null}
    </div>
  );
}
