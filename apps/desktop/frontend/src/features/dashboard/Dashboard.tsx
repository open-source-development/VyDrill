/**
 * The Dashboard (architecture §7.3).
 *
 * Quick URL entry, queue summary, recent jobs and a storage snapshot.
 * There are no fake live metrics — every number comes from the engine.
 */

import { useEffect, useState } from "react";
import { ArrowRight, Download, Film, HardDrive, ListVideo, Plus } from "lucide-react";

import { Badge, Button, Card, CardBody, CardHeader, EmptyState, Skeleton } from "@/components/ui";
import { JobRow } from "@/components/JobBits";
import { useJobs } from "@/hooks/useJobs";
import { api } from "@/services/ipc";
import type { AppStatus } from "@/types";
import type { ScreenId } from "@/app/App";

export function Dashboard({ navigate }: { navigate: (screen: ScreenId) => void }) {
  const { jobs, loading } = useJobs();
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [url, setUrl] = useState("");

  useEffect(() => {
    void api.status().then(setStatus).catch(() => setStatus(null));
  }, []);

  const recent = jobs.slice(0, 5);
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
    { label: "Failed", value: counts?.FAILED ?? 0, icon: Film, tone: "text-error" },
  ];

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-6">
      {/* -- Quick URL -- */}
      <Card>
        <CardHeader
          title="Quick download"
          description="Paste a permitted source URL to get started."
          actions={
            <Button size="sm" variant="outline" onClick={() => navigate("downloader")}>
              Open Downloader <ArrowRight className="size-3.5" aria-hidden />
            </Button>
          }
        />
        <CardBody>
          <div className="flex gap-2">
            <input
              type="url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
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
            <Button
              disabled={!url.trim()}
              onClick={() => navigate("downloader")}
              icon={<Plus className="size-4" aria-hidden />}
            >
              Inspect
            </Button>
          </div>
        </CardBody>
      </Card>

      {/* -- Stats -- */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {stats.map((stat) => (
          <Card key={stat.label}>
            <CardBody className="flex items-center gap-3">
              <div className={`flex size-9 items-center justify-center rounded-lg bg-surface-sunken ${stat.tone}`}>
                <stat.icon className="size-4" aria-hidden />
              </div>
              <div>
                <p className="text-lg font-semibold leading-tight tabular-nums">
                  {status ? stat.value : <Skeleton className="h-6 w-8" />}
                </p>
                <p className="text-[11px] text-muted">{stat.label}</p>
              </div>
            </CardBody>
          </Card>
        ))}
      </div>

      {/* -- Recent jobs -- */}
      <Card>
        <CardHeader
          title="Recent jobs"
          description={status ? `${jobs.length} tracked` : undefined}
          actions={
            <Button size="sm" variant="ghost" onClick={() => navigate("queue")}>
              View queue <ArrowRight className="size-3.5" aria-hidden />
            </Button>
          }
        />
        {loading ? (
          <CardBody className="space-y-2">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </CardBody>
        ) : recent.length === 0 ? (
          <EmptyState
            icon={<Film className="size-5" aria-hidden />}
            title="No jobs yet"
            description="Downloads and conversions you start will appear here."
          />
        ) : (
          <div className="divide-y divide-border">
            {recent.map((job) => (
              <JobRow key={job.id} job={job} />
            ))}
          </div>
        )}
      </Card>

      {/* -- Storage -- */}
      <Card>
        <CardHeader title="Storage" description="Where VyDrill keeps your data" />
        <CardBody className="space-y-2.5 text-xs">
          <StorageRow
            icon={<HardDrive className="size-3.5" aria-hidden />}
            label="Downloads"
            value={status?.paths.downloads}
          />
          <StorageRow icon={<Film className="size-3.5" aria-hidden />} label="Database" value={status?.paths.database} />
          <StorageRow icon={<Film className="size-3.5" aria-hidden />} label="Logs" value={status?.paths.logs} />
          <StorageRow icon={<Film className="size-3.5" aria-hidden />} label="Cache" value={status?.paths.temp} />
          {status?.paths.portable ? (
            <Badge tone="warning" className="mt-1">
              Portable mode — data is stored beside the application
            </Badge>
          ) : null}
        </CardBody>
      </Card>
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
      <span className="w-24 shrink-0 text-muted">{label}</span>
      <span className="truncate font-mono text-[11px]" title={value}>
        {value ?? "—"}
      </span>
    </div>
  );
}
