"""Application bootstrap (architecture §9.4).

Wires the container together, runs migrations, performs the binary health
check and reconciles any jobs that were active when the app last closed.
"""

from __future__ import annotations

import os
import platform
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import APP_NAME, APP_TAGLINE, __version__
from ..diagnostics.logging import get_logger, setup_logging
from ..domain.jobs import JobState
from ..download.worker import WorkerPool
from ..media.capabilities import CapabilitySnapshot, probe_capabilities
from ..media.probe import MediaProbeService
from ..media.process import MediaProcessService
from ..media.verify import OutputVerifier
from ..persistence.db import Database
from ..persistence.repositories import (
    JobRepository,
    LibraryRepository,
    OutputRepository,
    SettingRepository,
    SourceRepository,
)
from ..platform.binaries import BinaryManager
from ..platform.paths import AppPaths, detect_arch, detect_platform, resolve_paths
from ..source_adapters.registry import SourceRegistry
from ..source_adapters.youtube import YouTubeAdapter
from .discovery import DiscoveryService
from .job_service import JobService
from .url_policy import UrlPolicyService

logger = get_logger("bootstrap")

#: Settings defaults. Keys match the allowlist in ``settings.update``.
DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "system",  # light | dark | system
    "output_dir": "",
    "download_concurrency": 2,
    "transcode_concurrency": 1,
    "filename_template": "{title}.{ext}",
    "collision_policy": "ask",
    "notifications": True,
    "confirm_before_delete": True,
    "bandwidth_limit": None,
    "user_ffmpeg_path": None,
    "user_ffprobe_path": None,
    "proxy": None,
    "cookies_from_browser": None,
    "embed_metadata": True,
    "embed_thumbnail": False,
    "write_subtitles": False,
    "subtitle_languages": [],
    "telemetry": False,
}

#: Settings keys the UI is allowed to change.
SETTINGS_ALLOWLIST = frozenset(DEFAULT_SETTINGS.keys())


@dataclass(slots=True)
class Application:
    """The composed engine application."""

    paths: AppPaths
    db: Database
    binaries: BinaryManager
    registry: SourceRegistry
    discovery: DiscoveryService
    jobs: JobService
    job_repo: JobRepository
    output_repo: OutputRepository
    library_repo: LibraryRepository
    settings_repo: SettingRepository
    source_repo: SourceRepository
    probe: MediaProbeService
    processor: MediaProcessService
    verifier: OutputVerifier
    url_policy: UrlPolicyService
    worker_pool: WorkerPool
    capabilities: CapabilitySnapshot
    started_at: float

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start the worker pool and reconcile interrupted jobs."""
        self.worker_pool.start()
        self._recover_interrupted_jobs()

    def stop(self) -> None:
        """Gracefully stop the engine."""
        self.worker_pool.stop(timeout=10.0)
        self.db.close()

    # -- recovery -----------------------------------------------------------

    def _recover_interrupted_jobs(self) -> None:
        """Reconcile jobs that were active at the previous shutdown.

        Process ids do not survive a reboot, so we never assume a child
        process is still running. Jobs that were mid-transfer are marked for
        recovery and re-queued where the source supports resuming.
        """
        interrupted = self.job_repo.list_jobs(
            states=[
                JobState.DOWNLOADING,
                JobState.PROCESSING,
                JobState.VERIFYING,
                JobState.QUEUED,
                JobState.PAUSED,
            ]
        )
        if not interrupted:
            return

        logger.info("reconciling interrupted jobs", extra={"component": "recovery"})
        for job in interrupted:
            self.job_repo.add_event(
                job.id,
                "app.recovery_required",
                {
                    "state": job.state.value,
                    "reason": "The application was closed while this job was active.",
                },
            )
            self.job_repo.update_state(
                job.id,
                JobState.QUEUED,
                error_code=None,
                error_message=None,
            )
            self.job_repo.update_progress(job.id, 0.0, None, None)
            if job.parent_job_id is None:
                # Playlist children are re-driven by their parent job, so only
                # the parent is queued here. Queuing both would download an
                # item twice.
                self.worker_pool.submit(job.id)

    # -- status -------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Return the application status payload (architecture §15.1)."""
        counts = {
            state.value: self.job_repo.count([state])
            for state in (
                JobState.QUEUED,
                JobState.DOWNLOADING,
                JobState.PROCESSING,
                JobState.PAUSED,
                JobState.COMPLETED,
                JobState.FAILED,
                JobState.CANCELLED,
            )
        }
        return {
            "app_name": APP_NAME,
            "tagline": APP_TAGLINE,
            "version": __version__,
            "protocol_version": 1,
            "platform": {
                "os": detect_platform(),
                "arch": detect_arch(),
                "python": platform.python_version(),
                "system": platform.system(),
                "release": platform.release(),
                "frozen": bool(getattr(sys, "frozen", False)),
            },
            "paths": {
                "data_root": str(self.paths.data_root),
                "config_root": str(self.paths.config_root),
                "database": str(self.paths.database),
                "downloads": str(self.paths.downloads),
                "logs": str(self.paths.logs),
                "temp": str(self.paths.temp),
                "portable": self.paths.portable,
            },
            "binaries": self.binaries.health(),
            "capabilities": self.capabilities.to_dict(),
            "queue": {
                "counts": counts,
                "pending": self.worker_pool.pending,
            },
            "database": {
                "schema_version": self.db.schema_version,
                "path": str(self.paths.database),
                "healthy": self.db.integrity_check(),
            },
            "sources": self.source_repo.list(),
            "uptime_seconds": round(time.time() - self.started_at, 1),
        }


def build_application(
    *,
    data_root: str | None = None,
    config_root: str | None = None,
    portable: bool | None = None,
) -> Application:
    """Compose the engine application.

    This is the single place where the object graph is assembled, so tests can
    build an isolated instance with a temporary data directory.
    """
    paths = resolve_paths(data_root, config_root, portable)
    paths.ensure()

    setup_logging(paths.logs)
    logger.info(
        "engine starting",
        extra={"component": "bootstrap", "correlation_id": f"boot-{int(time.time())}"},
    )

    db = Database(paths.database)

    settings_repo = SettingRepository(db)
    stored = settings_repo.all()
    settings = {**DEFAULT_SETTINGS, **stored}

    binaries = BinaryManager(
        bundled_dir=_find_bundled_binaries(),
        user_ffmpeg=settings.get("user_ffmpeg_path"),
        user_ffprobe=settings.get("user_ffprobe_path"),
    )

    registry = SourceRegistry(
        [
            YouTubeAdapter(
                proxy=settings.get("proxy"),
                cookies_from_browser=settings.get("cookies_from_browser"),
            )
        ]
    )

    source_repo = SourceRepository(db)
    for adapter in registry.adapters:
        source_repo.register(
            adapter.capabilities.key,
            adapter.capabilities.display_name,
            adapter.capabilities.policy_url,
        )

    url_policy = UrlPolicyService()
    probe = MediaProbeService(binaries)
    processor = MediaProcessService(binaries)
    verifier = OutputVerifier(probe)

    job_repo = JobRepository(db)
    output_repo = OutputRepository(db)
    library_repo = LibraryRepository(db)

    job_service = JobService(
        jobs=job_repo,
        outputs=output_repo,
        library=library_repo,
        registry=registry,
        binaries=binaries,
        probe=probe,
        processor=processor,
        verifier=verifier,
        url_policy=url_policy,
        playlist_concurrency=max(1, int(settings.get("download_concurrency") or 2)),
        on_event=_event_sink,
    )

    discovery = DiscoveryService(registry, url_policy)

    worker_pool = WorkerPool(
        executor=job_service,
        concurrency=max(1, int(settings.get("download_concurrency") or 2)),
        name="vydrill-download",
        on_event=_event_sink,
    )

    capabilities = probe_capabilities(binaries)
    if not capabilities.available:
        logger.warning(
            f"FFmpeg capabilities unavailable: {capabilities.error}",
            extra={"component": "bootstrap"},
        )

    return Application(
        paths=paths,
        db=db,
        binaries=binaries,
        registry=registry,
        discovery=discovery,
        jobs=job_service,
        job_repo=job_repo,
        output_repo=output_repo,
        library_repo=library_repo,
        settings_repo=settings_repo,
        source_repo=source_repo,
        probe=probe,
        processor=processor,
        verifier=verifier,
        url_policy=url_policy,
        worker_pool=worker_pool,
        capabilities=capabilities,
        started_at=time.time(),
    )


#: Event sink installed by the IPC server. Replaced at runtime.
_event_sink = None  # type: ignore[assignment]


def set_event_sink(sink: Callable[[str, str, dict[str, Any]], None] | None) -> None:
    """Install the callback used to publish job events to the host."""
    global _event_sink
    _event_sink = sink


def _find_bundled_binaries() -> Path | None:
    """Locate the bundled FFmpeg directory relative to the engine.

    Checks the repository layout first (``tools/ffmpeg/binaries``), then the
    locations used by a PyInstaller bundle.
    """
    candidates = []

    # Running from a source checkout.
    module_path = Path(__file__).resolve()
    for parent in module_path.parents:
        candidate = parent / "tools" / "ffmpeg" / "binaries"
        if candidate.is_dir():
            candidates.append(candidate)
        if parent.name == "VyDrill" or parent.name == "vydrill":
            break

    # Frozen / installed layout.
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
    if exe_dir:
        candidates.extend(
            [
                exe_dir / "ffmpeg",
                exe_dir.parent / "ffmpeg",
                exe_dir / "resources" / "ffmpeg",
            ]
        )

    env_dir = os.environ.get("VYDRILL_FFMPEG_DIR")
    if env_dir:
        candidates.insert(0, Path(env_dir))

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None
