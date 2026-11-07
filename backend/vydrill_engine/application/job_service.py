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
from ..download.filenames import build_filename, ensure_within, resolve_collision
from ..media.capabilities import CapabilitySnapshot
from ..media.formats import (
    AUDIO_OUTPUT_FORMATS,
    VIDEO_CONTAINERS,
    resolve_audio_encoder,
    resolve_encoder,
)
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
                # stdout is reserved for the IPC protocol (architecture §9.3), so
                # yt-dlp's own output is routed into the structured log.
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
                "no_color": True,
                "logger": _YtDlpLogger(),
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
            raise _as_source_error(exc) from exc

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
        """
        mode = config.processing_mode

        if mode in (ProcessingMode.DIRECT, ProcessingMode.MERGE):
            return output_path
        if mode == ProcessingMode.REMUX:
            return self._remux(
                job, info, config, output_path, cancel_event, destination=destination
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
    ) -> Path:
        """Run one FFmpeg pass, replacing ``source`` with ``target``.

        Args:
            allowed_root: The folder the result must stay inside. Defaults to
                the source's own folder.
            delete_source: Whether the source may be removed afterwards. A
                download may delete its intermediate file; a conversion must
                never delete the user's own file.
        """
        self._set_state(job, JobState.PROCESSING)
        ensure_within(allowed_root if allowed_root is not None else source.parent, target)
        try:
            result = self.processor.run(
                args,
                cancel_event=cancel_event,
                total_duration=info_duration,
                progress=lambda p, s, e: self._emit(
                    job.id,
                    "job.progress",
                    {"percent": p, "speed": s, "eta": e, "phase": "processing"},
                ),
            )
        except VyDrillError:
            if delete_source and source.exists():
                source.unlink(missing_ok=True)
            raise

        if not result.ok or not target.exists():
            if delete_source and source.exists():
                source.unlink(missing_ok=True)
            raise MediaProcessError(
                failure_message,
                details={"stderr": result.stderr[-800:]},
            )

        if delete_source:
            source.unlink(missing_ok=True)
        return target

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
        """Copy the streams into another container without re-encoding."""
        requested = (config.container or "").lower().lstrip(".")
        if not requested or not produced.exists():
            return produced
        if produced.suffix.lower().lstrip(".") == requested:
            return produced

        self._assert_container_compatible(produced, requested)

        target = self._processing_target(produced, requested, destination=destination)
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
            failure_message=f"FFmpeg could not copy the streams into a {requested} container.",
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
            audio_codec=audio_encoder,
            audio_bitrate=config.audio_bitrate,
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
        """Return the FFmpeg encoder for a codec key, or explain why there is none."""
        from ..media.formats import VIDEO_CODECS

        spec = next((c for c in VIDEO_CODECS if c["key"] == codec_key), None)
        if spec is None:
            raise UnsupportedCodecError(
                f"Unknown video codec: {codec_key}",
                details={"available": [c["key"] for c in VIDEO_CODECS]},
            )
        if codec_key == "copy":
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

        output_dir = Path(config.output_dir).expanduser()
        if not output_dir.exists():
            raise VyDrillError(
                f"The output folder does not exist: {output_dir}",
                code="INPUT_INVALID_OUTPUT_PATH",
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


# -- helpers ----------------------------------------------------------------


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


def _find_produced_file(planned: Path) -> Path | None:
    """Locate the file yt-dlp actually produced for a planned output path.

    The lookup is a literal prefix match, never a glob: a title may contain
    the glob metacharacters ``[`` and ``]`` ("… [Official Music Video]"),
    and a glob would silently read them as a character class and find
    nothing.
    """
    stem = planned.with_suffix("")
    prefix = f"{stem.name}."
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
