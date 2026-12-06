/**
 * The Diagnostics screen (architecture §7.3, §17.3).
 *
 * Shows the resolved binary paths and versions, database health, the
 * available FFmpeg capabilities and an export button for a redacted support
 * bundle.
 */

import { useCallback, useEffect, useState } from "react";
import {
  ArrowUpCircle,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  Mail,
  RefreshCw,
  XCircle,
} from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Skeleton,
} from "@/components/ui";
import { api } from "@/services/ipc";
import type { AppStatus, UpdaterStatus } from "@/types";
import { AUTHOR_CONTACT, AUTHOR_MAILTO } from "@/app/author";

export function Diagnostics() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [updater, setUpdater] = useState<UpdaterStatus | null>(null);
  const [updating, setUpdating] = useState<string | null>(null);
  const [updateMessage, setUpdateMessage] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exported, setExported] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [statusResult, caps, updaterResult] = await Promise.all([
        api.status(),
        api.capabilities(true),
        api.updaterStatus(),
      ]);
      setStatus(statusResult);
      setUpdater(updaterResult);
      setError(null);
      void caps;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  /**
   * Update one of the tools.
   *
   * The installation takes a while — a package is downloaded and unpacked —
   * so the button shows what is happening, and the screen says what
   * changed when it is done.
   */
  const updateComponent = async (component: string) => {
    setUpdating(component);
    setUpdateMessage(null);
    setError(null);
    try {
      const result = await api.updateComponent(component);
      setUpdateMessage(result.message ?? "The update finished.");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setUpdating(null);
    }
  };

  const exportBundle = async () => {
    setExporting(true);
    setError(null);
    try {
      const result = await api.exportDiagnostics();
      setExported(result.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setExporting(false);
    }
  };

  if (!status) {
    return (
      <div className="mx-auto max-w-3xl space-y-4 p-4 sm:p-6">
        <Card>
          <CardBody className="space-y-2">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-40 w-full" />
          </CardBody>
        </Card>
      </div>
    );
  }

  const caps = status.capabilities;

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 sm:p-6 pb-10">
      {error ? <Alert tone="error">{error}</Alert> : null}

      {/* -- Application -- */}
      <Card>
        <CardHeader title="Application" />
        <CardBody className="space-y-2 text-xs">
          <Row label="Name" value={`${status.app_name} — ${status.tagline}`} />
          <Row label="Version" value={status.version} />
          <Row label="Protocol" value={`v${status.protocol_version}`} />
          <Row
            label="Platform"
            value={`${status.platform.system} ${status.platform.release} · ${status.platform.os}/${status.platform.arch}`}
          />
          <Row label="Python runtime" value={status.platform.python} />
          <Row label="Uptime" value={`${status.uptime_seconds}s`} />
        </CardBody>
      </Card>

      {/* -- Binaries -- */}
      <Card>
        <CardHeader
          title="Binaries"
          description={`Resolved for target ${status.binaries.target}`}
          actions={
            <Button size="sm" variant="ghost" onClick={() => void refresh()} icon={<RefreshCw className="size-3.5" aria-hidden />}>
              Re-check
            </Button>
          }
        />
        <CardBody className="space-y-2">
          {status.binaries.binaries.map((binary) => (
            <div
              key={binary.name}
              className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5"
            >
              {binary.found ? (
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
              ) : (
                <XCircle className="mt-0.5 size-4 shrink-0 text-error" aria-hidden />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <p className="text-xs font-medium">{binary.name}</p>
                  <Badge tone={binary.found ? "success" : "error"}>
                    {binary.found ? binary.source : "missing"}
                  </Badge>
                </div>
                <p className="mt-0.5 truncate font-mono text-[10px] text-muted">
                  {binary.version ?? binary.error ?? "Not found"}
                </p>
                {binary.path ? (
                  <p className="mt-0.5 truncate font-mono text-[10px] text-muted" title={binary.path}>
                    {binary.path}
                  </p>
                ) : null}
              </div>
            </div>
          ))}
        </CardBody>
      </Card>

      {/* -- Updates -- */}
      {/*
        The extractor and FFmpeg both move quickly. A site that changes how
        it hands out its streams usually needs a newer extractor than the
        one that is installed, and an update that broke the user's own
        downloader is exactly what must not happen here: the update only
        ever touches the environment VyDrill itself runs in.
      */}
      <Card>
        <CardHeader
          title="Updates"
          description="Update the extractor and FFmpeg without leaving the application."
          actions={
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void refresh()}
              icon={<RefreshCw className="size-3.5" aria-hidden />}
            >
              Check again
            </Button>
          }
        />
        <CardBody className="space-y-3">
          {updateMessage ? (
            <Alert tone="success" icon={<CheckCircle2 className="size-4" />}>
              {updateMessage}
            </Alert>
          ) : null}

          {!updater ? (
            <Skeleton className="h-16 w-full" />
          ) : (
            updater.components.map((component) => (
              <div
                key={component.key}
                className="flex flex-col gap-3 rounded-lg border border-border px-3 py-2.5 @2xl:flex-row @2xl:items-start"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-xs font-medium">{component.label}</p>
                    {component.update_available === true ? (
                      <Badge tone="warning">update available</Badge>
                    ) : component.update_available === false ? (
                      <Badge tone="success">up to date</Badge>
                    ) : (
                      <Badge tone="neutral">not checked</Badge>
                    )}
                  </div>
                  <p className="mt-0.5 text-[11px] text-muted">
                    Installed:{" "}
                    <span className="font-mono">{component.installed ?? "unknown"}</span>
                    {component.latest && component.latest !== component.installed ? (
                      <>
                        {" · newest published: "}
                        <span className="font-mono">{component.latest}</span>
                      </>
                    ) : null}
                  </p>
                  {component.location ? (
                    <p
                      className="mt-0.5 truncate font-mono text-[10px] text-muted"
                      title={component.location}
                    >
                      {component.location}
                    </p>
                  ) : null}
                  {component.detail ? (
                    <p className="mt-1 text-[11px] text-muted">{component.detail}</p>
                  ) : null}
                </div>

                <Button
                  size="sm"
                  variant={component.update_available ? "primary" : "secondary"}
                  disabled={!component.can_update || !updater.can_update || updating !== null}
                  loading={updating === component.key}
                  onClick={() => void updateComponent(component.key)}
                  icon={<ArrowUpCircle className="size-3.5" aria-hidden />}
                >
                  {updating === component.key ? "Updating…" : "Update"}
                </Button>
              </div>
            ))
          )}

          {updater ? (
            <p className="flex items-start gap-1.5 text-[11px] text-muted">
              <Loader2 className="mt-px size-3 shrink-0" aria-hidden />
              <span>
                The update installs the package with the interpreter VyDrill itself runs
                in, so a separate downloader of your own is left exactly as it was.
                Nothing is replaced without your say-so.
              </span>
            </p>
          ) : null}
        </CardBody>
      </Card>

      {/* -- Capabilities -- */}
      <Card>
        <CardHeader
          title="FFmpeg capabilities"
          description="What this machine can actually produce."
        />
        <CardBody className="space-y-3">
          {caps.available ? (
            <>
              <div className="flex flex-wrap gap-2">
                <Badge tone="neutral">{caps.counts.encoders} encoders</Badge>
                <Badge tone="neutral">{caps.counts.decoders} decoders</Badge>
                <Badge tone="neutral">{caps.counts.muxers} muxers</Badge>
                <Badge tone="neutral">{caps.counts.demuxers} demuxers</Badge>
                <Badge tone="neutral">{caps.counts.filters} filters</Badge>
              </div>
              {caps.configuration ? (
                <details className="rounded-lg border border-border px-3 py-2">
                  <summary className="cursor-pointer text-[11px] font-medium text-muted">
                    Build configuration
                  </summary>
                  <p className="mt-2 break-all font-mono text-[10px] leading-relaxed text-muted">
                    {caps.configuration}
                  </p>
                </details>
              ) : null}
            </>
          ) : (
            <Alert tone="warning">{caps.error ?? "FFmpeg capabilities are unavailable."}</Alert>
          )}
        </CardBody>
      </Card>

      {/* -- Site access -- */}
      {/*
        A site that withholds its streams answers with a ladder of still
        pictures instead of the video. Both halves of the arrangement that
        unlocks them are reported here, so the cause is visible before a
        download fails.
      */}
      <Card>
        <CardHeader
          title="Site access"
          description="The JavaScript engine and the challenge solver that unlock the formats of sites such as YouTube."
        />
        <CardBody className="space-y-3">
          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            {status.javascript.available ? (
              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
            ) : (
              <XCircle className="mt-0.5 size-4 shrink-0 text-error" aria-hidden />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <p className="text-xs font-medium">JavaScript runtime</p>
                <Badge tone={status.javascript.available ? "success" : "warning"}>
                  {status.javascript.name ?? "not found"}
                </Badge>
              </div>
              <p className="mt-0.5 truncate font-mono text-[10px] text-muted">
                {status.javascript.version ?? status.javascript.error ?? "Not found"}
              </p>
              {status.javascript.path ? (
                <p
                  className="mt-0.5 truncate font-mono text-[10px] text-muted"
                  title={status.javascript.path}
                >
                  {status.javascript.path}
                </p>
              ) : null}
            </div>
          </div>

          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            {status.javascript.solver_available ? (
              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
            ) : (
              <XCircle className="mt-0.5 size-4 shrink-0 text-error" aria-hidden />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <p className="text-xs font-medium">Challenge solver</p>
                <Badge tone={status.javascript.solver_available ? "success" : "warning"}>
                  {status.javascript.solver_available ? "installed" : "not installed"}
                </Badge>
              </div>
              <p className="mt-0.5 truncate font-mono text-[10px] text-muted">
                {status.javascript.solver_available
                  ? `${status.javascript.solver_package} ${
                      status.javascript.solver_version ?? ""
                    }`.trim()
                  : (status.javascript.solver_error ??
                    `Install it with: pip install ${status.javascript.solver_package}`)}
              </p>
            </div>
          </div>

          {status.javascript.solver_available === false ? (
            <Alert tone="warning">
              Without the challenge solver, sites such as YouTube answer with still
              images instead of a video and the download fails. Install it with:{" "}
              <code className="font-mono">
                pip install {status.javascript.solver_package}
              </code>
            </Alert>
          ) : null}
        </CardBody>
      </Card>

      {/* -- Database -- */}
      <Card>
        <CardHeader title="Database" />
        <CardBody className="space-y-2 text-xs">
          <Row
            label="Health"
            value={
              <Badge tone={status.database.healthy ? "success" : "error"}>
                {status.database.healthy ? "Integrity check passed" : "Integrity check failed"}
              </Badge>
            }
          />
          <Row label="Schema version" value={String(status.database.schema_version)} />
          <Row label="Location" value={status.database.path} />
        </CardBody>
      </Card>

      {/* -- Sources -- */}
      <Card>
        <CardHeader title="Source adapters" description="Each adapter is reviewed individually." />
        <CardBody className="space-y-2">
          {status.sources.length === 0 ? (
            <p className="text-xs text-muted">No adapters registered.</p>
          ) : (
            status.sources.map((source) => (
              <div key={source.adapter_key} className="flex items-center gap-3 text-xs">
                <Badge tone="primary">{source.adapter_key}</Badge>
                <span className="flex-1">{source.display_name}</span>
                {source.policy_url ? (
                  <a
                    href={source.policy_url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="text-[11px] text-primary underline-offset-2 hover:underline"
                  >
                    Terms
                  </a>
                ) : null}
              </div>
            ))
          )}
        </CardBody>
      </Card>

      {/* -- Support bundle -- */}
      <Card>
        <CardHeader
          title="Support bundle"
          description="A redacted archive of logs, versions and job metadata. Credentials and secret query parameters are stripped."
        />
        <CardBody className="space-y-3">
          {exported ? (
            <Alert tone="success" icon={<CheckCircle2 className="size-4" />}>
              Exported to <span className="font-mono">{exported}</span>
            </Alert>
          ) : null}
          <Button
            onClick={exportBundle}
            loading={exporting}
            icon={<Download className="size-4" aria-hidden />}
          >
            Export diagnostics
          </Button>
          <p className="flex items-start gap-1.5 text-[11px] text-muted">
            <FileText className="mt-px size-3 shrink-0" aria-hidden />
            The bundle never contains credentials, cookies or complete URLs.
          </p>
          <p className="flex items-start gap-1.5 text-[11px] text-muted">
            <Mail className="mt-px size-3 shrink-0" aria-hidden />
            Something not working? Attach the bundle and write to{" "}
            <a
              href={AUTHOR_MAILTO}
              className="font-medium text-primary underline underline-offset-2 hover:opacity-80"
            >
              {AUTHOR_CONTACT}
            </a>
            .
          </p>
        </CardBody>
      </Card>

      {/* -- Paths -- */}
      <Card>
        <CardHeader title="Data locations" />
        <CardBody className="space-y-2 text-xs">
          <Row label="Data" value={status.paths.data_root} />
          <Row label="Config" value={status.paths.config_root} />
          <Row label="Downloads" value={status.paths.downloads} />
          <Row label="Logs" value={status.paths.logs} />
          <Row label="Temporary" value={status.paths.temp} />
          <Row label="Portable mode" value={status.paths.portable ? "Enabled" : "Disabled"} />
        </CardBody>
      </Card>
    </div>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <span className="shrink-0 text-muted">{label}</span>
      <span className="truncate font-mono text-[11px]" title={typeof value === "string" ? value : undefined}>
        {value}
      </span>
    </div>
  );
}
