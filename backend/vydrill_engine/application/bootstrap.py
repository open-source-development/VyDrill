"""Application bootstrap (architecture §9.4).

Wires the container together, runs migrations, performs the binary health
check and reconciles any jobs that were active when the app last closed.
"""

from __future__ import annotations

import os
import platform
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import APP_NAME, APP_TAGLINE, __version__
from ..diagnostics.logging import get_logger, setup_logging
from ..domain.jobs import JobState
from ..download.worker import WorkerPool
from ..media.capabilities import CapabilitySnapshot, probe_audio_bitrates, probe_capabilities
from ..media.formats import advertised_audio_bitrate_ladders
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
from ..platform.js_runtime import js_runtime_health
from ..platform.paths import (
    AppPaths,
    default_download_dir,
    detect_arch,
    detect_platform,
    resolve_paths,
)
from ..platform.updater import ComponentUpdater
from ..source_adapters.generic import GenericAdapter
from ..source_adapters.registry import SourceRegistry
from ..source_adapters.youtube import YouTubeAdapter
from ..streaming.stream_service import StreamService
from .discovery import DiscoveryService
from .job_service import JobService
from .url_policy import UrlPolicyService

logger = get_logger("bootstrap")

#: Android startup is latency-sensitive, so capability discovery and audio
#: calibration together get a small, explicit budget. The same budget covers
#: every subprocess and every calibration worker.
ANDROID_CAPABILITY_PROBE_BUDGET_SECONDS = 12.0

#: Desktop builds can afford a longer, but still bounded, startup probe.
DESKTOP_CAPABILITY_PROBE_BUDGET_SECONDS = 60.0

#: Settings defaults. Keys match the allowlist in ``settings.update``.
DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "system",  # light | dark | system
    # The operating system's own Downloads folder. A person should not have
    # to name a destination before every single download — the folder the
    # system already keeps its downloads in is the obvious one, and it can
    # be changed in Settings.
    "output_dir": str(default_download_dir()),
    "download_concurrency": 2,
    "transcode_concurrency": 1,
    "filename_template": "{title}.{ext}",
    "collision_policy": "ask",
    "notifications": True,
    "confirm_before_delete": True,
    "bandwidth_limit": None,
    "user_ffmpeg_path": None,
    "user_ffprobe_path": None,
    "user_javascript_path": None,
    "proxy": None,
    "cookies_from_browser": None,
    "embed_metadata": True,
    "embed_thumbnail": False,
    "write_subtitles": False,
    "subtitle_languages": [],
    "telemetry": False,
    # The acceptance of the VyDrill Educational Use Licence is recorded with
    # the settings, so the application can show when the terms were accepted
    # and which version of them it was.
    "legal_terms_accepted": False,
    "legal_terms_version": None,
}

#: Settings keys the UI is allowed to change.
SETTINGS_ALLOWLIST = frozenset(DEFAULT_SETTINGS.keys())

#: Settings the engine presents but does not store.
#:
#: They are conveniences rather than settings: the folder the operating
#: system keeps its downloads in, for one. The engine puts them among the
#: settings so that the interface can show them, and a client that sends
#: the settings back as it received them must not be told that it is wrong.
#: They are therefore ignored when they arrive — the real setting is
#: ``output_dir``, and that one is stored as usual.
READ_ONLY_SETTINGS = frozenset({"default_output_dir"})

#: Sink for lifecycle events: ``(job_id, event_type, payload)``.
EventSink = Callable[[str, str, dict[str, Any]], None]


class EventDispatcher:
    """Late-bound fan-out point for engine events.

    The host installs the event sink **after** the engine has been composed —
    the desktop shell has to build the bridge before it can receive anything —
    so the engine services must not capture the sink by value when they are
    constructed. They forward to this dispatcher instead, and the dispatcher
    resolves the installed sink at call time.

    Without this indirection the sink would still be ``None`` when
    :func:`build_application` wires the job service and the worker pool, and
    every progress event would be silently dropped.
    """

    __slots__ = ("_lock", "_sink")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sink: EventSink | None = None

    def set_sink(self, sink: EventSink | None) -> None:
        """Install (or clear) the callback that receives engine events."""
        with self._lock:
            self._sink = sink

    @property
    def has_sink(self) -> bool:
        """True when a sink is installed."""
        with self._lock:
            return self._sink is not None

    def emit(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        """Forward one event to the installed sink, if there is one."""
        with self._lock:
            sink = self._sink
        if sink is None:
            return
        sink(job_id, event_type, payload)


@dataclass(slots=True)
class CapabilityHolder:
    """Mutable holder for the FFmpeg capability snapshot.

    Capabilities are probed once at startup and refreshed when the user
    changes the FFmpeg path. Components that need them at job time read
    through the holder, so they always see the current snapshot.
    """

    snapshot: CapabilitySnapshot = field(default_factory=CapabilitySnapshot)

    def __call__(self) -> CapabilitySnapshot:
        return self.snapshot


def _capability_probe_budget_seconds() -> float:
    """Return the total startup budget for capability discovery."""
    if detect_platform() == "android":
        return ANDROID_CAPABILITY_PROBE_BUDGET_SECONDS
    return DESKTOP_CAPABILITY_PROBE_BUDGET_SECONDS


def _probe_runtime_capabilities(
    binaries: BinaryManager,
    *,
    deadline: float | None = None,
) -> CapabilitySnapshot:
    """Probe capabilities and audio ceilings against one shared deadline.

    The capability table and the audio calibration do not each receive a new
    timeout. They share the absolute deadline created here, so every
    subprocess timeout and every worker join is bounded by the same total
    startup budget.
    """
    if deadline is None:
        deadline = time.monotonic() + _capability_probe_budget_seconds()

    try:
        snapshot = probe_capabilities(binaries, deadline=deadline)
    except Exception as exc:  # pragma: no cover - defensive
        # Capability discovery is optional at startup. An unexpected probe
        # failure must not prevent the application from opening.
        logger.warning(
            f"could not probe FFmpeg capabilities: {exc}",
            extra={"component": "bootstrap"},
        )
        return CapabilitySnapshot(error=f"Could not probe FFmpeg capabilities: {exc}")

    if not snapshot.available:
        return snapshot

    ladders = advertised_audio_bitrate_ladders(snapshot)
    if not ladders:
        return snapshot

    try:
        snapshot.audio_bitrates = probe_audio_bitrates(
            str(binaries.ffmpeg_path()),
            ladders,
            deadline=deadline,
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(
            f"could not measure the audio bitrate ceilings: {exc}",
            extra={"component": "bootstrap"},
        )
        return snapshot

    if time.monotonic() >= deadline and snapshot.error is None:
        snapshot.error = "Audio bitrate calibration timed out; the capability snapshot is partial."
    return snapshot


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
    capability_holder: CapabilityHolder
    started_at: float
    events: EventDispatcher
    stream: StreamService
    updater: ComponentUpdater
    user_javascript_path: str | None = None

    @property
    def capabilities(self) -> CapabilitySnapshot:
        """The current FFmpeg capability snapshot."""
        return self.capability_holder.snapshot

    def set_event_sink(self, sink: EventSink | None) -> None:
        """Install the callback that receives this application's events."""
        self.events.set_sink(sink)

    def refresh_capabilities(self) -> CapabilitySnapshot:
        """Re-probe FFmpeg capabilities and publish the new snapshot."""
        snapshot = _probe_runtime_capabilities(self.binaries)
        self.capability_holder.snapshot = snapshot
        return snapshot

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start the worker pool and reconcile interrupted jobs."""
        self.worker_pool.start()
        self._recover_interrupted_jobs()

    def stop(self) -> None:
        """Gracefully stop the engine."""
        self.worker_pool.stop(timeout=10.0)
        self.stream.stop()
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
            "javascript": js_runtime_health(self.user_javascript_path),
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


#: The environment variable that turns the engine into the YouTube player.
YOUTUBE_ONLY_ENV = "VYDRILL_YOUTUBE_ONLY"

#: The values of that variable that mean "yes".
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def youtube_only_is_requested() -> bool:
    """Whether the engine should serve YouTube and nothing else.

    The YouTube application ships with this set, so the sources it does not
    use are never even composed.
    """
    return os.environ.get(YOUTUBE_ONLY_ENV, "").strip().lower() in TRUTHY_VALUES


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
            GenericAdapter(
                proxy=settings.get("proxy"),
                cookies_from_browser=settings.get("cookies_from_browser"),
                js_runtime_path=settings.get("user_javascript_path"),
            ),
            YouTubeAdapter(
                proxy=settings.get("proxy"),
                cookies_from_browser=settings.get("cookies_from_browser"),
                js_runtime_path=settings.get("user_javascript_path"),
            ),
        ]
    )

    # The YouTube application is built for one source.  Dropping the others
    # means a link to any other site is refused with a clear message
    # instead of being opened by an extractor the user never asked for.
    if youtube_only_is_requested():
        registry = SourceRegistry(
            [
                YouTubeAdapter(
                    proxy=settings.get("proxy"),
                    cookies_from_browser=settings.get("cookies_from_browser"),
                    js_runtime_path=settings.get("user_javascript_path"),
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

    # A source disabled in the database must not be routed to.
    for row in source_repo.list():
        if not row.get("enabled", 1):
            registry.set_enabled(str(row.get("adapter_key")), False)

    url_policy = UrlPolicyService()
    probe = MediaProbeService(binaries)
    processor = MediaProcessService(binaries)
    verifier = OutputVerifier(probe)

    job_repo = JobRepository(db)
    output_repo = OutputRepository(db)
    library_repo = LibraryRepository(db)

    capability_holder = CapabilityHolder()
    events = EventDispatcher()

    # Remember this dispatcher so ``set_event_sink`` can reach it even though
    # the sink is installed after the object graph has been composed.
    global _current_dispatcher
    _current_dispatcher = events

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
        capabilities=capability_holder,
        on_event=events.emit,
    )

    discovery = DiscoveryService(registry, url_policy)

    stream = StreamService(
        registry=registry,
        cache_dir=paths.cache / "streams",
        url_policy=url_policy,
        binaries=binaries,
        capabilities=capability_holder,
        on_event=events.emit,
    )

    updater = ComponentUpdater(binaries=binaries)

    worker_pool = WorkerPool(
        executor=job_service,
        concurrency=max(1, int(settings.get("download_concurrency") or 2)),
        name="vydrill-download",
        on_event=events.emit,
    )

    capabilities = _probe_runtime_capabilities(binaries)
    capability_holder.snapshot = capabilities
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
        capability_holder=capability_holder,
        started_at=time.time(),
        events=events,
        stream=stream,
        updater=updater,
        user_javascript_path=settings.get("user_javascript_path"),
    )


#: Dispatcher of the most recently composed application.
#:
#: The desktop shell installs its sink after the engine exists, so the
#: module-level helper cannot know the dispatcher at import time. Keeping a
#: reference to the latest one preserves the simple ``set_event_sink(...)``
#: API used by the IPC server and by the shell.
_current_dispatcher: EventDispatcher | None = None


def set_event_sink(sink: EventSink | None) -> None:
    """Install the callback used to publish job events to the host.

    The sink is resolved when an event is emitted, never when the engine is
    composed, so it may be installed (or replaced) at any time.
    """
    global _current_dispatcher
    if _current_dispatcher is not None:
        _current_dispatcher.set_sink(sink)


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
