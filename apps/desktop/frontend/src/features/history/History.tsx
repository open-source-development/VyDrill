/**
 * The History screen (architecture §7.3).
 *
 * Completed, failed and cancelled jobs, with retry and diagnostic export.
 */

import { useMemo, useState } from "react";
import { History as HistoryIcon, RotateCcw, Trash2 } from "lucide-react";

import { Button, Card, CardBody, EmptyState, Skeleton } from "@/components/ui";
import { JobRow } from "@/components/JobBits";
import { useJobEvents, useJobs } from "@/hooks/useJobs";
import { api } from "@/services/ipc";
import type { JobState } from "@/types";

const HISTORY_STATES: JobState[] = ["COMPLETED", "FAILED", "CANCELLED"];

export function HistoryScreen() {
  const { jobs, loading, refresh } = useJobs(HISTORY_STATES);
  const [busy, setBusy] = useState<string | null>(null);

  useJobEvents(
    undefined,
    () => void refresh(),
    () => void refresh(),
    () => void refresh(),
  );

  const grouped = useMemo(() => {
    const completed = jobs.filter((job) => job.state === "COMPLETED");
    const failed = jobs.filter((job) => job.state === "FAILED");
    const cancelled = jobs.filter((job) => job.state === "CANCELLED");
    return { completed, failed, cancelled };
  }, [jobs]);

  const retry = async (jobId: string) => {
    setBusy(jobId);
    try {
      await api.retryJob(jobId);
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  /**
   * Delete a job from VyDrill, keeping the downloaded file.
   *
   * This is the way to clean up after a failed download: the partially
   * fetched bytes are removed too, so they do not sit in the output folder
   * for ever. A finished download is the user's, so it stays on the disk.
   */
  const remove = async (jobId: string) => {
    const job = jobs.find((entry) => entry.id === jobId);
    const name = job?.title || "this job";
    const confirmed = window.confirm(
      `Delete "${name}" from VyDrill?\n\n` +
        "The job is removed from VyDrill. The downloaded file is kept on the disk. " +
        "A partially downloaded file is cleaned up, so it cannot be resumed later.",
    );
    if (!confirmed) return;

    setBusy(jobId);
    try {
      await api.deleteJob(jobId);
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
        <CardBody className="flex items-center justify-between gap-4">
          <div>
            <p className="text-sm font-medium">Download and conversion history</p>
            <p className="mt-0.5 text-xs text-muted">
              {grouped.completed.length} completed · {grouped.failed.length} failed ·{" "}
              {grouped.cancelled.length} cancelled
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={() => void refresh()}>
            Refresh
          </Button>
        </CardBody>
      </Card>

      <Card>
        {loading ? (
          <CardBody className="space-y-2">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </CardBody>
        ) : jobs.length === 0 ? (
          <EmptyState
            icon={<HistoryIcon className="size-5" aria-hidden />}
            title="No history yet"
            description="Every job VyDrill runs is recorded here so you can review it, retry it or diagnose it later."
          />
        ) : (
          <div className="divide-y divide-border">
            {jobs.map((job) => (
              <JobRow
                key={job.id}
                job={job}
                onRetry={(id) => void retry(id)}
                onDelete={(id) => void remove(id)}
                actions={
                  busy === job.id ? (
                    <span className="pr-1 text-[11px] text-muted">working…</span>
                  ) : job.state === "FAILED" ? (
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Retry"
                      onClick={() => void retry(job.id)}
                    >
                      <RotateCcw className="size-4" aria-hidden />
                    </Button>
                  ) : null
                }
              />
            ))}
          </div>
        )}
      </Card>

      {jobs.length > 0 ? (
        <div className="flex justify-end pb-4">
          <Button
            variant="ghost"
            size="sm"
            className="text-muted"
            onClick={() => {
              if (
                window.confirm(
                  "Clear completed, failed and cancelled jobs from the history?\n\nOutput files on disk are not affected.",
                )
              ) {
                void api.clearHistory().then(() => refresh());
              }
            }}
            icon={<Trash2 className="size-3.5" aria-hidden />}
          >
            Clear history
          </Button>
        </div>
      ) : null}
    </div>
  );
}
