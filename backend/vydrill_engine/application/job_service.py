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
    UnsupportedCodecError,
    VyDrillError,
)
from ..domain.jobs import JobPriority, JobState, validate_transition
from ..domain.models import (
    Job,
    JobConfig,
    MediaInfo,
    MediaKind,
    OutputFile,
    PlaylistInfo,
    ProcessingMode,
)
from ..download.filenames import (
    build_filename,
    ensure_within,
    resolve_collision,
    stem_of,
)
from ..media.capabilities import CapabilitySnapshot
from ..media.formats import (
    AUDIO_CODECS,
    AUDIO_OUTPUT_FORMATS,
    VIDEO_CONTAINERS,
    resolve_audio_encoder,
    resolve_encoder,
)
from ..media.probe import MediaProbeService
from ..media.process import MediaProcessService, audio_filter_for
from ..media.verify import OutputVerifier
from ..persistence.repositories import (
    JobRepository,
    LibraryRepository,
    OutputRepository,
)
from ..platform.binaries import BinaryManager
from ..platform.paths import default_download_dir, detect_platform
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
        capabilities: Callable[[], CapabilitySnapshot] | None = None,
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
        self._capabilities = capabilities or (lambda: CapabilitySnapshot())
        self.on_event = on_event
        self._lock = threading.RLock()

    @property
    def capabilities(self) -> CapabilitySnapshot:
        """The current FFmpeg capability snapshot."""
        return self._capabilities()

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
            previous = job.state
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
                    "previous_state": previous.value,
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
        """Create a parent job plus one child job per selected playlist item.

        ``selected_keys`` may name the items either by their source key or by
        their URL. An empty selection means "every item".
        """
        selected = set(selected_keys)
        entries = [
            e
            for e in playlist.entries
            if not selected or e.source_key in selected or e.url in selected
        ]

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
            if job.config.extra.get("conversion"):
                self._run_conversion(job, cancel_event)
            elif job.config.playlist:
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
        """Move a job to FAILED.

        The method is idempotent: a failure that is reported twice (once by
        the step that failed and once by the executor) must not raise an
        illegal ``FAILED -> FAILED`` transition and hide the real error.
        """
        if job.state == JobState.FAILED:
            return
        try:
            self._set_state(job, JobState.FAILED, error_code=exc.code, error_message=exc.message)
            self._emit(job.id, "job.failed", exc.to_dict())
        except (VyDrillError, ValueError):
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
            except VyDrillError as exc:
                # A child that fails must end in FAILED — the parent reports
                # the failure, but the child itself is what the UI lists.
                self._fail(child, exc)
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception(
                    "playlist child crashed",
                    extra={"component": "jobs", "job_id": child.id},
                )
                self._fail(
                    child,
                    VyDrillError(str(exc)[:300], code="INTERNAL_ERROR"),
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

        # Remember where the file is going. The name is built from the
        # *source's* title, which is not necessarily the title the job
        # carries — the user may have supplied one, and the naming template
        # may not even use it. Recording the resolved path is what lets
        # "delete" find the leftovers of a failed transfer later.
        self._record_output_path(job, config, output_path)

        # Download.
        self._emit(job.id, "job.progress", {"percent": 0.0, "phase": "downloading"})
        produced_path = self._download(adapter, info, config, output_path, job, cancel_event)

        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        # Post-process / remux when the requested container differs.
        final_path = self._post_process(
            job, info, config, produced_path, cancel_event, planned_path=output_path
        )

        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        # Verify.
        self._set_state(job, JobState.VERIFYING)
        expect_video, expect_audio = self._expected_streams(info, config)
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
        self._export_android_output(final_path, job.id)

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

    def _record_output_path(self, job: Job, config: JobConfig, path: Path) -> None:
        """Persist the path a job is going to write to.

        The path is stored in the job's own configuration, so it survives a
        restart and is available to :meth:`delete` even when the transfer
        failed and no output row was ever written.
        """
        existing = config.extra.get("output_path")
        if existing == str(path):
            return
        config.extra["output_path"] = str(path)
        try:
            self.jobs.update_config(job.id, config)
        except Exception:  # pragma: no cover - defensive
            logger.warning(
                "could not record the output path",
                extra={"component": "jobs", "correlation_id": job.id},
            )

    def _export_android_output(self, path: Path, job_id: str) -> None:
        """Copy a finished Android output into user-visible storage.

        The app-owned copy remains the source of truth for the library and
        verifier.  The copy in Downloads (or a Storage Access Framework
        folder chosen by the user) is what other Android applications can
        open.  Export is best-effort: a denied or unavailable destination
        must not discard a media file that was already produced successfully.
        """
        if detect_platform() != "android":
            return
        try:
            from ..platform.android import export_completed_file

            exported = export_completed_file(path)
            if exported:
                self._emit(
                    job_id,
                    "job.exported",
                    {"path": str(path), "exported_path": exported},
                )
        except Exception as exc:  # pragma: no cover - depends on Android OS policy
            logger.warning(
                "could not export the completed output to Android storage",
                extra={"component": "jobs", "correlation_id": job_id, "error": str(exc)},
            )
            self._emit(
                job_id,
                "job.export_failed",
                {"path": str(path), "error": str(exc)},
            )

    def _resolve_output_path(self, job: Job, info: MediaInfo, config: JobConfig) -> Path:
        """Compute the destination path, applying the naming template."""
        # A job that names no destination goes to the operating system's own
        # Downloads folder. An empty path would otherwise mean "the folder
        # the application happens to be started in", which is never what the
        # user meant.
        chosen = (config.output_dir or "").strip()
        output_dir = Path(chosen).expanduser() if chosen else default_download_dir()
        output_dir = output_dir.resolve()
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
    def _selected_kind(info: MediaInfo, format_id: str | None) -> MediaKind | None:
        """Return the kind of the selected source stream, if it is known."""
        if not format_id:
            return None
        for fmt in info.formats:
            if fmt.format_id == format_id:
                return fmt.kind
        return None

    @staticmethod
    def _expected_streams(info: MediaInfo, config: JobConfig) -> tuple[bool, bool]:
        """Decide which streams the produced output has to contain.

        The answer follows the **selection**, not only the processing mode:
        a user who picks an audio-only stream, or writes a raw yt-dlp selector
        such as ``bestaudio``, must not be rejected for producing a file
        without a video track. The verifier still insists that the output
        carries at least one real media stream.

        The logic mirrors :meth:`YtDlpAdapter.build_format_selector`, because
        that selector decides which streams actually end up in the file:

        * ``AUDIO_EXTRACT`` always produces an audio-only file.
        * A raw ``custom_format`` wins over everything else and may resolve to
          an audio-only, a video-only or a merged file.
        * Two explicit ids are merged, so both streams are expected.
        * A single video id selects that stream; a single audio id selects
          audio.
        * Nothing selected means the default "best video + best audio".

        Returns:
            ``(expect_video, expect_audio)``.
        """
        if config.processing_mode == ProcessingMode.AUDIO_EXTRACT:
            return False, True

        custom = config.custom_format
        if custom and str(custom).strip():
            # A raw selector can legitimately resolve to audio-only,
            # video-only or a merged file. Any real media stream is fine.
            return False, False

        has_video_id = bool(config.video_format_id)
        has_audio_id = bool(config.audio_format_id)

        if not has_video_id and not has_audio_id:
            # The default selector is "bv*+ba/b". A source without any video
            # stream (an audio-only feed) still resolves to an audio file.
            has_video_formats = any(
                fmt.kind in (MediaKind.VIDEO, MediaKind.VIDEO_ONLY) for fmt in info.formats
            )
            if info.formats and not has_video_formats:
                return False, True
            return True, True

        video_kind = JobService._selected_kind(info, config.video_format_id)
        audio_kind = JobService._selected_kind(info, config.audio_format_id)

        expect_video = video_kind in (MediaKind.VIDEO, MediaKind.VIDEO_ONLY)
        expect_audio = audio_kind in (MediaKind.AUDIO, MediaKind.AUDIO_ONLY)

        if video_kind == MediaKind.VIDEO:
            # A combined stream carries audio as well.
            expect_audio = True
        elif video_kind is None and has_video_id:
            # The id is unknown to the source listing; trust the selection
            # and require the stream that the selector guarantees.
            expect_video = True

        if audio_kind is None and has_audio_id:
            expect_audio = True

        return expect_video, expect_audio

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

    def _ffmpeg_location(self) -> str | None:
        """Return the exact FFmpeg executable for yt-dlp, when it is known."""
        try:
            return str(self.binaries.ffmpeg_path())
        except VyDrillError:
            return None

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
                # The stem is built from the file name rather than derived from
                # the path, so a title that contains dots keeps all of them.
                "outtmpl": str(output_path.parent / stem_of(output_path.name)) + ".%(ext)s",
                "progress_hooks": [self._progress_hook(job)],
                "postprocessor_hooks": [self._postprocessor_hook(job)],
                "overwrites": True,
                "continuedl": True,
                "windowsfilenames": True,
                "restrictfilenames": False,
                "merge_output_format": opts.get("merge_output_format") or config.container or "mp4",
                # stdout is reserved for the IPC protocol (architecture §9.3), so
                # yt-dlp's own output is routed into the structured log.
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
                "no_color": True,
                "logger": _YtDlpLogger(),
            }
        )

        # Point yt-dlp at the exact resolved FFmpeg executable.  Passing the
        # file rather than its folder is essential for Android's packaged
        # ``libffmpegbin.so``: yt-dlp derives ``libffprobebin.so`` from the
        # same name and can therefore find FFprobe beside it.
        ffmpeg_location = self._ffmpeg_location()
        if ffmpeg_location:
            opts["ffmpeg_location"] = ffmpeg_location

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
            error = _as_source_error(exc)
            if error.code == "SOURCE_CHALLENGE_FAILED":
                # The generic text names the symptom; the adapter's message
                # names the piece that is actually missing on this machine.
                error = SourceError(
                    adapter.challenge_failure_message(),
                    code="SOURCE_CHALLENGE_FAILED",
                    retryable=True,
                )
            raise error from exc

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
        *,
        destination: Path | None = None,
        planned_path: Path | None = None,
    ) -> Path:
        """Apply the requested processing mode to the retrieved file.

        * ``DIRECT`` / ``MERGE`` — yt-dlp already produced the requested
          stream (or merged the two streams itself), so nothing is left to do.
        * ``REMUX`` — copy the streams into another container, no re-encode.
        * ``TRANSCODE`` — decode and re-encode into the requested codec.
        * ``AUDIO_EXTRACT`` — extract (or re-encode) the audio stream only.

        Args:
            destination: Where the processed file must be written. ``None``
                keeps the file beside its source, which is what a download
                needs; a conversion passes the path the user chose.
            planned_path: The name the download was given. The result is
                written under that name, so that a download whose sound was
                improved still arrives as the file the user asked for.
        """
        mode = config.processing_mode

        if mode in (ProcessingMode.DIRECT, ProcessingMode.MERGE):
            # The file is ready as it is — unless the audio was asked to be
            # levelled or carried at a different rate, which takes one more
            # pass over the audio alone.
            return self._maybe_enhance_audio(
                job, info, config, output_path, cancel_event, final_path=planned_path
            )
        if mode == ProcessingMode.REMUX:
            remuxed = self._remux(
                job, info, config, output_path, cancel_event, destination=destination
            )
            # A remux copies the streams, but the user may have asked for the
            # sound to be levelled or carried at a higher rate as well. That
            # needs the audio to be encoded again, so it takes one more pass
            # over the audio alone.
            return self._maybe_enhance_audio(
                job, info, config, remuxed, cancel_event, final_path=planned_path
            )
        if mode == ProcessingMode.TRANSCODE:
            return self._transcode(
                job, info, config, output_path, cancel_event, destination=destination
            )
        if mode == ProcessingMode.AUDIO_EXTRACT:
            return self._extract_audio(
                job, info, config, output_path, cancel_event, destination=destination
            )
        return output_path

    def _processing_target(
        self,
        source: Path,
        extension: str,
        *,
        destination: Path | None = None,
        marker: str = "converted",
    ) -> Path:
        """Return the path the processed file must be written to.

        The processed file must never be the source file: FFmpeg refuses to
        read and write the same path, and overwriting the user's own file
        would destroy it. When the two would collide, a marker is added to
        the name.
        """
        base = destination if destination is not None else source
        target = base.with_suffix(f".{extension}")
        try:
            same_file = target.resolve() == source.resolve()
        except OSError:  # pragma: no cover - defensive
            same_file = False
        if same_file:
            target = target.with_name(f"{target.stem} ({marker}).{extension}")
        return target

    def _run_ffmpeg(
        self,
        job: Job,
        args: list[str],
        *,
        source: Path,
        target: Path,
        info_duration: float | None,
        cancel_event: threading.Event,
        failure_message: str,
        allowed_root: Path | None = None,
        delete_source: bool = True,
        keep_source_on_failure: bool = False,
    ) -> Path:
        """Run one FFmpeg pass, replacing ``source`` with ``target``.

        Args:
            allowed_root: The folder the result must stay inside. Defaults to
                the source's own folder.
            delete_source: Whether the source may be removed afterwards. A
                download may delete its intermediate file; a conversion must
                never delete the user's own file.
            keep_source_on_failure: Whether the source survives a failure.
                The sound of a download is improved in a second pass, and
                that pass must not take the download away with it when it
                does not work: the file the user asked for is worth more
                than the sound they hoped for.
        """
        self._set_state(job, JobState.PROCESSING)
        ensure_within(allowed_root if allowed_root is not None else source.parent, target)

        # The progress is written to the job record as well as announced,
        # and the writing is throttled: the queue reads the record, so a
        # job that is only announced would sit at zero percent there and
        # look as though it had hung.
        last_update = [0.0]

        def report(percent: float, speed: float | None, eta: float | None) -> None:
            now = time.monotonic()
            if now - last_update[0] >= 0.25 or percent >= 100.0:
                last_update[0] = now
                self.jobs.update_progress(job.id, percent, speed, eta)
            self._emit(
                job.id,
                "job.progress",
                {"percent": percent, "speed": speed, "eta": eta, "phase": "processing"},
            )

        try:
            result = self.processor.run(
                args,
                cancel_event=cancel_event,
                total_duration=info_duration,
                progress=report,
            )
        except VyDrillError:
            if delete_source and not keep_source_on_failure and source.exists():
                source.unlink(missing_ok=True)
            raise

        if not result.ok or not target.exists():
            if delete_source and not keep_source_on_failure and source.exists():
                source.unlink(missing_ok=True)
            reason = _ffmpeg_reason(result.stderr)
            raise MediaProcessError(
                failure_message + (f" — {reason}" if reason else ""),
                details={"stderr": result.stderr[-800:]},
            )

        if delete_source:
            source.unlink(missing_ok=True)
        return target

    def _maybe_enhance_audio(
        self,
        job: Job,
        info: MediaInfo,
        config: JobConfig,
        produced: Path,
        cancel_event: threading.Event,
        *,
        final_path: Path | None = None,
    ) -> Path:
        """Level and re-rate the audio of a downloaded file, when asked to.

        A download is written exactly as the source delivered it, which is
        the right thing to do by default: re-encoding costs time and loses
        a little quality. But a person who asks for the audio to be levelled
        or carried at 320 kbps wants a better-sounding file, and the source
        rarely offers one — most streams are at 128 or 160 kbps.

        Only the audio is touched. The picture is copied over byte for byte,
        so nothing is lost where nothing was asked to change.

        The sound is **re-encoded** for this, because it has to be: a copied
        stream cannot be filtered and cannot be carried at a different rate,
        and FFmpeg refuses the combination outright — *"Filtering and
        streamcopy cannot be used together"*. The encoder is therefore
        chosen here rather than taken from the request: the codec the
        interface offers for a video download is "copy", which is right for
        everything else and impossible here.

        The result is written under the name the download was given, so that
        improving the sound does not rename the file behind the user's back.
        """
        enhance = config.audio_enhance
        bitrate = (config.audio_bitrate or "").strip()
        if not enhance and not bitrate:
            return produced

        audio_filter = _audio_filter(enhance)
        encoder = self._enhancement_audio_encoder(config, produced.suffix.lstrip(".").lower())
        target, move_after = self._enhancement_target(produced, final_path)
        args = self.processor.build_audio_enhance_args(
            self.binaries.ffmpeg_path(),
            str(produced),
            str(target),
            audio_codec=encoder,
            audio_bitrate=bitrate or None,
            audio_filter=audio_filter,
            audio_sample_rate=self._source_audio_sample_rate(produced),
        )
        result = self._run_ffmpeg(
            job,
            args,
            source=produced,
            target=target,
            info_duration=info.duration,
            cancel_event=cancel_event,
            failure_message="FFmpeg could not improve the audio of the download.",
            allowed_root=Path(config.output_dir).expanduser() if config.output_dir else produced.parent,
            delete_source=True,
            keep_source_on_failure=True,
        )
        if move_after is not None:
            # The result was written beside the file and is now moved into
            # the place the user asked for.
            move_after.parent.mkdir(parents=True, exist_ok=True)
            result.replace(move_after)
            return move_after
        return result

    def _enhancement_target(
        self, produced: Path, final_path: Path | None
    ) -> tuple[Path, Path | None]:
        """Return where the improved file is written, and where it belongs.

        FFmpeg cannot read and write the same file, so when the result is
        to take the place of the file that was retrieved, it is written
        beside it under a working name and moved into place afterwards. The
        user still gets the file they asked for, under the name they gave
        it.
        """
        if final_path is None:
            return self._processing_target(produced, produced.suffix.lstrip(".") or "mp4"), None
        try:
            same_file = final_path.resolve() == produced.resolve()
        except OSError:  # pragma: no cover - defensive
            same_file = False
        if not same_file:
            return final_path, None
        working = final_path.with_name(f"{final_path.stem}.vydrill-improving{final_path.suffix}")
        return working, final_path

    def _enhancement_audio_encoder(self, config: JobConfig, container: str) -> str:
        """Return the encoder to use when the sound has to be re-encoded.

        A named codec is honoured — the user chose it. "Copy" is not a
        choice that can be honoured here, because a copied stream cannot be
        filtered and cannot be carried at another rate, so the codec the
        **container** prefers is used instead: AAC for the MP4 family, which
        is what the interface promises and what a stream uses, and Opus for
        WebM, which cannot carry AAC at all.
        """
        named = (config.audio_codec or "").strip().lower()
        if named and named != "copy":
            encoder = self._resolve_audio_encoder(self.capabilities, named)
            return encoder or "aac"

        preferences = _AUDIO_CODEC_FOR_CONTAINER.get(container, ("aac",))
        for key in preferences:
            spec = next((c for c in AUDIO_CODECS if c["key"] == key), None)
            if spec is None:
                continue
            encoder = resolve_encoder(self.capabilities, list(spec["encoders"]))
            if encoder:
                return encoder
        # The build carries none of the preferred encoders. AAC is the one
        # every MP4 player understands, and FFmpeg will say so plainly if
        # even that is missing.
        return "aac"

    def _source_audio_sample_rate(self, produced: Path) -> int | None:
        """Return the rate the audio of a file is carried at.

        The loudness filter leaves its output at the very high rate it
        measures the true peak at, so the rate has to be put back
        explicitly — otherwise the file carries audio at twice the rate it
        had, which costs bandwidth and adds nothing.
        """
        try:
            probe = self.probe.probe(str(produced))
        except Exception:  # pragma: no cover - defensive
            return None
        for stream in probe.audio_streams:
            rate = stream.get("sample_rate")
            if isinstance(rate, int) and rate > 0:
                return rate
        return None

    def _remux(
        self,
        job: Job,
        info: MediaInfo,
        config: JobConfig,
        produced: Path,
        cancel_event: threading.Event,
        *,
        destination: Path | None = None,
        delete_source: bool = True,
    ) -> Path:
        """Copy the streams into another container without re-encoding.

        A **download** that already carries the requested container needs no
        copy at all, so the file is handed back untouched. A **conversion**
        is different: the user named a folder to write into, and that folder
        has to receive a file even when the container does not change.
        """
        requested = (config.container or "").lower().lstrip(".")
        if not produced.exists():
            return produced
        if destination is None and (
            not requested or produced.suffix.lower().lstrip(".") == requested
        ):
            # A **download** that already carries the requested container
            # needs no copy at all, so the file is handed back untouched.
            # A download that named no container at all is handed back as
            # it came.
            return produced

        # A **conversion** is different: the user named a folder to write
        # into, and that folder has to receive a file even when the
        # container does not change. So the source's own container is used
        # when none was named.
        container = requested or produced.suffix.lower().lstrip(".") or "mp4"

        self._assert_container_compatible(produced, container)

        target = self._processing_target(produced, container, destination=destination)
        args = self.processor.build_remux_args(
            self.binaries.ffmpeg_path(), str(produced), str(target)
        )
        return self._run_ffmpeg(
            job,
            args,
            source=produced,
            target=target,
            info_duration=info.duration,
            cancel_event=cancel_event,
            failure_message=f"FFmpeg could not copy the streams into a {container} container.",
            allowed_root=Path(config.output_dir).expanduser(),
            delete_source=delete_source,
        )

    def _transcode(
        self,
        job: Job,
        info: MediaInfo,
        config: JobConfig,
        produced: Path,
        cancel_event: threading.Event,
        *,
        destination: Path | None = None,
        delete_source: bool = True,
    ) -> Path:
        """Decode and re-encode into the requested codec and container."""
        container = (config.container or produced.suffix.lstrip(".")).lower()
        codec_key = (config.video_codec or "copy").lower()

        if codec_key == "copy" and any(
            (config.video_height, config.fps, config.video_bitrate, config.crf)
        ):
            # The user asked for the video to change but not to be
            # re-encoded. FFmpeg refuses that combination outright — a
            # stream cannot be scaled while its bytes are copied — so the
            # request is refused here, with the way out named.
            raise VyDrillError(
                "The video cannot be resized or given another frame rate while "
                "its bytes are copied. Choose a codec to re-encode with, or "
                "leave the size alone and use Remux.",
                code="INPUT_INVALID_OPTION",
            )

        if codec_key == "copy" and not any(
            (config.video_height, config.fps, config.video_bitrate, config.crf)
        ):
            # Nothing would actually be re-encoded — a remux is the honest
            # operation, and it keeps the original quality.
            return self._remux(
                job,
                info,
                config,
                produced,
                cancel_event,
                destination=destination,
                delete_source=delete_source,
            )

        capabilities = self.capabilities
        encoder = self._resolve_video_encoder(capabilities, codec_key, container)
        audio_encoder = self._resolve_audio_encoder(capabilities, config.audio_codec)
        audio_filter = _audio_filter(config.audio_enhance)
        audio_bitrate = (config.audio_bitrate or "").strip()

        if (audio_filter or audio_bitrate) and (not audio_encoder or audio_encoder == "copy"):
            # The sound has to be encoded again: a copied stream cannot be
            # filtered and cannot be carried at a different rate, and FFmpeg
            # refuses the combination outright. The codec the container
            # prefers is used when "copy" was named.
            audio_encoder = self._enhancement_audio_encoder(config, container)

        target = self._processing_target(
            produced, container, destination=destination, marker="transcoded"
        )
        args = self.processor.build_transcode_args(
            self.binaries.ffmpeg_path(),
            str(produced),
            str(target),
            video_codec=encoder,
            video_height=config.video_height,
            fps=config.fps,
            video_bitrate=config.video_bitrate,
            crf=config.crf,
            preset=config.preset,
            pixel_format=_video_pixel_format(codec_key),
            audio_codec=audio_encoder,
            audio_bitrate=audio_bitrate or None,
            audio_filter=audio_filter,
            extra_args=_container_flags(container),
        )
        return self._run_ffmpeg(
            job,
            args,
            source=produced,
            target=target,
            info_duration=info.duration,
            cancel_event=cancel_event,
            failure_message=(
                f"FFmpeg could not transcode the media to {codec_key} in a {container} container."
            ),
            allowed_root=Path(config.output_dir).expanduser(),
            delete_source=delete_source,
        )

    def _extract_audio(
        self,
        job: Job,
        info: MediaInfo,
        config: JobConfig,
        produced: Path,
        cancel_event: threading.Event,
        *,
        destination: Path | None = None,
        delete_source: bool = True,
    ) -> Path:
        """Extract the audio stream, re-encoding it when a format is chosen."""
        audio_format = (config.audio_format or "m4a").lower().lstrip(".")
        capabilities = self.capabilities

        # A file without sound has no audio to extract. FFmpeg says so in
        # its own words — "Stream map '0:a:0' matches no streams" — which
        # is true but useless; the way out is named here instead.
        try:
            probe = self.probe.probe(str(produced))
        except VyDrillError:
            probe = None
        if probe is not None and not probe.audio_streams:
            raise VyDrillError(
                "This file has no audio track, so there is no audio to extract.",
                code="INPUT_INVALID_OPTION",
            )

        encoder = resolve_audio_encoder(capabilities, audio_format)
        if encoder is None:
            available = sorted(
                key
                for key in AUDIO_OUTPUT_FORMATS
                if resolve_audio_encoder(capabilities, key)
            )
            raise UnsupportedCodecError(
                f"This FFmpeg build cannot produce {audio_format} audio.",
                details={
                    "requested": audio_format,
                    "available": available,
                    "hint": "Install a different FFmpeg build, or choose another audio format.",
                },
            )

        target = self._processing_target(
            produced, audio_format, destination=destination, marker="audio"
        )
        args = self.processor.build_audio_extract_args(
            self.binaries.ffmpeg_path(),
            str(produced),
            str(target),
            audio_codec=encoder,
            audio_bitrate=config.audio_bitrate,
            stream_index=max(0, int(config.audio_stream_index or 0)),
            audio_filter=_audio_filter(config.audio_enhance),
        )
        return self._run_ffmpeg(
            job,
            args,
            source=produced,
            target=target,
            info_duration=info.duration,
            cancel_event=cancel_event,
            failure_message=f"FFmpeg could not extract {audio_format} audio from the media.",
            allowed_root=Path(config.output_dir).expanduser(),
            delete_source=delete_source,
        )

    # -- processing helpers -------------------------------------------------

    def _resolve_video_encoder(
        self, capabilities: CapabilitySnapshot, codec_key: str, container: str
    ) -> str:
        """Return the FFmpeg encoder for a codec key, or explain why there is none.

        The catalogue speaks in **codec keys** (``h264``, ``hevc``, ``av1``),
        because a codec is not an encoder: ``libx264`` and ``libopenh264`` are
        two ways of producing H.264. The FFmpeg encoder name is accepted as
        well, so a caller that names the encoder outright still gets the
        right codec instead of an "unknown codec" error.
        """
        from ..media.formats import VIDEO_CODECS

        key = (codec_key or "").strip().lower()
        spec = next((c for c in VIDEO_CODECS if c["key"] == key), None)
        if spec is None:
            spec = next(
                (
                    c
                    for c in VIDEO_CODECS
                    if key and key in {str(encoder).lower() for encoder in c["encoders"]}
                ),
                None,
            )
        if spec is None:
            raise UnsupportedCodecError(
                f"Unknown video codec: {codec_key}",
                details={"available": [c["key"] for c in VIDEO_CODECS]},
            )
        if spec["key"] == "copy":
            return "copy"

        encoder = resolve_encoder(capabilities, list(spec["encoders"]))
        if encoder is None:
            raise UnsupportedCodecError(
                f"This FFmpeg build cannot encode {spec['label']}.",
                details={
                    "requested": codec_key,
                    "available": [
                        c["key"]
                        for c in VIDEO_CODECS
                        if c["key"] != "copy" and resolve_encoder(capabilities, list(c["encoders"]))
                    ],
                    "hint": (
                        "Point VyDrill at a different FFmpeg build in Settings, "
                        "or choose 'Copy' to keep the source streams."
                    ),
                },
            )
        return encoder

    def _resolve_audio_encoder(
        self, capabilities: CapabilitySnapshot, codec_key: str | None
    ) -> str | None:
        """Return the FFmpeg encoder for an audio codec key."""
        if not codec_key:
            return None
        key = codec_key.lower()
        if key == "copy":
            return "copy"

        from ..media.formats import AUDIO_CODECS

        spec = next((c for c in AUDIO_CODECS if c["key"] == key), None)
        if spec is None:
            raise UnsupportedCodecError(
                f"Unknown audio codec: {codec_key}",
                details={"available": [c["key"] for c in AUDIO_CODECS]},
            )
        encoder = resolve_encoder(capabilities, list(spec["encoders"]))
        if encoder is None:
            raise UnsupportedCodecError(
                f"This FFmpeg build cannot encode {spec['label']}.",
                details={
                    "requested": key,
                    "available": [
                        c["key"]
                        for c in AUDIO_CODECS
                        if c["key"] != "copy" and resolve_encoder(capabilities, list(c["encoders"]))
                    ],
                },
            )
        return encoder

    def _assert_container_compatible(self, produced: Path, container: str) -> None:
        """Fail early when a stream copy cannot produce the target container."""
        spec = next((c for c in VIDEO_CONTAINERS if c["key"] == container), None)
        if spec is None:
            return
        try:
            probe = self.probe.probe(str(produced))
        except VyDrillError:
            # If we cannot inspect the file, let FFmpeg decide.
            return

        allowed_video = set(spec["video_codecs"])
        allowed_audio = set(spec["audio_codecs"])

        for stream in probe.video_streams:
            codec = _codec_key(stream.get("codec_name"))
            if codec and codec not in allowed_video:
                raise UnsupportedCodecError(
                    f"A {container} container cannot hold a {codec} video stream "
                    f"without re-encoding.",
                    details={
                        "container": container,
                        "codec": codec,
                        "allowed": sorted(allowed_video),
                        "hint": "Choose a different container, or switch to Transcode.",
                    },
                )
        for stream in probe.audio_streams:
            codec = _codec_key(stream.get("codec_name"))
            if codec and codec not in allowed_audio:
                raise UnsupportedCodecError(
                    f"A {container} container cannot hold a {codec} audio stream "
                    f"without re-encoding.",
                    details={
                        "container": container,
                        "codec": codec,
                        "allowed": sorted(allowed_audio),
                        "hint": "Choose a different container, or switch to Transcode.",
                    },
                )

    # -- local conversion ---------------------------------------------------

    def _conversion_audio_codec(self, probe: Any, container: str | None) -> str | None:
        """Return the audio codec key a conversion should use.

        Re-encoding the audio is the slowest part of a transcode and the one
        that loses quality fastest, so it is avoided whenever it can be:

        * the source's own audio codec is **copied** when the target
          container accepts it;
        * otherwise the first codec the container accepts — and this build can
          actually encode — is used;
        * a file without an audio track gets no audio codec at all.
        """
        from ..media.formats import AUDIO_CODECS

        streams = getattr(probe, "audio_streams", None) or []
        if not streams:
            return None

        spec = next(
            (c for c in VIDEO_CONTAINERS if c["key"] == (container or "").lower()),
            None,
        )
        if spec is None:
            return None

        source_codec = _codec_key(streams[0].get("codec_name"))
        allowed = list(spec["audio_codecs"])
        if source_codec and source_codec in allowed:
            return "copy"

        for key in allowed:
            if key == "copy":
                continue
            codec = next((c for c in AUDIO_CODECS if c["key"] == key), None)
            if codec is None:
                continue
            if resolve_encoder(self.capabilities, list(codec["encoders"])):
                return key
        return None

    def create_conversion_job(
        self,
        source_path: str,
        config: JobConfig,
        *,
        priority: JobPriority = JobPriority.NORMAL,
        title: str | None = None,
    ) -> Job:
        """Create a job that converts a local file with FFmpeg.

        Local files are a separate, explicitly user-selected workflow — they
        never enter through the remote URL pipeline (architecture §16.2).
        """
        path = Path(source_path).expanduser()
        if not path.is_file():
            raise VyDrillError(
                f"The file does not exist: {path}",
                code="INPUT_INVALID_OUTPUT_PATH",
            )

        if not str(config.output_dir or "").strip():
            raise VyDrillError(
                "Choose an output folder for the conversion.",
                code="INPUT_INVALID_OUTPUT_PATH",
            )

        output_dir = Path(config.output_dir).expanduser()
        if not output_dir.exists():
            raise VyDrillError(
                f"The output folder does not exist: {output_dir}",
                code="INPUT_INVALID_OUTPUT_PATH",
            )
        if not output_dir.is_dir():
            raise VyDrillError(
                f"The output path is not a folder: {output_dir}",
                code="INPUT_INVALID_OUTPUT_PATH",
            )

        # An audio file cannot be turned into a video: there is nothing to
        # put in the picture. FFmpeg would write a container with an audio
        # track and no video at all, and every player would show a black
        # screen — so the request is refused, and the way out is named.
        if config.processing_mode in (ProcessingMode.REMUX, ProcessingMode.TRANSCODE):
            try:
                probe = self.probe.probe(str(path))
            except VyDrillError:
                probe = None
            if probe is not None and not probe.video_streams:
                raise VyDrillError(
                    "This file has no video track, so it cannot be converted into a video — "
                    "a player would only show a black screen. Extract the audio instead.",
                    code="INPUT_INVALID_OPTION",
                )

        config.url = ""
        config.extra["local_source"] = str(path.resolve())
        config.extra["conversion"] = True

        job = Job(
            state=JobState.QUEUED,
            priority=priority,
            config=config,
            title=title or path.stem,
        )
        self.jobs.create(job)
        self._emit(job.id, "job.created", {"title": job.title, "conversion": True})
        return job

    def _run_conversion(self, job: Job, cancel_event: threading.Event) -> None:
        """Convert a local file: probe, process, verify and index the result."""
        assert job.config is not None
        config = job.config
        source = Path(str(config.extra.get("local_source") or ""))

        self._ensure_state(job, JobState.DOWNLOADING)

        probe = self.probe.probe(str(source))
        info = MediaInfo(
            source_key=source.stem,
            url=source.as_uri(),
            title=job.title or source.stem,
            adapter_key="local",
            duration=probe.duration,
            formats=[],
        )

        output_path = self._resolve_output_path(job, info, config)
        self._record_output_path(job, config, output_path)
        self._emit(job.id, "job.progress", {"percent": 0.0, "phase": "processing"})

        mode = config.processing_mode
        if mode == ProcessingMode.AUDIO_EXTRACT:
            final_path = self._extract_audio(
                job,
                info,
                config,
                source,
                cancel_event,
                destination=output_path,
                delete_source=False,
            )
        elif mode == ProcessingMode.TRANSCODE:
            # A transcode re-encodes the video, but the audio does not have to
            # be re-encoded as well: when the target container accepts the
            # source's own audio codec, the track is copied over untouched.
            if not config.audio_codec:
                config.audio_codec = self._conversion_audio_codec(probe, config.container)
            final_path = self._transcode(
                job,
                info,
                config,
                source,
                cancel_event,
                destination=output_path,
                delete_source=False,
            )
        else:
            final_path = self._remux(
                job,
                info,
                config,
                source,
                cancel_event,
                destination=output_path,
                delete_source=False,
            )

        # The file that was actually written can differ from the planned one —
        # a name collision adds a marker to it — so the recorded path is
        # corrected once the result is known.
        self._record_output_path(job, config, final_path)

        if cancel_event.is_set():
            self._set_state(job, JobState.CANCELLED)
            return

        self._set_state(job, JobState.VERIFYING)
        if mode == ProcessingMode.AUDIO_EXTRACT:
            # Extracting the audio always drops the video track.
            expect_video, expect_audio = False, True
        else:
            # A remux or a transcode mirrors the streams of its source.
            expect_video = bool(probe.video_streams)
            expect_audio = bool(probe.audio_streams)
        try:
            result = self.verifier.verify(
                final_path,
                expect_video=expect_video,
                expect_audio=expect_audio,
                expected_duration=probe.duration,
            )
        except VyDrillError as exc:
            self._fail(job, exc)
            raise

        output = OutputFile(
            job_id=job.id,
            path=str(final_path),
            container=result.format_name,
            video_codec=result.video_streams[0].get("codec_name")
            if result.video_streams
            else None,
            audio_codec=result.audio_streams[0].get("codec_name")
            if result.audio_streams
            else None,
            size_bytes=result.size_bytes or 0,
            sha256=self.verifier.sha256(final_path),
            verified_at=time.time(),
            partial=False,
        )
        self.outputs.create(output)
        self.library.index(output, info.title)
        self._export_android_output(final_path, job.id)

        self._set_state(job, JobState.COMPLETED)
        self.jobs.update_progress(job.id, 100.0, None, None)
        self._emit(job.id, "job.progress", {"percent": 100.0, "phase": "completed"})
        self._emit(
            job.id,
            "job.completed",
            {
                "path": str(final_path),
                "size_bytes": output.size_bytes,
                "duration": result.duration,
            },
        )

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
        previous = job.state
        job.state = JobState.QUEUED
        self._emit(
            job.id,
            "job.state_changed",
            {"state": JobState.QUEUED.value, "previous_state": previous.value},
        )
        return job

    def cancel(self, job_id: str) -> bool:
        """Cancel a job and any children."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        children = self.jobs.list_jobs(parent_job_id=job_id)
        for child in children:
            if child.state.value not in {"COMPLETED", "FAILED", "CANCELLED"}:
                previous = child.state
                self.jobs.update_state(child.id, JobState.CANCELLED)
                child.state = JobState.CANCELLED
                self._emit(
                    child.id,
                    "job.state_changed",
                    {"state": JobState.CANCELLED.value, "previous_state": previous.value},
                )
        if job.state.value not in {"COMPLETED", "FAILED", "CANCELLED"}:
            previous = job.state
            self.jobs.update_state(job.id, JobState.CANCELLED)
            job.state = JobState.CANCELLED
            self._emit(
                job_id,
                "job.state_changed",
                {"state": JobState.CANCELLED.value, "previous_state": previous.value},
            )
        return True

    def pause(self, job_id: str) -> bool:
        """Pause a downloading job when the source supports it."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        if job.state != JobState.DOWNLOADING:
            return False
        previous = job.state
        self.jobs.update_state(job.id, JobState.PAUSED)
        job.state = JobState.PAUSED
        self._emit(
            job_id,
            "job.state_changed",
            {"state": JobState.PAUSED.value, "previous_state": previous.value},
        )
        return True

    def resume(self, job_id: str) -> bool:
        """Resume a paused job."""
        job = self.jobs.get(job_id)
        if job is None:
            return False
        if job.state != JobState.PAUSED:
            return False
        previous = job.state
        self.jobs.update_state(job.id, JobState.QUEUED)
        job.state = JobState.QUEUED
        self._emit(
            job_id,
            "job.state_changed",
            {"state": JobState.QUEUED.value, "previous_state": previous.value},
        )
        return True

    # -- deletion -----------------------------------------------------------

    def delete(self, job_id: str, *, delete_media: bool = False) -> dict[str, Any]:
        """Delete a job's records and the leftovers of an unfinished transfer.

        Deleting a job means **removing it from VyDrill**, not throwing the
        user's media away. A downloaded video is the thing the user asked for;
        it belongs to the user and it stays where it is. Only the database
        rows go away — the job, its outputs and the library entries that point
        at them.

        The one thing that is always cleaned up is the data of a transfer that
        never finished. yt-dlp keeps the bytes it already fetched in a
        ``.part`` file so that the next attempt can resume them; those bytes
        belong to no finished file and would otherwise sit in the output
        folder for ever. They are removed whether or not the media is kept.

        Args:
            job_id: The job to delete.
            delete_media: Whether the finished media files are deleted too.
                The default keeps them: the user asked for the video, and the
                video is theirs.

        Returns:
            A summary with the number of files removed and their paths.
        """
        job = self.jobs.get(job_id)
        if job is None:
            raise VyDrillError("Job not found.", code="INPUT_INVALID_OPTION")

        # A job that is still running has to be stopped before its files are
        # removed, otherwise the worker would write into a deleted file.
        if job.state not in (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED):
            self.cancel(job_id)

        media = self._collect_media_files(job)
        leftovers = self._collect_leftover_files(job)

        # The leftovers of an unfinished transfer always go; the finished
        # media only goes when the caller asks for it.
        targets = [*media, *leftovers] if delete_media else list(leftovers)

        removed: list[str] = []
        failed: list[str] = []
        for path in targets:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning(
                    f"could not delete {path}: {exc}",
                    extra={"component": "jobs", "correlation_id": job_id},
                )
                failed.append(str(path))
                continue
            removed.append(str(path))

        # The database rows go in either way: the output rows cascade to the
        # library rows, and the job row cascades to its events and attempts.
        for output in self.outputs.list_for_job(job_id):
            self.library.remove_for_output(output.id)
            self.outputs.delete(output.id)
        self.jobs.delete(job_id)

        self._emit(job_id, "job.deleted", {"removed": removed, "failed": failed})

        kept = [str(path) for path in media]
        if not delete_media:
            kept.extend(str(path) for path in leftovers)

        return {
            "ok": True,
            "job_id": job_id,
            "deleted_files": removed,
            "failed_files": failed,
            "files_kept": kept,
        }

    def _collect_media_files(self, job: Job) -> list[Path]:
        """Return the finished media files the job produced.

        These are the outputs the job recorded when the transfer completed.
        They are the user's files: they are kept unless the caller asks for
        them to be deleted.
        """
        media: list[Path] = []
        seen: set[str] = set()

        for output in self.outputs.list_for_job(job.id):
            if not output.path:
                continue
            path = Path(output.path)
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            media.append(path)

        return media

    def _collect_leftover_files(self, job: Job) -> list[Path]:
        """Return the partial data an unfinished transfer left behind.

        These are the ``.part`` and ``.ytdl`` files yt-dlp keeps so that a
        retry can resume them. They are found by a literal prefix match inside
        the job's own output directory — never by a glob, because a title may
        contain the glob metacharacters ``[`` and ``]``.

        The stem that is matched is the one the job **actually wrote to**,
        recorded when the transfer started. Rebuilding it from the title
        alone is not enough: the name is built from the source's own title,
        while the job may carry a title the user supplied, and the naming
        template may not use the title at all.
        """
        leftovers: list[Path] = []
        seen: set[str] = set()

        config = job.config
        if config is None or not config.output_dir:
            return leftovers

        directory = Path(config.output_dir).expanduser()
        if not directory.is_dir():
            return leftovers

        media_paths = {str(path) for path in self._collect_media_files(job)}

        for stem in self._job_stems(job, config):
            if not stem:
                continue
            try:
                entries = sorted(directory.iterdir())
            except OSError:
                return leftovers

            for entry in entries:
                if not entry.is_file():
                    continue
                if not entry.name.startswith(stem):
                    continue
                if str(entry) in media_paths:
                    continue
                if not _is_partial_file(entry):
                    continue
                key = str(entry)
                if key in seen:
                    continue
                seen.add(key)
                leftovers.append(entry)

        return leftovers

    @staticmethod
    def _job_stems(job: Job, config: JobConfig) -> list[str]:
        """Return the file name stems that may belong to ``job``.

        The stem that was actually written is first — it is the one that
        matters. The stems rebuilt from the title follow as a fallback, for
        jobs that failed before their path could be recorded.
        """
        stems: list[str] = []

        recorded = config.extra.get("output_path")
        if recorded:
            stem = stem_of(Path(str(recorded)).name)
            if stem:
                stems.append(stem)

        fallback = JobService._planned_stem(job, config)
        if fallback and fallback not in stems:
            stems.append(fallback)

        return stems

    @staticmethod
    def _planned_stem(job: Job, config: JobConfig) -> str:
        """Rebuild the file name stem the job was going to write.

        The exact stem depends on the source metadata and the chosen
        extension, neither of which is always recoverable after the fact. The
        title is, so the stem is rebuilt from it; the prefix match is then
        generous enough to catch the files the transfer produced.
        """
        if not job.title:
            return ""
        template = config.filename_template or "{title}.{ext}"
        # Rebuild several plausible stems: the extension the job chose, and
        # the extension the source actually produced.
        stems: set[str] = set()
        for extension in (config.container, "mp4", "mkv", "webm", "m4a", "mp3"):
            if not extension:
                continue
            try:
                name = build_filename(
                    template,
                    title=job.title,
                    ext=extension,
                    creator=None,
                    source_key=job.source_key,
                    upload_date=None,
                    height=config.video_height,
                    index=config.extra.get("index"),
                    playlist=config.extra.get("playlist_title"),
                )
            except Exception:  # pragma: no cover - defensive
                continue
            stems.add(stem_of(name))
        return max(stems, key=len) if stems else ""


# -- helpers ----------------------------------------------------------------


#: The suffixes yt-dlp gives to the data of a transfer that has not finished.
#:
#: A ``.part`` file holds the bytes that were fetched so far, so that a retry
#: can resume them; a ``.ytdl`` file holds the downloader's own bookkeeping.
#: Neither belongs to a finished file, so both are leftover data rather than
#: media the user asked for.
_PARTIAL_SUFFIXES: tuple[str, ...] = (".part", ".ytdl", ".tmp", ".temp")


def _is_partial_file(path: Path) -> bool:
    """Whether a file is the leftover of an unfinished transfer."""
    name = path.name.lower()
    return any(name.endswith(suffix) for suffix in _PARTIAL_SUFFIXES)


#: FFmpeg codec name -> VyDrill codec key.
_CODEC_KEYS: dict[str, str] = {
    "h264": "h264",
    "avc": "h264",
    "hevc": "hevc",
    "h265": "hevc",
    "av1": "av1",
    "vp9": "vp9",
    "vp8": "vp8",
    "mpeg4": "mpeg4",
    "mpeg2video": "mpeg2",
    "mpeg1video": "mpeg2",
    "mjpeg": "mjpeg",
    "prores": "prores",
    "flv": "flv",
    "flv1": "flv",
    "aac": "aac",
    "mp3": "mp3",
    "mp3float": "mp3",
    "opus": "opus",
    "vorbis": "vorbis",
    "flac": "flac",
    "ac3": "ac3",
    "eac3": "ac3",
    "mp2": "mp2",
    "amr_nb": "amr",
}


class _YtDlpLogger:
    """Route yt-dlp's own output into VyDrill's structured log.

    yt-dlp prints extraction and download progress to stdout by default. The
    sidecar protocol reserves stdout for protocol frames, so the downloader
    must never write there: with this logger installed every yt-dlp message
    is handed to the engine's JSON log (stderr and the rotating log file)
    instead.
    """

    def debug(self, message: str) -> None:
        """Routine progress output — dropped unless debug logging is on."""
        logger.debug(message)

    def info(self, message: str) -> None:
        logger.info(message)

    def warning(self, message: str) -> None:
        logger.warning(message)

    def error(self, message: str) -> None:
        logger.error(message)


#: The codecs whose output is written in the 8-bit 4:2:0 form that every
#: player understands.
#:
#: A source may carry 10-bit or 4:2:2 or 4:4:4 samples, and copying that
#: form into the result produces a file that plays on a desktop and on
#: nothing else — not on a phone, not on a television, not in a browser.
#: The wide form is the one people convert to.
_COMPATIBLE_PIXEL_FORMATS = {"h264", "hevc", "vp9", "av1"}


def _video_pixel_format(codec_key: str) -> str | None:
    """Return the pixel format the result should be written in."""
    if codec_key.lower() in _COMPATIBLE_PIXEL_FORMATS:
        return "yuv420p"
    return None


def _ffmpeg_reason(stderr: str) -> str:
    """Return the line of FFmpeg's diagnostics that says what went wrong.

    FFmpeg explains itself on stderr, but the explanation is buried between
    the banner and the file listing. The line that names the problem is the
    one worth showing: without it the user is told only that "FFmpeg could
    not…", which is no help at all.
    """
    interesting: list[str] = []
    for raw in (stderr or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        if any(
            marker in lowered
            for marker in (
                "error",
                "invalid",
                "could not",
                "not supported",
                "no such",
                "failed",
                "unable",
                "unknown",
                "does not contain",
                "matches no streams",
            )
        ):
            interesting.append(line)
    if not interesting:
        return ""
    # The last explanation is the most specific one.
    return interesting[-1][:240]


def _codec_key(codec_name: str | None) -> str | None:
    """Map an FFmpeg codec name onto VyDrill's codec key."""
    if not codec_name:
        return None
    return _CODEC_KEYS.get(codec_name.lower())


def _container_flags(container: str) -> list[str]:
    """Extra FFmpeg flags that improve a specific container."""
    if container in {"mp4", "m4v", "mov"}:
        # Move the index to the front so the file starts playing immediately.
        return ["-movflags", "+faststart"]
    return []


#: The loudness target the streaming services normalise to, in LUFS.
#:
#: -14 LUFS with a true peak of -1.5 dBTP is what YouTube, Spotify and the
#: other streaming platforms aim for, so a normalised file sits at the same
#: level as everything else the user listens to.
_LOUDNESS_TARGET = "I=-14:TP=-1.5:LRA=11"

#: The audio codec each container prefers when the sound has to be encoded
#: again.
#:
#: A copied audio stream cannot be filtered and cannot be carried at a
#: different rate, so a download whose sound is improved — levelled, or
#: carried at a higher rate — has to be encoded again. The codec is then
#: the one the container itself understands: AAC for the MP4 family, which
#: is what the interface promises and what a live stream uses, and Opus for
#: WebM, which cannot carry AAC at all.
_AUDIO_CODEC_FOR_CONTAINER: dict[str, tuple[str, ...]] = {
    "mp4": ("aac", "mp3"),
    "m4v": ("aac",),
    "mov": ("aac", "mp3"),
    "mkv": ("aac", "opus", "vorbis", "mp3"),
    "webm": ("opus", "vorbis"),
    "avi": ("mp3", "ac3"),
    "mpg": ("mp2", "mp3", "aac"),
    "flv": ("mp3", "aac"),
    "3gp": ("aac", "amr"),
}


def _audio_filter(enhance: str | None) -> str | None:
    """Return the FFmpeg filter chain for the chosen audio enhancement.

    ``"normalise"`` levels the loudness to the streaming target, so a quiet
    recording and a loud one end up at the same volume. The audio is
    re-encoded for it, which the caller already does when a format is chosen.
    """
    return audio_filter_for(enhance)


def _find_produced_file(planned: Path) -> Path | None:
    """Locate the file yt-dlp actually produced for a planned output path.

    The lookup is a literal prefix match, never a glob: a title may contain
    the glob metacharacters ``[`` and ``]`` ("… [Official Music Video]"),
    and a glob would silently read them as a character class and find
    nothing.
    """
    stem = stem_of(planned.name)
    prefix = f"{stem}."
    try:
        entries = sorted(planned.parent.iterdir())
    except OSError:
        return None
    # Ignore metadata sidecar files.
    for candidate in entries:
        if not candidate.name.startswith(prefix):
            continue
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


def _as_source_error(exc: Exception) -> VyDrillError:
    """Map a yt-dlp failure onto VyDrill's error taxonomy.

    The shared translator is used so that every source — YouTube or any other
    site yt-dlp supports — reports the same error codes.
    """
    from ..source_adapters.translate import translate_error

    if isinstance(exc, VyDrillError):
        return exc
    if exc.__class__.__name__ == "DownloadError":
        return translate_error(exc, source_label="The source")
    message = str(exc)
    if "cancelled" in message.lower():
        return MediaProcessError(message, code="MEDIA_PROCESS_CANCELLED")
    return SourceError(message[:300], code="SOURCE_DOWNLOAD_FAILED", retryable=True)
