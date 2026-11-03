/**
 * The Queue screen (architecture §7.3).
 *
 * Shows active, queued, paused and failed jobs with live progress and
 * per-job controls. Failed and cancelled jobs can be retried independently.
 */

import { useMemo, useState } from "react";
import { Activity, ListChecks } from "lucide-react";

import { Button, Card, CardBody, EmptyState } from "@/components/ui";
import { JobRow } from "@/components/JobBits";
import { useJobEvents, useJobs } from "@/hooks/useJobs";
import { api } from "@/services/ipc";
import type { JobState } from "@/types";

const TABS: Array<{ id: string; label: string; states: JobState[] }> = [
  {
    id: "active",
    label: "Active",
    states: ["DOWNLOADING", "PROCESSING", "VERIFYING", "PAUSED"],
  },
  { id: "queued", label: "Queued", states: ["QUEUED", "DISCOVERING", "READY"] },
  { id: "failed", label: "Failed", states: ["FAILED", "CANCELLED"] },
  { id: "done", label: "Completed", states: ["COMPLETED"] },
];

export function Queue() {
  const [tab, setTab] = useState("active");
  const [busy, setBusy] = useState<string | null>(null);
  const { jobs, loading, refresh, applyProgress } = useJobs();

  useJobEvents(
    (jobId, percent, speed, eta) => applyProgress(jobId, percent, speed, eta),
    () => void refresh(),
    () => void refresh(),
    () => void refresh(),
  );

  const activeTab = TABS.find((t) => t.id === tab) ?? TABS[0];
  const visible = useMemo(
    () => jobs.filter((job) => activeTab.states.includes(job.state)),
    [jobs, activeTab],
  );

  const counts = useMemo(() => {
    const map: Record<string, number> = {};
    TABS.forEach((entry) => {
      map[entry.id] = jobs.filter((job) => entry.states.includes(job.state)).length;
    });
    return map;
  }, [jobs]);

  const run = async (action: string, jobId: string) => {
    setBusy(jobId);
    try {
      if (action === "pause") await api.pauseJob(jobId);
      if (action === "resume") await api.resumeJob(jobId);
      if (action === "cancel") await api.cancelJob(jobId);
      if (action === "retry") await api.retryJob(jobId);
    } catch {
      // Errors surface through the job row after the next refresh.
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-4 p-6">
      <Card>
        <div className="flex items-center gap-1 border-b border-border px-3 py-2">
          {TABS.map((entry) => (
            <button
              key={entry.id}
              type="button"
              onClick={() => setTab(entry.id)}
              className={
                tab === entry.id
                  ? "rounded-lg bg-primary-soft px-3 py-1.5 text-xs font-medium text-primary"
                  : "rounded-lg px-3 py-1.5 text-xs text-muted transition-colors hover:bg-surface-sunken hover:text-text"
              }
            >
              {entry.label}
              {counts[entry.id] ? (
                <span className="ml-1.5 tabular-nums opacity-70">{counts[entry.id]}</span>
              ) : null}
            </button>
          ))}
        </div>

        {loading ? (
          <CardBody className="space-y-2">
            <div className="h-12 animate-pulse rounded-md bg-surface-sunken" />
            <div className="h-12 animate-pulse rounded-md bg-surface-sunken" />
          </CardBody>
        ) : visible.length === 0 ? (
          <EmptyState
            icon={activeTab.id === "active" ? <Activity className="size-5" aria-hidden /> : <ListChecks className="size-5" aria-hidden />}
            title={
              activeTab.id === "active"
                ? "Nothing running"
                : `No ${activeTab.label.toLowerCase()} jobs`
            }
            description={
              activeTab.id === "active"
                ? "Jobs you start will appear here with live progress."
                : undefined
            }
          />
        ) : (
          <div className="divide-y divide-border">
            {visible.map((job) => (
              <JobRow
                key={job.id}
                job={job}
                onPause={(id) => void run("pause", id)}
                onResume={(id) => void run("resume", id)}
                onCancel={(id) => void run("cancel", id)}
                onRetry={(id) => void run("retry", id)}
                actions={
                  busy === job.id ? (
                    <span className="pr-1 text-[11px] text-muted">working…</span>
                  ) : null
                }
              />
            ))}
          </div>
        )}
      </Card>

      {tab === "failed" && visible.length > 0 ? (
        <div className="flex justify-end">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              visible.forEach((job) => void run("retry", job.id));
            }}
          >
            Retry all failed
          </Button>
        </div>
      ) : null}
    </div>
  );
}
