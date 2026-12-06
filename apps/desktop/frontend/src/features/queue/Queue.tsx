/**
 * The Queue screen (architecture §7.3).
 *
 * Shows active, queued, paused and failed jobs with live progress and
 * per-job controls. Failed and cancelled jobs can be retried independently.
 */

import { useMemo, useState } from "react";
import { Activity, ListChecks, Trash2 } from "lucide-react";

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

  /**
   * Confirm before a job — and everything it left on disk — is deleted.
   *
   * A failed download keeps the bytes it already fetched in a `.part` file so
   * that a retry can resume them, so deleting the job really does remove
   * data. The user is told exactly what is about to happen.
   */
  const confirmDelete = (jobId: string) => {
    const job = jobs.find((entry) => entry.id === jobId);
    const name = job?.title || "this job";
    return window.confirm(
      `Delete "${name}" from VyDrill?\n\n` +
        "The job is removed from VyDrill. The downloaded file is kept on the disk. " +
        "A partially downloaded file is cleaned up, so it cannot be resumed later.",
    );
  };

  const run = async (action: string, jobId: string) => {
    setBusy(jobId);
    try {
      if (action === "pause") await api.pauseJob(jobId);
      if (action === "resume") await api.resumeJob(jobId);
      if (action === "cancel") await api.cancelJob(jobId);
      if (action === "retry") await api.retryJob(jobId);
      if (action === "delete") {
        if (!confirmDelete(jobId)) return;
        await api.deleteJob(jobId);
      }
    } catch {
      // Errors surface through the job row after the next refresh.
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  /** Delete every failed or cancelled job, and clean up their leftovers. */
  const deleteAllFailed = async () => {
    if (visible.length === 0) return;
    const confirmed = window.confirm(
      `Delete ${visible.length} failed job${visible.length === 1 ? "" : "s"}?\n\n` +
        "Every job is removed from VyDrill. Downloaded files are kept on the disk; " +
        "partially downloaded files are cleaned up.",
    );
    if (!confirmed) return;

    setBusy("bulk");
    try {
      for (const job of visible) {
        await api.deleteJob(job.id);
      }
    } catch {
      // The list is refreshed below either way.
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
      <Card>
        <div className="flex items-center gap-1 overflow-x-auto border-b border-border px-3 py-2">
          {TABS.map((entry) => (
            <button
              key={entry.id}
              type="button"
              onClick={() => setTab(entry.id)}
              className={
                tab === entry.id
                  ? "shrink-0 rounded-lg bg-primary-soft px-3 py-1.5 text-xs font-medium text-primary"
                  : "shrink-0 rounded-lg px-3 py-1.5 text-xs text-muted transition-colors hover:bg-surface-sunken hover:text-text"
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
                onDelete={(id) => void run("delete", id)}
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
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            size="sm"
            className="text-muted"
            onClick={() => {
              visible.forEach((job) => void run("retry", job.id));
            }}
          >
            Retry all failed
          </Button>
          <Button
            variant="outline"
            size="sm"
            loading={busy === "bulk"}
            onClick={() => void deleteAllFailed()}
            icon={<Trash2 className="size-3.5" aria-hidden />}
          >
            Delete all failed
          </Button>
        </div>
      ) : null}
    </div>
  );
}
