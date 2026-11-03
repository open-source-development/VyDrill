"""Job orchestration (architecture §9.4, §12.2).

The job service owns the state machine, drives the source adapter, runs FFmpeg
post-processing, verifies outputs and writes the library record. It is the only
place that mutates job state.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from ..diagnostics.logging import get_logger
from ..domain.errors import (
    MediaProcessError,
    SourceError,
    VyDrillError,
)
from ..domain.jobs import JobPriority, JobState, validate_transition
from ..domain.models import (
    Job,
    JobConfig,
    MediaInfo,
    OutputFile,
    PlaylistInfo,
    ProcessingMode,
)
from ..download.filenames import build_filename, ensure_within, resolve_collision
from ..media.probe import MediaProbeService
from ..media.process import MediaProcessService
from ..media.verify import OutputVerifier
from ..persistence.repositories import (
    JobRepository,
    LibraryRepository,
    OutputRepository,
)
from ..platform.binaries import BinaryManager
from ..source_adapters.base import SourceAdapter
from ..source_adapters.registry import SourceRegistry
from .profiles import Profile
from .url_policy import UrlPolicyService

#: Sink for lifecycle events: ``(job_id, event_type, payload)``.
EventSink = Callable[[str, str, dict], None]

logger = get_logger("jobs")


class JobService:
    """Create, run and reconcile download / conversion jobs."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        outputs: OutputRepository,
        library: LibraryRepository,
        registry: SourceRegistry,
        binaries: BinaryManager,
        probe: MediaProbeService,
        processor: MediaProcessService,
        verifier: OutputVerifier,
        url_policy: UrlPolicyService,
        playlist_concurrency: int = 2,
        on_event: EventSink | None = None,
    ) -> None:
        self.jobs = jobs
        self.outputs = outputs
        self.library = library
        self.registry = registry
        self.binaries = binaries
        self.probe = probe
        self.processor = processor
        self.verifier = verifier
        self.url_policy = url_policy
        self.playlist_concurrency = max(1, playlist_concurrency)
        self.on_event = on_event
        self._lock = threading.RLock()

    # -- event plumbing -----------------------------------------------------

    def _emit(self, job_id: str, event_type: str, payload: dict[str, Any] | None = None) -> None:
        payload = payload or {}
        with contextlib.suppress(Exception):
            self.jobs.add_event(job_id, event_type, payload)
        if self.on_event:
            with contextlib.suppress(Exception):
                self.on_event(job_id, event_type, payload)

    def _set_state(
        self,
        job: Job,
        target: JobState,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Transition a job, validating the move against the state machine."""
        with self._lock:
            validate_transition(job.state, target)
            self.jobs.update_state(
                job.id,
                target,
                error_code=error_code,
                error_message=error_message,
            )
            job.state = target
            job.updated_at = time.time()
            self._emit(
                job.id,
                "job.state_changed",
                {
                    "state": target.value,
                    "previous_state": None,
                    "error_code": error_code,
                    "error_message": error_message,
                },
            )

    def _ensure_state(
        self,
        job: Job,
        target: JobState,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Transition a job unless it is already in ``target``.

        The state machine forbids self-transitions (architecture §4.1), so
        idempotent call sites use this helper instead of :meth:`_set_state`.
        """
        with self._lock:
            if job.state == target:
                return
        self._set_state(
            job,
            target,
            error_code=error_code,
            error_message=error_message,
        )

    # -- creation -----------------------------------------------------------

    def create_job(
        self,
        config: JobConfig,
        *,
        adapter_key: str | None = None,
        priority: JobPriority = JobPriority.NORMAL,
        parent_job_id: str | None = None,
        item_id: str | None = None,
        source_key: str | None = None,
        title: str | None = None,
    ) -> Job:
        """Create and persist a job in the QUEUED state."""
        self.url_policy.validate_or_raise(config.url)
        output_dir = Path(config.output_dir).expanduser()
        if not output_dir.exists():
            raise VyDrillError(
                f"The output folder does not exist: {output_dir}",
                code="INPUT_INVALID_OUTPUT_PATH",
            )

        job = Job(
            state=JobState.QUEUED,
            priority=priority,
            config=config,
            parent_job_id=parent_job_id,
            item_id=item_id,
            source_key=source_key,
            title=title,
        )
        self.jobs.create(job)
        self._emit(job.id, "job.created", {"title": title, "url": config.url})
        return job

    def create_playlist_jobs(
        self,
        playlist: PlaylistInfo,
        config: JobConfig,
        selected_keys: list[str],
        *,
        profile: Profile | None = None,
        priority: JobPriority = JobPriority.NORMAL,
    ) -> tuple[Job, list[Job]]:
        """Create a parent job plus one child job per selected playlist item."""
        selected = set(selected_keys)
        entries = [e for e in playlist.entries if not selected or e.source_key in selected]

        parent_config = JobConfig.from_dict(config.to_dict())
        parent_config.playlist = True
        parent_config.extra["playlist"] = True
        parent_config.extra["playlist_title"] = playlist.title

        parent = Job(
            state=JobState.QUEUED,
            priority=priority,
            config=parent_config,
            title=playlist.title,
            source_key=playlist.source_key,
        )
        self.jobs.create(parent)
        self._emit(parent.id, "job.created", {"title": playlist.title, "playlist": True})

        children: list[Job] = []
        for entry in entries:
            child_config = JobConfig.from_dict(config.to_dict())
            child_config.url = entry.url
            child_config.playlist = True
            child_config.playlist_items = [entry.source_key]
            child_config.extra["playlist_title"] = playlist.title
            child_config.extra["index"] = entry.ordinal + 1
            child_config.extra["adapter_key"] = playlist.adapter_key

            child = self.create_job(
                child_config,
                adapter_key=playlist.adapter_key,
                priority=priority,
                parent_job_id=parent.id,
                source_key=entry.source_key,
                title=entry.title,
            )
            children.append(child)

        return parent, children

    # -- execution ----------------------------------------------------------

    def execute(self, job_id: str, cancel_event: threading.Event) -> None:
        """Run a job to completion. Called by the worker pool."""
        job = self.jobs.get(job_id)
        if job is None or job.config is None:
            return

        attempt_no = job.attempt_no + 1
        self.jobs.db.execute(
            "UPDATE download_job SET attempt_no = ?, updated_at = ? WHERE id = ?",
            (attempt_no, time.time(), job_id),
        )
        self.jobs.db.commit()
        attempt_id = self.jobs.start_attempt(job_id, attempt_no)

        try:
            if job.config.playlist:
                self._execute_playlist(job, cancel_event)
            else:
                self._execute_single(job, cancel_event)
        except VyDrillError as exc:
            self.jobs.end_attempt(attempt_id, "FAILED", exc.code)
            self._fail(job, exc)
            raise
        except Exception as exc:
            self.jobs.end_attempt(attempt_id, "FAILED", "INTERNAL_ERROR")
            self._fail(job, VyDrillError(str(exc)[:300], code="INTERNAL_ERROR"))
            raise

    def _fail(self, job: Job, exc: VyDrillError) -> None:
        try:
            self._set_state(job, JobState.FAILED, error_code=exc.code, error_message=exc.message)
            self._emit(job.id, "job.failed", exc.to_dict())
        except VyDrillError:
            # Already terminal — nothing more to do.
            pass

    def _execute_playlist(self, job: Job, cancel_event: threading.Event) -> None:
        """Run a playlist parent job by driving its children.

        The parent owns child execution: children are never handed to the
        worker pool directly, so a playlist item can never be downloaded
        twice. Concurrency is bounded by ``playlist_concurrency``.
        """
        children = self.jobs.list_jobs(parent_job_id=job.id)
        if not children:
            self._set_state(job, JobState.VERIFYING)
            self._set_state(job, JobState.COMPLETED)
            self._emit(job.id, "job.completed", {"items": 0})
            return

        self._set_state(job, JobState.DOWNLOADING)

        # Items that already succeeded are not repeated when a playlist is
        # retried after a partial failure.
        pending = [child for child in children if child.state != JobState.COMPLETED]
        completed = len(children) - len(pending)
        failed = 0
        cancelled = 0

        if pending:
            for child in pending:
                self._requeue_child(child)
            completed_now, failed_now, cancelled_now = self._run_children(pending, cancel_event)
            completed += completed_now
            failed += failed_now
            cancelled += cancelled_now

        if cancel_event.is_set() or cancelled:
            self._set_state(job, JobState.CANCELLED)
            return

        if failed == 0:
            # Architecture §4.1: DOWNLOADING may only reach COMPLETED via
            # VERIFYING, so the parent walks the same path as a single item.
            self._set_state(job, JobState.VERIFYING)
            self._set_state(job, JobState.COMPLETED)
        else:
            self._set_state(
                job,
                JobState.FAILED,
                error_code="SOURCE_PARTIAL_FAILURE",
                error_message=f"{failed} of {len(children)} items failed.",
            )
        self._emit(
            job.id,
            "job.completed" if failed == 0 else "job.failed",
            {
                "completed": completed,
                "failed": failed,
                "total": len(children),
            },
        )

    def _requeue_child(self, child: Job) -> None:
        """Return a child job to QUEUED so it can run again."""
        if child.state in (JobState.FAILED, JobState.CANCELLED, JobState.PAUSED):
            self.jobs.update_state(
                child.id,
                JobState.QUEUED,
                error_code=None,
                error_message=None,
            )
            self.jobs.update_progress(child.id, 0.0, None, None)
            child.state = JobState.QUEUED

    def _run_children(
        self,
        children: list[Job],
        cancel_event: threading.Event,
    ) -> tuple[int, int, int]:
        """Execute playlist children with bounded concurrency.

        Returns:
            A ``(completed, failed, cancelled)`` count triple.
        """
        completed = failed = cancelled = 0

        def run(child: Job) -> None:
            try:
                self._run_child(child, cancel_event)
            except VyDrillError:
                # The child already recorded its own failure state.
                pass
            except Exception:  # pragma: no cover - defensive
                logger.exception(
                    "playlist child crashed",
                    extra={"component": "jobs", "job_id": child.id},
                )

        workers = max(1, min(self.playlist_concurrency, len(children)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="vydrill-playlist") as pool:
            futures = {pool.submit(run, child): child for child in children}
            for future in as_completed(futures):
                child = futures[future]
                future.exception()  # re-raise nothing; state was recorded above
                state = child.state
                refreshed = self.jobs.get(child.id)
                if refreshed is not None:
                    state = refreshed.state
                if state == JobState.COMPLETED:
                    completed += 1
                elif state == JobState.CANCELLED:
                    cancelled += 1
                else:
                    failed += 1

        return completed, failed, cancelled

    def _execute_single(self, job: Job, cancel_event: threading.Event) -> None:
        """Run a single-item job."""
        self._run_child(job, cancel_event)

    def _run_child(self, job: Job, cancel_event: threading.Event) -> None:
        """Retrieve and process one media item."""
        assert job.config is not None
        config = job.config

        adapter = self.registry.resolve(config.url)
        self._ensure_state(job, JobState.DOWNLOADING)

        info = adapter.discover(config.url, cancel_event=cancel_event)
        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        if job.title is None:
            job.title = info.title
            self.jobs.update_state(job.id, job.state, title=info.title)

        # Resolve the concrete file name and destination.
        output_path = self._resolve_output_path(job, info, config)

        # Download.
        self._emit(job.id, "job.progress", {"percent": 0.0, "phase": "downloading"})
        produced_path = self._download(adapter, info, config, output_path, job, cancel_event)

        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        # Post-process / remux when the requested container differs.
        final_path = self._post_process(job, info, config, produced_path, cancel_event)

        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        # Verify.
        self._set_state(job, JobState.VERIFYING)
        expect_video = config.processing_mode != ProcessingMode.AUDIO_EXTRACT
        expect_audio = config.processing_mode != ProcessingMode.AUDIO_EXTRACT or bool(
            config.audio_format
        )
        try:
            probe = self.verifier.verify(
                final_path,
                expect_video=expect_video,
                expect_audio=expect_audio,
                expected_duration=info.duration,
            )
        except VyDrillError as exc:
            self._fail(job, exc)
            raise

        # Record the output and index it in the library.
        output = OutputFile(
            job_id=job.id,
            path=str(final_path),
            container=probe.format_name,
            video_codec=probe.video_streams[0].get("codec_name") if probe.video_streams else None,
            audio_codec=probe.audio_streams[0].get("codec_name") if probe.audio_streams else None,
            size_bytes=probe.size_bytes or 0,
            sha256=self.verifier.sha256(final_path),
            verified_at=time.time(),
            partial=False,
        )
        self.outputs.create(output)
        self.library.index(output, info.title)

        self._set_state(job, JobState.COMPLETED)
        self.jobs.update_progress(job.id, 100.0, None, None)
        self._emit(job.id, "job.progress", {"percent": 100.0, "phase": "completed"})
        self._emit(
            job.id,
            "job.completed",
            {
                "path": str(final_path),
                "size_bytes": output.size_bytes,
                "duration": probe.duration,
            },
        )

    # -- output path --------------------------------------------------------

    def _resolve_output_path(self, job: Job, info: MediaInfo, config: JobConfig) -> Path:
        """Compute the destination path, applying the naming template."""
        output_dir = Path(config.output_dir).expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)

        ext = config.container or self._guess_extension(info, config)
        filename = build_filename(
            config.filename_template,
            title=info.title,
            ext=ext,
            creator=info.creator,
            source_key=info.source_key,
            upload_date=info.upload_date,
            height=self._selected_height(info, config),
            index=config.extra.get("index"),
            playlist=config.extra.get("playlist_title"),
        )

        path, exists = resolve_collision(output_dir, filename, config.overwrite)
        if exists and config.overwrite == "skip":
            raise VyDrillError(
                f"A file named {filename} already exists and the policy is to skip.",
                code="STORAGE_FILE_COLLISION",
            )
        ensure_within(output_dir, path)
        return path

    @staticmethod
    def _guess_extension(info: MediaInfo, config: JobConfig) -> str:
        if config.processing_mode == ProcessingMode.AUDIO_EXTRACT:
            return config.audio_format or "m4a"
        if config.container:
            return config.container
        for fmt in info.video_formats():
            if fmt.ext:
                return fmt.ext
        for fmt in info.audio_formats():
            if fmt.ext:
                return fmt.ext
        return "mp4"

    @staticmethod
    def _selected_height(info: MediaInfo, config: JobConfig) -> int | None:
        if config.video_height:
            return config.video_height
        for fmt in info.formats:
            if fmt.format_id == config.video_format_id:
                return fmt.height
        best = [f.height for f in info.video_formats() if f.height]
        return max(best) if best else None

    # -- retrieval ----------------------------------------------------------

    def _download(
        self,
        adapter: SourceAdapter,
        info: MediaInfo,
        config: JobConfig,
        output_path: Path,
        job: Job,
        cancel_event: threading.Event,
    ) -> Path:
        """Retrieve the media using the source adapter.

        Returns:
            The path of the file actually produced, which may differ in
            extension from the planned path.
        """
        try:
            import yt_dlp
        except ImportError as exc:  # pragma: no cover
            raise SourceError(
                "yt-dlp is not available in the engine.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            ) from exc

        opts = adapter.download_options(info, config)
        opts.update(
            {
                "outtmpl": str(output_path.with_suffix("")) + ".%(ext)s",
                "progress_hooks": [self._progress_hook(job)],
                "postprocessor_hooks": [self._postprocessor_hook(job)],
                "overwrites": True,
                "continuedl": True,
                "windowsfilenames": True,
                "restrictfilenames": False,
                "merge_output_format": opts.get("merge_output_format") or config.container or "mp4",
            }
        )

        # Point yt-dlp at our resolved FFmpeg so bundled binaries are used.
        try:
            ffmpeg_path = self.binaries.ffmpeg_path()
            opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
        except VyDrillError:
            pass  # yt-dlp will fall back to its own resolution

        if config.limit_rate:
            opts["ratelimit"] = _rate_bytes(config.limit_rate)
        if config.proxy:
            opts["proxy"] = config.proxy
        if config.cookies_from_browser:
            opts["cookiesfrombrowser"] = (config.cookies_from_browser,)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([config.url])
        except Exception as exc:
            if cancel_event.is_set():
                raise MediaProcessError(
                    "Download cancelled.", code="MEDIA_PROCESS_CANCELLED"
                ) from exc
            raise _as_source_error(exc, config.url) from exc

        if cancel_event.is_set():
            raise MediaProcessError("Download cancelled.", code="MEDIA_PROCESS_CANCELLED")

        # yt-dlp may have chosen a different extension than requested.
        produced = _find_produced_file(output_path)
        if produced is None:
            raise MediaProcessError(
                "The source returned no media file.",
                code="MEDIA_NO_OUTPUT",
            )
        return produced

    def _progress_hook(self, job: Job) -> Callable[[dict[str, Any]], None]:
        """Build a yt-dlp progress hook that publishes UI updates."""
        last_update = [0.0]

        def hook(data: dict) -> None:
            status = data.get("status")
            now = time.monotonic()
            if status == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                downloaded = data.get("downloaded_bytes") or 0
                percent = (downloaded / total * 100.0) if total else 0.0
                speed = data.get("speed")
                eta = data.get("eta")
                # Throttle persistence and UI spam to ~4 updates/second.
                if now - last_update[0] >= 0.25 or percent >= 100.0:
                    last_update[0] = now
                    self.jobs.update_progress(job.id, percent, speed, eta)
                    self._emit(
                        job.id,
                        "job.progress",
                        {
                            "percent": percent,
                            "speed": speed,
                            "eta": eta,
                            "phase": "downloading",
                            "downloaded_bytes": downloaded,
                            "total_bytes": total,
                        },
                    )
            elif status == "finished":
                self.jobs.update_progress(job.id, 100.0, None, None)
                self._emit(job.id, "job.progress", {"percent": 100.0, "phase": "retrieving"})

        return hook

    def _postprocessor_hook(self, job: Job) -> Callable[[dict[str, Any]], None]:
        def hook(data: dict) -> None:
            if data.get("status") == "started":
                self._emit(job.id, "job.progress", {"phase": "processing"})

        return hook

    # -- post-processing ----------------------------------------------------

    def _post_process(
        self,
        job: Job,
        info: MediaInfo,
        config: JobConfig,
        output_path: Path,
        cancel_event: threading.Event,
    ) -> Path:
        """Remux when needed so the file matches the requested container."""
        produced: Path = output_path
        requested = (config.container or "").lower().lstrip(".")

        if not requested or not produced.exists():
            return produced

        actual = produced.suffix.lower().lstrip(".")
        if actual == requested:
            return produced

        # Only remux when the codecs are compatible with the target container.
        target = produced.with_suffix(f".{requested}")
        ensure_within(produced.parent, target)

        self._set_state(job, JobState.PROCESSING)
        args = self.processor.build_remux_args(
            self.binaries.ffmpeg_path(), str(produced), str(target)
        )
        try:
            result = self.processor.run(
                args,
                cancel_event=cancel_event,
                total_duration=info.duration,
                progress=lambda p, s, e: self._emit(
                    job.id,
                    "job.progress",
                    {
                        "percent": p,
                        "speed": s,
                        "eta": e,
                        "phase": "processing",
                    },
                ),
            )
        except VyDrillError:
            if produced.exists():
                produced.unlink(missing_ok=True)
            raise

        if not result.ok or not target.exists():
            if produced.exists():
                produced.unlink(missing_ok=True)
            raise MediaProcessError(
                f"FFmpeg could not convert the file to {requested}.",
                details={"stderr": result.stderr[-800:]},
            )

        produced.unlink(missing_ok=True)
        return target

    # -- control ------------------------------------------------------------

    def retry(self, job_id: str) -> Job:
        """Requeue a failed or cancelled job."""
        job = self.jobs.get(job_id)
        if job is None:
            raise VyDrillError("Job not found.", code="INPUT_INVALID_OPTION")
        if job.state not in (JobState.FAILED, JobState.CANCELLED):
            raise VyDrillError(
                f"Only failed or cancelled jobs can be retried (this one is {job.state.value}).",
                code="INPUT_INVALID_OPTION",
            )
        with self._lock:
            self.jobs.update_state(job.id, JobState.QUEUED, error_code=None, error_message=None)
            self.jobs.update_progress(job.id, 0.0, None, None)
        job.state = JobState.QUEUED
        self._emit(job.id, "job.state_changed", {"state": JobState.QUEUED.value})
        return job

    def cancel(self, job_id: str) -> bool:
        """Cancel a job and any children."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        children = self.jobs.list_jobs(parent_job_id=job_id)
        for child in children:
            if child.state.value not in {"COMPLETED", "FAILED", "CANCELLED"}:
                self.jobs.update_state(child.id, JobState.CANCELLED)
        if job.state.value not in {"COMPLETED", "FAILED", "CANCELLED"}:
            self.jobs.update_state(job.id, JobState.CANCELLED)
            self._emit(job_id, "job.state_changed", {"state": JobState.CANCELLED.value})
        return True

    def pause(self, job_id: str) -> bool:
        """Pause a downloading job when the source supports it."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        if job.state != JobState.DOWNLOADING:
            return False
        self.jobs.update_state(job.id, JobState.PAUSED)
        self._emit(job_id, "job.state_changed", {"state": JobState.PAUSED.value})
        return True

    def resume(self, job_id: str) -> bool:
        """Resume a paused job."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        if job.state != JobState.PAUSED:
            return False
        self.jobs.update_state(job.id, JobState.QUEUED)
        self._emit(job_id, "job.state_changed", {"state": JobState.QUEUED.value})
        return True


# -- helpers ----------------------------------------------------------------


def _find_produced_file(planned: Path) -> Path | None:
    """Locate the file yt-dlp actually produced for a planned output path."""
    stem = planned.with_suffix("")
    candidates = sorted(planned.parent.glob(f"{stem.name}.*"))
    # Ignore metadata sidecar files.
    for candidate in candidates:
        if candidate.suffix.lower() in {".part", ".ytdl", ".json", ".temp"}:
            continue
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _rate_bytes(rate: str) -> int | None:
    text = (rate or "").strip().upper()
    try:
        if text.endswith("K"):
            return int(float(text[:-1]) * 1000)
        if text.endswith("M"):
            return int(float(text[:-1]) * 1_000_000)
        return int(float(text))
    except ValueError:
        return None


def _as_source_error(exc: Exception, url: str) -> VyDrillError:
    from ..source_adapters.youtube import _translate_error

    if isinstance(exc, VyDrillError):
        return exc
    if exc.__class__.__name__ == "DownloadError":
        return _translate_error(exc, url)
    message = str(exc)
    if "cancelled" in message.lower():
        return MediaProcessError(message, code="MEDIA_PROCESS_CANCELLED")
    return SourceError(message[:300], code="SOURCE_DOWNLOAD_FAILED", retryable=True)
