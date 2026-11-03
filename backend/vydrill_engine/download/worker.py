"""Download worker pool (architecture §12.1).

A bounded pool of worker threads consumes queued jobs. Download concurrency and
transcode concurrency are separate limits, per the performance policy in
§5.2: downloads default to 2, transcodes default to 1.

Every job has a cancellation event so the UI can stop an in-flight transfer or
FFmpeg process promptly.
"""

from __future__ import annotations

import contextlib
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..domain.errors import VyDrillError

#: Callback used by workers to publish progress and state changes.
ProgressSink = Callable[[str, str, dict], None]


class JobExecutor(Protocol):
    """The interface the worker pool needs from the job service."""

    def execute(self, job_id: str, cancel_event: threading.Event) -> None: ...


@dataclass
class WorkerPool:
    """A bounded, cancellable worker pool.

    Args:
        executor: Runs a single job to completion.
        concurrency: Maximum number of simultaneous jobs.
        name: Thread-name prefix used in logs.
        on_event: Sink for lifecycle notifications.
    """

    executor: JobExecutor
    concurrency: int = 2
    name: str = "vydrill-worker"
    on_event: ProgressSink | None = None

    _queue: queue.Queue[str] = field(default_factory=queue.Queue, init=False, repr=False)
    _threads: list[threading.Thread] = field(default_factory=list, init=False, repr=False)
    _cancel_events: dict[str, threading.Event] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _running: bool = False
    _stopping: bool = False

    def start(self) -> None:
        """Start the worker threads."""
        if self._running:
            return
        self._running = True
        self._stopping = False
        for index in range(max(1, self.concurrency)):
            thread = threading.Thread(
                target=self._worker_loop, name=f"{self.name}-{index}", daemon=True
            )
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the pool, cancelling any in-flight jobs."""
        self._stopping = True
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(timeout=remaining)
        self._threads.clear()
        self._running = False

    def submit(self, job_id: str) -> None:
        """Queue a job for execution."""
        with self._lock:
            self._cancel_events.setdefault(job_id, threading.Event())
        self._queue.put(job_id)

    def cancel(self, job_id: str) -> bool:
        """Signal cancellation for a job. Returns True if it was signalled."""
        with self._lock:
            event = self._cancel_events.get(job_id)
            if event is None:
                # The job may still be sitting in the queue; create an event so
                # it is skipped when the worker picks it up.
                event = threading.Event()
                self._cancel_events[job_id] = event
            event.set()
            return True

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            event = self._cancel_events.get(job_id)
            return bool(event and event.is_set())

    def cancel_all(self) -> None:
        with self._lock:
            for event in self._cancel_events.values():
                event.set()

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    @property
    def active(self) -> int:
        with self._lock:
            return sum(1 for e in self._cancel_events.values() if e.is_set() is False)

    # -- internals ----------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stopping:
            try:
                job_id = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue

            try:
                with self._lock:
                    event = self._cancel_events.setdefault(job_id, threading.Event())

                if event.is_set():
                    self._emit(job_id, "job.cancelled", {"reason": "cancelled_before_start"})
                    continue

                self._emit(job_id, "job.started", {})
                try:
                    self.executor.execute(job_id, event)
                except VyDrillError as exc:
                    self._emit(job_id, "job.failed", exc.to_dict())
                except Exception as exc:
                    self._emit(
                        job_id,
                        "job.failed",
                        {
                            "code": "INTERNAL_ERROR",
                            "message": str(exc)[:300],
                            "retryable": False,
                        },
                    )
            finally:
                with self._lock:
                    self._cancel_events.pop(job_id, None)
                self._queue.task_done()

    def _emit(self, job_id: str, event_type: str, payload: dict) -> None:
        if self.on_event:
            with contextlib.suppress(Exception):
                self.on_event(job_id, event_type, payload)
