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

/** How often the job list is refreshed from the database. */
const POLL_INTERVAL_MS = 2000;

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
  useEffect(() => {
    const timer = window.setInterval(() => {
      void refresh();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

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
