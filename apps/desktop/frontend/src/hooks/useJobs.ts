/**
 * Job state management.
 *
 * The job list is the single source of truth for the Queue, Dashboard and
 * History screens. Progress arrives as events, which are coalesced so a burst
 * of updates does not cause a re-render storm.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ipc } from "@/services/ipc";
import type { Job, JobState } from "@/types";

/** How often the job list is refreshed while a transfer is running. */
const ACTIVE_POLL_INTERVAL_MS = 2000;

/** How often an idle job list is re-checked. */
const IDLE_POLL_INTERVAL_MS = 10_000;

export interface UseJobsResult {
  jobs: Job[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  /** Apply a live progress update without waiting for the next poll. */
  applyProgress: (jobId: string, percent: number, speed: number | null, eta: number | null) => void;
}

export function useJobs(states?: JobState[]): UseJobsResult {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const result = await api.listJobs({ states });
      if (!mounted.current) return;
      setJobs(result.jobs);
      setError(null);
    } catch (err) {
      if (!mounted.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, [states]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
    };
  }, [refresh]);

  // Poll for state changes that happen outside the event stream.
  //
  // The interval follows the work: a running transfer is followed closely,
  // a quiet library is checked occasionally, and a hidden application is
  // not woken at all — a phone in a pocket or a locked screen should not
  // spend its battery asking the engine "anything changed?" every two
  // seconds. Events carry the live updates anyway; this poll only papers
  // over anything the event stream could have missed.
  const hasActiveWork = jobs.some((job) =>
    ["QUEUED", "DOWNLOADING", "PROCESSING", "VERIFYING"].includes(job.state),
  );

  useEffect(() => {
    const tick = () => {
      // A hidden page is skipped entirely: the next visibility change
      // triggers a fresh refresh, and the browser pauses timers for hidden
      // pages on its own as well.
      if (typeof document !== "undefined" && document.hidden) return;
      void refresh();
    };
    const timer = window.setInterval(
      tick,
      hasActiveWork ? ACTIVE_POLL_INTERVAL_MS : IDLE_POLL_INTERVAL_MS,
    );
    const onVisible = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [hasActiveWork, refresh]);

  const applyProgress = useCallback(
    (jobId: string, percent: number, speed: number | null, eta: number | null) => {
      setJobs((current) =>
        current.map((job) =>
          job.id === jobId
            ? {
                ...job,
                percent,
                speed: speed ?? job.speed,
                eta: eta ?? job.eta,
                state:
                  job.state === "QUEUED" && percent > 0 ? "DOWNLOADING" : job.state,
                updated_at: Date.now() / 1000,
              }
            : job,
        ),
      );
    },
    [],
  );

  return { jobs, loading, error, refresh, applyProgress };
}

/** Subscribe to engine job events and dispatch them to handlers. */
export function useJobEvents(
  onProgress?: (jobId: string, percent: number, speed: number | null, eta: number | null) => void,
  onStateChanged?: (jobId: string, state: JobState) => void,
  onCompleted?: (jobId: string, path?: string) => void,
  onFailed?: (jobId: string, message?: string) => void,
) {
  const handlers = useRef({ onProgress, onStateChanged, onCompleted, onFailed });
  handlers.current = { onProgress, onStateChanged, onCompleted, onFailed };

  useEffect(() => {
    return ipc.subscribe((event) => {
      const { type, payload } = event;
      const jobId = payload.job_id;
      if (!jobId) return;

      switch (type) {
        case "job.progress":
          handlers.current.onProgress?.(
            jobId,
            payload.percent ?? 0,
            payload.speed ?? null,
            payload.eta ?? null,
          );
          break;
        case "job.state_changed":
          if (payload.state) {
            handlers.current.onStateChanged?.(jobId, payload.state);
          }
          break;
        case "job.completed":
          handlers.current.onCompleted?.(jobId, payload.path);
          break;
        case "job.failed":
          handlers.current.onFailed?.(jobId, payload.error_message ?? undefined);
          break;
        default:
          break;
      }
    });
  }, []);
}
