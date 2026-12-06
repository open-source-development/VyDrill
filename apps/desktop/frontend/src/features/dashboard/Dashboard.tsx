/**
 * The Dashboard (architecture §7.3).
 *
 * Quick URL entry, queue summary, recent jobs and a storage snapshot.
 * There are no fake live metrics — every number comes from the engine.
 */

import { useEffect, useRef, useState } from "react";
import {
  Archive,
  ArrowRight,
  CircleAlert,
  Database,
  Download,
  FileText,
  Film,
  HardDrive,
  ListVideo,
  Plus,
} from "lucide-react";

import { Badge, Button, Card, CardBody, CardHeader, EmptyState, Skeleton } from "@/components/ui";
import { JobStateBadge } from "@/components/JobBits";
import { PasteButton } from "@/components/PasteMenu";
import { usePasteMenu } from "@/hooks/usePasteMenu";
import { insertAtCaret } from "@/lib/clipboard";
import { useJobs } from "@/hooks/useJobs";
import { api } from "@/services/ipc";
import type { AppStatus, Job } from "@/types";
import type { ScreenId } from "@/app/App";

export function Dashboard({ navigate }: { navigate: (screen: ScreenId) => void }) {
  const { jobs, loading } = useJobs();
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [url, setUrl] = useState("");
  const urlRef = useRef<HTMLInputElement | null>(null);

  // The web view has no context menu of its own, so VyDrill supplies one.
  const pasteMenu = usePasteMenu();

  useEffect(() => {
    void api.status().then(setStatus).catch(() => setStatus(null));
  }, []);

  const recent = jobs.slice(0, 4);
  const counts = status?.queue.counts;

  const stats = [
    {
      label: "Active",
      value: (counts?.DOWNLOADING ?? 0) + (counts?.PROCESSING ?? 0),
      icon: Download,
      tone: "text-primary",
    },
    { label: "Queued", value: counts?.QUEUED ?? 0, icon: ListVideo, tone: "text-muted" },
    { label: "Completed", value: counts?.COMPLETED ?? 0, icon: Film, tone: "text-success" },
    { label: "Failed", value: counts?.FAILED ?? 0, icon: CircleAlert, tone: "text-error" },
  ];

  return (
    <div
      data-testid="dashboard"
      className="mx-auto flex h-full max-w-6xl flex-col gap-3 overflow-y-auto overscroll-contain p-4 @2xl:overflow-hidden"
    >
      {/* -- Quick URL -- */}
      <Card className="shrink-0">
        <CardHeader
          title="Quick download"
          description="Paste a permitted source URL to get started."
          className="px-4 py-3"
          actions={
            <Button size="sm" variant="outline" onClick={() => navigate("downloader")}>
              Open Downloader <ArrowRight className="size-3.5" aria-hidden />
            </Button>
          }
        />
        <CardBody className="px-4 py-2.5">
          <div className="flex min-w-0 gap-2">
            <input
              ref={urlRef}
              type="url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              onContextMenu={(event) => pasteMenu.open(event, setUrl)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && url.trim()) {
                  navigate("downloader");
                }
              }}
              placeholder="https://www.youtube.com/watch?v=…"
              spellCheck={false}
              aria-label="Source URL"
              className="h-10 min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 text-sm text-text outline-none placeholder:text-muted/60 focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <PasteButton
              onPaste={(text) => {
                const field = urlRef.current;
                if (field) insertAtCaret(field, text, setUrl);
              }}
            />
            <Button
              disabled={!url.trim()}
              onClick={() => navigate("downloader")}
              icon={<Plus className="size-4" aria-hidden />}
            >
              Inspect
            </Button>
          </div>
          {pasteMenu.menu}
        </CardBody>
      </Card>

      {/* -- Stats -- */}
      <div className="grid shrink-0 grid-cols-2 gap-2 @2xl:grid-cols-4">
        {stats.map((stat) => (
          <Card key={stat.label}>
            <CardBody className="flex items-center gap-2.5 px-3 py-2.5">
              <div
                className={`flex size-8 shrink-0 items-center justify-center rounded-lg bg-surface-sunken ${stat.tone}`}
              >
                <stat.icon className="size-4" aria-hidden />
              </div>
              <div className="min-w-0">
                <p className="text-base font-semibold leading-tight tabular-nums">
                  {status ? stat.value : <Skeleton className="h-5 w-7" />}
                </p>
                <p className="truncate text-[11px] text-muted">{stat.label}</p>
              </div>
            </CardBody>
          </Card>
        ))}
      </div>

      {/* -- The lower summary -- */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 @2xl:grid-cols-[minmax(0,1.65fr)_minmax(13rem,0.85fr)]">
        {/* -- Recent jobs -- */}
        <Card className="flex min-h-0 flex-col overflow-hidden">
          <CardHeader
            title="Recent jobs"
            description={status ? `${jobs.length} tracked` : undefined}
            className="shrink-0 px-4 py-3"
            actions={
              <Button size="sm" variant="ghost" onClick={() => navigate("queue")}>
                View queue <ArrowRight className="size-3.5" aria-hidden />
              </Button>
            }
          />
          {loading ? (
            <CardBody className="space-y-1.5 px-4 py-2">
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-full" />
            </CardBody>
          ) : recent.length === 0 ? (
            <EmptyState
              icon={<Film className="size-5" aria-hidden />}
              title="No jobs yet"
              description="Downloads and conversions you start will appear here."
              className="!px-4 !py-6"
            />
          ) : (
            <div className="min-h-0 flex-1 divide-y divide-border overflow-y-auto overscroll-contain">
              {recent.map((job) => (
                <DashboardJobRow key={job.id} job={job} />
              ))}
            </div>
          )}
        </Card>

        {/* -- Storage -- */}
        <Card className="flex min-h-0 flex-col overflow-hidden">
          <CardHeader
            title="Storage"
            description="Where VyDrill keeps your data"
            className="shrink-0 px-4 py-3"
          />
          <CardBody className="space-y-2 overflow-y-auto overscroll-contain px-4 py-3 text-[11px]">
            <StorageRow
              icon={<HardDrive className="size-3.5" aria-hidden />}
              label="Downloads"
              value={status?.paths.downloads}
            />
            <StorageRow
              icon={<Database className="size-3.5" aria-hidden />}
              label="Database"
              value={status?.paths.database}
            />
            <StorageRow
              icon={<FileText className="size-3.5" aria-hidden />}
              label="Logs"
              value={status?.paths.logs}
            />
            <StorageRow
              icon={<Archive className="size-3.5" aria-hidden />}
              label="Cache"
              value={status?.paths.temp}
            />
            {status?.paths.portable ? (
              <Badge tone="warning" className="mt-1">
                Portable mode — data is stored beside the application
              </Badge>
            ) : null}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}

/** A compact job summary for the dashboard. */
function DashboardJobRow({ job }: { job: Job }) {
  const active = job.state === "DOWNLOADING" || job.state === "PROCESSING";

  return (
    <div className="flex items-center gap-2.5 px-4 py-2">
      <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-surface-sunken text-muted">
        <Film className="size-3.5" aria-hidden />
      </span>
      <p className="min-w-0 flex-1 truncate text-xs font-medium" title={job.title ?? undefined}>
        {job.title || job.config?.url || "Untitled job"}
      </p>
      {active ? (
        <span className="shrink-0 text-[10px] tabular-nums text-muted">
          {job.percent.toFixed(0)}%
        </span>
      ) : null}
      <JobStateBadge state={job.state} />
    </div>
  );
}

function StorageRow({
  icon,
  label,
  value,
}: {
  icon: React.ReactNode;
  label: string;
  value?: string;
}) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="text-muted">{icon}</span>
      <span className="w-16 shrink-0 text-muted @3xl:w-20">{label}</span>
      <span className="truncate font-mono text-[10px]" title={value}>
        {value ?? "—"}
      </span>
    </div>
  );
}
