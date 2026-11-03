/**
 * Shared feature components: the URL input and the job row.
 */

import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  CircleDashed,
  Clock,
  Loader2,
  PauseCircle,
  PlayCircle,
  RotateCcw,
  XCircle,
} from "lucide-react";

import { Badge, Button, Progress, cn } from "@/components/ui";
import { formatDuration, formatEta, formatSpeed, processingModeLabel } from "@/lib/format";
import type { Job, JobState } from "@/types";

/** Visual treatment for each job state. Colour is never the only signal. */
export const JOB_STATE_META: Record<
  JobState,
  { label: string; tone: "neutral" | "primary" | "secondary" | "success" | "warning" | "error" | "info"; icon: typeof Clock }
> = {
  DISCOVERING: { label: "Discovering", tone: "info", icon: CircleDashed },
  READY: { label: "Ready", tone: "info", icon: CheckCircle2 },
  QUEUED: { label: "Queued", tone: "neutral", icon: Clock },
  DOWNLOADING: { label: "Downloading", tone: "primary", icon: Loader2 },
  PAUSED: { label: "Paused", tone: "warning", icon: PauseCircle },
  PROCESSING: { label: "Processing", tone: "secondary", icon: Loader2 },
  VERIFYING: { label: "Verifying", tone: "secondary", icon: CircleDashed },
  COMPLETED: { label: "Completed", tone: "success", icon: CheckCircle2 },
  FAILED: { label: "Failed", tone: "error", icon: XCircle },
  CANCELLED: { label: "Cancelled", tone: "neutral", icon: XCircle },
};

export function JobStateBadge({ state }: { state: JobState }) {
  const meta = JOB_STATE_META[state];
  const Icon = meta.icon;
  return (
    <Badge tone={meta.tone}>
      <Icon
        className={cn(
          "size-3",
          (state === "DOWNLOADING" || state === "PROCESSING") && "animate-spin",
        )}
        aria-hidden
      />
      {meta.label}
    </Badge>
  );
}

/** The primary URL entry field with inline validation. */
export function UrlInput({
  value,
  onChange,
  onSubmit,
  disabled,
  error,
  hint,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled?: boolean;
  error?: string | null;
  hint?: string;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <div>
      <div
        className={cn(
          "flex items-center gap-2 rounded-xl border bg-surface px-3 transition-colors",
          error
            ? "border-error"
            : focused
              ? "border-primary ring-2 ring-primary/20"
              : "border-border",
        )}
      >
        <input
          type="url"
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !disabled) onSubmit();
          }}
          placeholder="Paste a YouTube video or playlist URL…"
          spellCheck={false}
          autoComplete="off"
          aria-label="Source URL"
          aria-invalid={Boolean(error)}
          className="h-12 min-w-0 flex-1 bg-transparent text-sm text-text outline-none placeholder:text-muted/60 disabled:opacity-60"
        />
        {error ? (
          <AlertCircle className="size-4 shrink-0 text-error" aria-label={error} />
        ) : null}
        <Button onClick={onSubmit} disabled={disabled || !value.trim()}>
          {disabled ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
          Inspect
        </Button>
      </div>
      {error ? (
        <p className="mt-1.5 text-xs text-error">{error}</p>
      ) : hint ? (
        <p className="mt-1.5 text-xs text-muted">{hint}</p>
      ) : null}
    </div>
  );
}

/** A compact job row with progress and controls. */
export function JobRow({
  job,
  onPause,
  onResume,
  onCancel,
  onRetry,
  actions,
}: {
  job: Job;
  onPause?: (id: string) => void;
  onResume?: (id: string) => void;
  onCancel?: (id: string) => void;
  onRetry?: (id: string) => void;
  actions?: React.ReactNode;
}) {
  const active = job.state === "DOWNLOADING" || job.state === "PROCESSING" || job.state === "VERIFYING";
  const terminal = job.state === "COMPLETED" || job.state === "FAILED" || job.state === "CANCELLED";

  return (
    <div className="px-4 py-3 transition-colors hover:bg-surface-sunken/50">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className="truncate text-sm font-medium text-text">
              {job.title || job.config?.url || "Untitled job"}
            </p>
            <JobStateBadge state={job.state} />
            {job.priority !== "NORMAL" ? (
              <Badge tone={job.priority === "URGENT" ? "error" : "warning"}>{job.priority}</Badge>
            ) : null}
          </div>

          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted">
            {job.config?.processing_mode ? (
              <span>{processingModeLabel(job.config.processing_mode)}</span>
            ) : null}
            {job.config?.container ? <span>{job.config.container.toUpperCase()}</span> : null}
            {job.config?.output_dir ? (
              <span className="truncate" title={job.config.output_dir}>
                {job.config.output_dir}
              </span>
            ) : null}
            {job.attempt_no > 1 ? <span>Attempt {job.attempt_no}</span> : null}
          </div>

          {job.error_message ? (
            <p className="mt-1.5 flex items-start gap-1.5 text-[11px] text-error">
              <AlertCircle className="mt-px size-3 shrink-0" aria-hidden />
              <span>
                {job.error_code ? <strong className="font-medium">{job.error_code}: </strong> : null}
                {job.error_message}
              </span>
            </p>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {actions}
          {onPause && job.state === "DOWNLOADING" ? (
            <Button variant="ghost" size="icon" title="Pause" onClick={() => onPause(job.id)}>
              <PauseCircle className="size-4" aria-hidden />
            </Button>
          ) : null}
          {onResume && job.state === "PAUSED" ? (
            <Button variant="ghost" size="icon" title="Resume" onClick={() => onResume(job.id)}>
              <PlayCircle className="size-4" aria-hidden />
            </Button>
          ) : null}
          {onRetry && (job.state === "FAILED" || job.state === "CANCELLED") ? (
            <Button variant="ghost" size="icon" title="Retry" onClick={() => onRetry(job.id)}>
              <RotateCcw className="size-4" aria-hidden />
            </Button>
          ) : null}
          {onCancel && !terminal ? (
            <Button variant="ghost" size="icon" title="Cancel" onClick={() => onCancel(job.id)}>
              <XCircle className="size-4" aria-hidden />
            </Button>
          ) : null}
        </div>
      </div>

      {active ? (
        <div className="mt-2.5">
          <Progress value={job.percent} tone={job.state === "PROCESSING" ? "secondary" : "primary"} />
          <div className="mt-1 flex items-center justify-between text-[11px] text-muted">
            <span className="tabular-nums">{job.percent.toFixed(1)}%</span>
            <span className="tabular-nums">
              {formatSpeed(job.speed)} · ETA {formatEta(job.eta)}
            </span>
          </div>
        </div>
      ) : null}

      {job.state === "COMPLETED" && job.config ? (
        <p className="mt-1.5 text-[11px] text-muted">
          Saved to {job.config.output_dir}
        </p>
      ) : null}
    </div>
  );
}

/** A duration chip used in format and playlist rows. */
export function DurationChip({ seconds }: { seconds: number | null | undefined }) {
  return (
    <span className="rounded bg-surface-sunken px-1.5 py-0.5 font-mono text-[10px] text-muted">
      {formatDuration(seconds)}
    </span>
  );
}
