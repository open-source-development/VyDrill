/**
 * The Diagnostics screen (architecture §7.3, §17.3).
 *
 * Shows the resolved binary paths and versions, database health, the
 * available FFmpeg capabilities and an export button for a redacted support
 * bundle.
 */

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Download, FileText, RefreshCw, XCircle } from "lucide-react";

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
import type { AppStatus } from "@/types";

export function Diagnostics() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exported, setExported] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [statusResult, caps] = await Promise.all([api.status(), api.capabilities(true)]);
      setStatus(statusResult);
      setError(null);
      void caps;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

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
      <div className="mx-auto max-w-3xl space-y-4 p-6">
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
    <div className="mx-auto max-w-3xl space-y-4 p-6 pb-10">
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
