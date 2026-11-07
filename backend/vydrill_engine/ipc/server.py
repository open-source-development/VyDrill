"""Engine command dispatch (architecture §9.2, §15).

This module owns the **command allowlist** and the request/response contract.
It is transport-agnostic: :meth:`IpcServer.handle_message` takes a request
dictionary and returns a response dictionary, so the same commands can be
driven over the newline-delimited JSON sidecar protocol or over the desktop
bridge's local HTTP transport.

Every command is explicitly allowlisted — there is no generic "execute" or
"read file" command.
"""

from __future__ import annotations

import contextlib
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import __version__
from ..application.bootstrap import (
    DEFAULT_SETTINGS,
    SETTINGS_ALLOWLIST,
    Application,
    build_application,
)
from ..application.profiles import all_profiles, get_profile, resolve_profile
from ..diagnostics.logging import export_diagnostic_bundle, get_logger
from ..domain.errors import VyDrillError
from ..domain.jobs import JobPriority, JobState
from ..domain.models import JobConfig
from ..media.capabilities import CapabilitySnapshot
from ..media.formats import (
    AUDIO_OUTPUT_FORMATS,
    VIDEO_CODECS,
    VIDEO_CONTAINERS,
    available_audio_codecs,
    available_audio_formats,
    available_video_codecs,
    available_video_containers,
    resolve_audio_encoder,
)
from ..platform.dialogs import reveal_in_folder, select_directory, select_file
from ..platform.js_runtime import js_runtime_health
from .protocol import Channel, Event, ProtocolError, Request, Response

logger = get_logger("ipc")

__all__ = [
    "AUDIO_OUTPUT_FORMATS",
    "VIDEO_CONTAINERS",
    "IpcServer",
    "available_audio_formats",
    "main",
    "resolve_audio_encoder",
]


def format_catalogue(capabilities: CapabilitySnapshot) -> dict[str, Any]:
    """Return everything the UI needs to offer a valid output choice.

    Only containers and codecs the installed FFmpeg can actually produce are
    included (architecture §6.4).
    """
    return {
        "audio_formats": available_audio_formats(capabilities),
        "video_containers": available_video_containers(capabilities),
        "video_codecs": available_video_codecs(capabilities),
        "all_video_codecs": list(VIDEO_CODECS),
        "audio_codecs": available_audio_codecs(capabilities),
    }

#: Audio output formats offered by the UI.
#:
#: The catalogue itself lives in :mod:`vydrill_engine.media.formats`, next to
#: the container and codec catalogues it has to stay consistent with.

#: Video containers offered by the UI.
VIDEO_CONTAINER_KEYS = [spec["key"] for spec in VIDEO_CONTAINERS]


class IpcServer:
    """Dispatches protocol requests to application services."""

    def __init__(self, app: Application, channel: Channel | None = None) -> None:
        self.app = app
        self.channel = channel or Channel()
        self._handlers: dict[str, Callable[[Request], dict[str, Any]]] = self._build_handlers()
        self._stop = threading.Event()

    # -- handler registration ----------------------------------------------

    def _build_handlers(self) -> dict[str, Callable[[Request], dict[str, Any]]]:
        return {
            "ping": self._handle_ping,
            "app.get_status": self._handle_status,
            "source.validate_url": self._handle_validate_url,
            "source.list": self._handle_source_list,
            "source.discover": self._handle_discover,
            "playlist.discover": self._handle_playlist_discover,
            "playlist.enqueue": self._handle_playlist_enqueue,
            "job.create": self._handle_job_create,
            "job.list": self._handle_job_list,
            "job.get": self._handle_job_get,
            "job.pause": self._handle_job_pause,
            "job.resume": self._handle_job_resume,
            "job.cancel": self._handle_job_cancel,
            "job.retry": self._handle_job_retry,
            "media.probe": self._handle_media_probe,
            "media.convert": self._handle_media_convert,
            "dialog.select_directory": self._handle_select_directory,
            "dialog.select_file": self._handle_select_file,
            "platform.reveal": self._handle_reveal,
            "library.search": self._handle_library_search,
            "library.remove": self._handle_library_remove,
            "history.clear": self._handle_history_clear,
            "settings.get": self._handle_settings_get,
            "settings.update": self._handle_settings_update,
            "profiles.list": self._handle_profiles_list,
            "diagnostics.export": self._handle_diagnostics_export,
            "diagnostics.health": self._handle_diagnostics_health,
            "diagnostics.fetch_binaries": self._handle_fetch_binaries,
            "capabilities.get": self._handle_capabilities,
        }

    # -- main loop ----------------------------------------------------------

    def serve_forever(self) -> None:
        """Read requests until stdin closes."""
        self.app.set_event_sink(self._publish_event)
        self.app.start()
        logger.info("sidecar ready", extra={"component": "ipc"})

        try:
            while not self._stop.is_set():
                try:
                    request = self.channel.read_request()
                except ProtocolError as exc:
                    self.channel.send_error("", "PROTOCOL_INVALID", str(exc))
                    continue
                if request is None:
                    break
                self._dispatch(request)
        finally:
            self.app.stop()
            logger.info("sidecar stopped", extra={"component": "ipc"})

    def stop(self) -> None:
        self._stop.set()

    def _dispatch(self, request: Request) -> None:
        """Dispatch a request over the NDJSON sidecar channel."""
        response = self._dispatch_request(request)
        if response.get("ok"):
            self.channel.send_response(
                Response(
                    request_id=str(response.get("request_id") or ""),
                    ok=True,
                    payload=response.get("payload") or {},
                )
            )
        else:
            error = response.get("error") or {}
            self.channel.send_error(
                str(response.get("request_id") or ""),
                str(error.get("code") or "INTERNAL_ERROR"),
                str(error.get("message") or "The engine reported an error."),
            )

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one request message and return the response message.

        This is the transport-agnostic entry point used by the desktop
        bridge, so both transports share exactly the same allowlist, error
        mapping and payload shapes.
        """
        try:
            request = Request.from_dict(message)
        except ProtocolError as exc:
            return Response(
                request_id="",
                ok=False,
                error={
                    "code": "PROTOCOL_INVALID",
                    "message": str(exc),
                    "retryable": False,
                },
            ).to_dict()
        return self._dispatch_request(request)

    def _dispatch_request(self, request: Request) -> dict[str, Any]:
        """Run the handler for a request and build the response message."""
        handler = self._handlers.get(request.type)
        if handler is None:
            return Response(
                request_id=request.request_id,
                ok=False,
                error={
                    "code": "COMMAND_NOT_ALLOWED",
                    "message": f"Unknown command: {request.type}",
                    "retryable": False,
                    "correlation_id": request.request_id,
                },
            ).to_dict()

        try:
            payload = handler(request)
        except VyDrillError as exc:
            return Response(
                request_id=request.request_id,
                ok=False,
                error={**exc.to_dict(), "correlation_id": request.request_id},
            ).to_dict()
        except Exception as exc:
            logger.exception("command failed", extra={"component": "ipc"})
            return Response(
                request_id=request.request_id,
                ok=False,
                error={
                    "code": "INTERNAL_ERROR",
                    "message": str(exc)[:300],
                    "retryable": False,
                    "correlation_id": request.request_id,
                },
            ).to_dict()

        return Response(request_id=request.request_id, ok=True, payload=payload).to_dict()

    def _publish_event(self, job_id: str, event_type: str, payload: dict) -> None:
        """Forward a job event to the host."""
        with contextlib.suppress(Exception):
            self.channel.send_event(Event(type=event_type, payload={"job_id": job_id, **payload}))

    # -- handlers -----------------------------------------------------------

    def _handle_ping(self, request: Request) -> dict[str, Any]:
        return {"pong": True, "version": __version__, "time": time.time()}

    def _handle_status(self, request: Request) -> dict[str, Any]:
        return self.app.status()

    def _handle_source_list(self, request: Request) -> dict[str, Any]:
        catalogue = format_catalogue(self.app.capabilities)
        return {
            "adapters": self.app.registry.capabilities(),
            "audio_formats": catalogue["audio_formats"],
            "video_containers": catalogue["video_containers"],
        }

    def _handle_validate_url(self, request: Request) -> dict[str, Any]:
        url = str(request.payload.get("url") or "")
        return self.app.discovery.validate(url)

    def _handle_discover(self, request: Request) -> dict[str, Any]:
        url = str(request.payload.get("url") or "")
        kind, result = self.app.discovery.discover_auto(url)
        if kind == "playlist":
            return {"kind": "playlist", "playlist": result.to_dict()}
        return {"kind": "media", "media": result.to_dict()}

    def _handle_playlist_discover(self, request: Request) -> dict[str, Any]:
        url = str(request.payload.get("url") or "")
        playlist = self.app.discovery.discover_playlist(url)
        return {"playlist": playlist.to_dict()}

    def _handle_playlist_enqueue(self, request: Request) -> dict[str, Any]:
        payload = request.payload
        url = str(payload.get("url") or "")
        config = JobConfig.from_dict(payload.get("config") or {})
        config.url = url
        selected = list(payload.get("selected") or [])
        profile_key = payload.get("profile")
        priority = JobPriority(payload.get("priority") or "NORMAL")

        playlist = self.app.discovery.discover_playlist(url)

        profile = get_profile(profile_key) if profile_key else None
        if profile:
            info = (
                self.app.discovery.discover(playlist.entries[0].url) if playlist.entries else None
            )
            if info:
                selection = resolve_profile(profile, info)
                config.video_format_id = (
                    selection.video_format.format_id if selection.video_format else None
                )
                config.audio_format_id = (
                    selection.audio_format.format_id if selection.audio_format else None
                )
                config.processing_mode = selection.processing_mode
                config.container = selection.container
                config.audio_format = selection.audio_output_format
                config.audio_bitrate = selection.audio_bitrate

        parent, children = self.app.jobs.create_playlist_jobs(
            playlist, config, selected, profile=profile, priority=priority
        )
        # Only the parent is queued: the parent drives its children so an item
        # is never handed to the worker pool twice.
        self.app.worker_pool.submit(parent.id)

        return {
            "parent_job_id": parent.id,
            "job_ids": [child.id for child in children],
            "total": len(children),
        }

    def _handle_job_create(self, request: Request) -> dict[str, Any]:
        payload = request.payload
        config = JobConfig.from_dict(payload.get("config") or {})
        profile_key = payload.get("profile")
        priority = JobPriority(payload.get("priority") or "NORMAL")

        profile = get_profile(profile_key) if profile_key else None
        if profile and config.url:
            info = self.app.discovery.discover(config.url)
            selection = resolve_profile(profile, info)
            config.video_format_id = (
                selection.video_format.format_id if selection.video_format else None
            )
            config.audio_format_id = (
                selection.audio_format.format_id if selection.audio_format else None
            )
            config.processing_mode = selection.processing_mode
            config.container = selection.container
            config.audio_format = selection.audio_output_format
            config.audio_bitrate = selection.audio_bitrate

        job = self.app.jobs.create_job(
            config,
            priority=priority,
            title=payload.get("title"),
            source_key=payload.get("source_key"),
        )
        self.app.worker_pool.submit(job.id)
        return {"job_id": job.id, "job": job.to_dict()}

    def _handle_job_list(self, request: Request) -> dict[str, Any]:
        states = request.payload.get("states")
        state_filter = [JobState(s) for s in states] if states else None
        jobs = self.app.job_repo.list_jobs(
            states=state_filter,
            parent_job_id=request.payload.get("parent_job_id"),
            limit=int(request.payload.get("limit") or 200),
            offset=int(request.payload.get("offset") or 0),
            search=request.payload.get("search"),
        )
        return {
            "jobs": [job.to_dict() for job in jobs],
            "total": self.app.job_repo.count(state_filter),
        }

    def _handle_job_get(self, request: Request) -> dict[str, Any]:
        job_id = str(request.payload.get("job_id") or "")
        job = self.app.job_repo.get(job_id)
        if job is None:
            raise VyDrillError("Job not found.", code="INPUT_INVALID_OPTION")
        outputs = self.app.output_repo.list_for_job(job_id)
        return {
            "job": job.to_dict(),
            "outputs": [o.to_dict() for o in outputs],
            "events": self.app.job_repo.events(job_id),
        }

    def _handle_job_pause(self, request: Request) -> dict[str, Any]:
        job_id = str(request.payload.get("job_id") or "")
        ok = self.app.jobs.pause(job_id)
        self.app.worker_pool.cancel(job_id)
        return {"ok": ok, "job_id": job_id}

    def _handle_job_resume(self, request: Request) -> dict[str, Any]:
        job_id = str(request.payload.get("job_id") or "")
        ok = self.app.jobs.resume(job_id)
        if ok:
            self.app.worker_pool.submit(job_id)
        return {"ok": ok, "job_id": job_id}

    def _handle_job_cancel(self, request: Request) -> dict[str, Any]:
        job_id = str(request.payload.get("job_id") or "")
        self.app.worker_pool.cancel(job_id)
        ok = self.app.jobs.cancel(job_id)
        return {"ok": ok, "job_id": job_id}

    def _handle_job_retry(self, request: Request) -> dict[str, Any]:
        job_id = str(request.payload.get("job_id") or "")
        job = self.app.jobs.retry(job_id)
        self.app.worker_pool.submit(job.id)
        return {"ok": True, "job": job.to_dict()}

    def _handle_media_probe(self, request: Request) -> dict[str, Any]:
        path = str(request.payload.get("path") or "")
        probe = self.app.probe.probe(path)
        return {"probe": probe.to_dict()}

    def _handle_media_convert(self, request: Request) -> dict[str, Any]:
        """Convert a local file using FFmpeg, driven by the queue."""
        payload = request.payload
        source = str(payload.get("path") or "")
        config = JobConfig.from_dict(payload.get("config") or {})

        job = self.app.jobs.create_conversion_job(source, config, title=payload.get("title"))
        self.app.worker_pool.submit(job.id)
        return {"job_id": job.id, "job": job.to_dict()}

    def _handle_history_clear(self, request: Request) -> dict[str, Any]:
        """Remove finished job records from the history.

        Media files are never deleted — only the job records (architecture §16.3).
        """
        removed = self.app.job_repo.clear_history()
        return {"ok": True, "removed": removed}

    def _handle_fetch_binaries(self, request: Request) -> dict[str, Any]:
        """Provision FFmpeg/FFprobe for this operating system.

        This is an explicit, user-initiated download of the build that matches
        the running OS and CPU. Binaries are never replaced silently.
        """
        result = self.app.binaries.fetch()
        self.app.refresh_capabilities()
        return result

    def _handle_library_search(self, request: Request) -> dict[str, Any]:
        query = str(request.payload.get("query") or "")
        items = self.app.library_repo.search(query, limit=int(request.payload.get("limit") or 200))
        return {"items": items}

    # -- native integration --------------------------------------------------

    def _handle_select_directory(self, request: Request) -> dict[str, Any]:
        """Open the operating system's folder picker."""
        title = str(request.payload.get("title") or "Choose a folder")
        path = select_directory(title)
        return {"path": path, "cancelled": path is None}

    def _handle_select_file(self, request: Request) -> dict[str, Any]:
        """Open the operating system's file picker."""
        title = str(request.payload.get("title") or "Choose a file")
        kind = str(request.payload.get("kind") or "media")
        path = select_file(title, kind)
        return {"path": path, "cancelled": path is None}

    def _handle_reveal(self, request: Request) -> dict[str, Any]:
        """Show a file in the operating system's file manager."""
        path = str(request.payload.get("path") or "")
        if not path:
            raise VyDrillError("No path was given.", code="INPUT_INVALID_OPTION")
        return {"ok": reveal_in_folder(path)}

    def _handle_library_remove(self, request: Request) -> dict[str, Any]:
        library_id = str(request.payload.get("library_id") or "")
        # Removing a library record never deletes the media file.
        self.app.library_repo.remove(library_id)
        return {"ok": True}

    def _handle_settings_get(self, request: Request) -> dict[str, Any]:
        stored = self.app.settings_repo.all()
        return {"settings": {**DEFAULT_SETTINGS, **stored}}

    def _handle_settings_update(self, request: Request) -> dict[str, Any]:
        incoming = request.payload.get("settings") or {}
        rejected = [k for k in incoming if k not in SETTINGS_ALLOWLIST]
        if rejected:
            raise VyDrillError(
                f"Unknown setting(s): {', '.join(sorted(rejected))}",
                code="INPUT_INVALID_OPTION",
            )

        for key, value in incoming.items():
            self.app.settings_repo.set(key, value)

        # Re-resolve binaries if the user changed an external path.
        if "user_ffmpeg_path" in incoming or "user_ffprobe_path" in incoming:
            self.app.binaries.user_ffmpeg = incoming.get("user_ffmpeg_path")
            self.app.binaries.user_ffprobe = incoming.get("user_ffprobe_path")
            self.app.binaries.invalidate()
            self.app.refresh_capabilities()

        return {"settings": {**DEFAULT_SETTINGS, **self.app.settings_repo.all()}}

    def _handle_profiles_list(self, request: Request) -> dict[str, Any]:
        return {"profiles": [p.to_dict() for p in all_profiles()]}

    def _handle_capabilities(self, request: Request) -> dict[str, Any]:
        if request.payload.get("refresh"):
            self.app.refresh_capabilities()
        catalogue = format_catalogue(self.app.capabilities)
        return {
            "capabilities": self.app.capabilities.to_dict(),
            **catalogue,
        }

    def _handle_diagnostics_health(self, request: Request) -> dict[str, Any]:
        return {
            "binaries": self.app.binaries.health(),
            "javascript": js_runtime_health(self.app.user_javascript_path),
            "capabilities": self.app.capabilities.to_dict(),
            "database_healthy": self.app.db.integrity_check(),
            "schema_version": self.app.db.schema_version,
        }

    def _handle_diagnostics_export(self, request: Request) -> dict[str, Any]:
        target = Path(
            request.payload.get("path")
            or (
                self.app.paths.data_root
                / "diagnostics"
                / f"vydrill-diagnostics-{int(time.time())}.zip"
            )
        )
        job_metadata = [
            {
                "id": job.id,
                "state": job.state.value,
                "title": job.title,
                "created_at": job.created_at,
                "error_code": job.error_code,
            }
            for job in self.app.job_repo.list_jobs(limit=50)
        ]
        path = export_diagnostic_bundle(
            target,
            app_version=__version__,
            platform_info=self.app.status()["platform"],
            binary_manifest=self.app.binaries.manifest(),
            log_dir=self.app.paths.logs,
            job_metadata=job_metadata,
        )
        return {"path": str(path)}


def main() -> int:
    """Entry point for the packaged sidecar."""
    app = build_application()
    server = IpcServer(app)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
