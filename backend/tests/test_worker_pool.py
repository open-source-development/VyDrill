"""Tests for the bounded worker pool (architecture §12.1)."""

from __future__ import annotations

import threading
import time

from vydrill_engine.download.worker import WorkerPool


class RecordingExecutor:
    """An executor that records which jobs ran and tracks peak concurrency."""

    def __init__(self, delay: float = 0.05) -> None:
        self.delay = delay
        self.executed: list[str] = []
        self.cancelled: list[str] = []
        self.max_concurrent = 0
        self._current = 0
        self._lock = threading.Lock()
        self._done = threading.Event()

    def execute(self, job_id: str, cancel_event: threading.Event) -> None:
        with self._lock:
            self.executed.append(job_id)
            self._current += 1
            self.max_concurrent = max(self.max_concurrent, self._current)
        try:
            if cancel_event.wait(self.delay):
                with self._lock:
                    self.cancelled.append(job_id)
        finally:
            with self._lock:
                self._current -= 1
        self._done.set()


def test_worker_runs_a_submitted_job() -> None:
    executor = RecordingExecutor()
    pool = WorkerPool(executor=executor, concurrency=1)
    pool.start()
    try:
        pool.submit("job-1")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "job-1" not in executor.executed:
            time.sleep(0.01)
        assert "job-1" in executor.executed
    finally:
        pool.stop()


def test_concurrency_is_bounded() -> None:
    executor = RecordingExecutor(delay=0.2)
    pool = WorkerPool(executor=executor, concurrency=2)
    pool.start()
    try:
        for index in range(6):
            pool.submit(f"job-{index}")
        # Wait until every job has had a chance to run.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and len(executor.executed) < 6:
            time.sleep(0.02)
        # The pool must never run more than `concurrency` jobs at once.
        assert executor.max_concurrent <= 2
        assert len(executor.executed) == 6
    finally:
        pool.stop()


def test_cancelled_job_is_skipped() -> None:
    executor = RecordingExecutor(delay=0.2)
    pool = WorkerPool(executor=executor, concurrency=1)
    pool.start()
    try:
        pool.cancel("job-x")
        pool.submit("job-x")
        time.sleep(0.5)
        assert "job-x" not in executor.executed
    finally:
        pool.stop()


def test_cancellation_interrupts_a_running_job() -> None:
    executor = RecordingExecutor(delay=5.0)
    pool = WorkerPool(executor=executor, concurrency=1)
    pool.start()
    try:
        pool.submit("job-1")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "job-1" not in executor.executed:
            time.sleep(0.01)
        pool.cancel("job-1")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "job-1" not in executor.cancelled:
            time.sleep(0.01)
        assert "job-1" in executor.cancelled
    finally:
        pool.stop()


def test_stop_cancels_in_flight_jobs() -> None:
    executor = RecordingExecutor(delay=5.0)
    pool = WorkerPool(executor=executor, concurrency=1)
    pool.start()
    pool.submit("job-1")
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and "job-1" not in executor.executed:
        time.sleep(0.01)
    pool.stop(timeout=3)
    assert "job-1" in executor.cancelled
