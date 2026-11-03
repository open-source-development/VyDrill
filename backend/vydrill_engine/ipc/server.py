"""Sidecar IPC server (architecture §9.2, §15).

Reads newline-delimited JSON requests from stdin and writes responses and
events to stdout. Logs go to stderr. Every command is explicitly allowlisted
— there is no generic "execute" or "read file" command.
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
    set_event_sink,
)
from ..application.profiles import all_profiles, get_profile, resolve_profile
from ..diagnostics.logging import export_diagnostic_bundle, get_logger
from ..domain.errors import VyDrillError
from ..domain.jobs import JobPriority, JobState
from ..domain.models import JobConfig
from ..media.capabilities import CapabilitySnapshot, probe_capabilities
from .protocol import Channel, Event, ProtocolError, Request, Response

logger = get_logger("ipc")

#: Audio output formats offered by the UI.
#:
#: ``encoders`` lists candidate FFmpeg encoder names in preference order. The
#: first one the installed build actually supports is used, so the UI can only
#: ever offer a format this machine can produce.
#:
#: Note on bitrates: MPEG-1 Layer III (MP3) tops out at **320 kbps** — there is
#: no valid 640 kbps MP3. 640 kbps is offered where the codec genuinely
#: supports it (AAC), alongside lossless FLAC and WAV.
AUDIO_OUTPUT_FORMATS: dict[str, dict[str, Any]] = {
    "mp3": {
        "encoders": ["libmp3lame", "libshine", "mp3"],
        "muxer": "mp3",
        "label": "MP3",
        "bitrates": ["128", "160", "192", "256", "320"],
        "default_bitrate": "320",
        "max_bitrate": "320",
        "lossless": False,
        "note": "MPEG-1 Layer III supports up to 320 kbps. For higher bitrates use AAC, FLAC or WAV.",
    },
    "m4a": {
        "encoders": ["aac"],
        "muxer": "ipod",
        "label": "M4A (AAC)",
        "bitrates": ["128", "192", "256", "320", "640"],
        "default_bitrate": "256",
        "max_bitrate": "640",
        "lossless": False,
        "note": "AAC in an MP4 container. Supports up to 640 kbps.",
    },
    "aac": {
        "encoders": ["aac"],
        "muxer": "adts",
        "label": "AAC",
        "bitrates": ["128", "192", "256", "320", "640"],
        "default_bitrate": "256",
        "max_bitrate": "640",
        "lossless": False,
        "note": "Raw AAC stream. Supports up to 640 kbps.",
    },
    "wav": {
        "encoders": ["pcm_s16le", "pcm_s24le"],
        "muxer": "wav",
        "label": "WAV (lossless)",
        "bitrates": [],
        "default_bitrate": None,
        "max_bitrate": None,
        "lossless": True,
        "note": "Uncompressed PCM. Large files, no quality loss.",
    },
    "flac": {
        "encoders": ["flac"],
        "muxer": "flac",
        "label": "FLAC (lossless)",
        "bitrates": [],
        "default_bitrate": None,
        "max_bitrate": None,
        "lossless": True,
        "note": "Lossless compression. Larger than lossy formats but bit-perfect.",
    },
    "opus": {
        "encoders": ["libopus"],
        "muxer": "opus",
        "label": "Opus",
        "bitrates": ["64", "96", "128", "160", "192", "256"],
        "default_bitrate": "160",
        "max_bitrate": "256",
        "lossless": False,
        "note": "Best quality per bit for speech and music at low bitrates.",
    },
    "ogg": {
        "encoders": ["libvorbis"],
        "muxer": "ogg",
        "label": "OGG Vorbis",
        "bitrates": ["128", "192", "256", "320", "500"],
        "default_bitrate": "192",
        "max_bitrate": "500",
        "lossless": False,
        "note": "Vorbis in an OGG container.",
    },
    "wma": {
        "encoders": ["wmav2"],
        "muxer": "asf",
        "label": "WMA",
        "bitrates": ["128", "192", "256", "320"],
        "default_bitrate": "192",
        "max_bitrate": "320",
        "lossless": False,
        "note": "Windows Media Audio.",
    },
}

#: Video containers offered by the UI.
VIDEO_CONTAINERS = ["mp4", "mkv", "webm", "mov", "avi", "mpg", "flv"]


def resolve_audio_encoder(capabilities: CapabilitySnapshot, format_key: str) -> str | None:
    """Return the encoder this machine can actually use for a format."""
    spec = AUDIO_OUTPUT_FORMATS.get(format_key)
    if not spec:
        return None
    for encoder in spec["encoders"]:
        if encoder in capabilities.encoders:
            return encoder
    return None


def available_audio_formats(capabilities: CapabilitySnapshot) -> dict[str, dict[str, Any]]:
    """Return only the audio formats the installed FFmpeg can produce."""
    result: dict[str, dict[str, Any]] = {}
    for key, spec in AUDIO_OUTPUT_FORMATS.items():
        encoder = resolve_audio_encoder(capabilities, key)
        if encoder and spec["muxer"] in capabilities.muxers:
            result[key] = {**spec, "encoder": encoder}
    return result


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
            "library.search": self._handle_library_search,
            "library.remove": self._handle_library_remove,
            "settings.get": self._handle_settings_get,
            "settings.update": self._handle_settings_update,
            "profiles.list": self._handle_profiles_list,
            "diagnostics.export": self._handle_diagnostics_export,
            "diagnostics.health": self._handle_diagnostics_health,
            "capabilities.get": self._handle_capabilities,
        }

    # -- main loop ----------------------------------------------------------

    def serve_forever(self) -> None:
        """Read requests until stdin closes."""
        set_event_sink(self._publish_event)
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
        handler = self._handlers.get(request.type)
        if handler is None:
            self.channel.send_error(
                request.request_id,
                "COMMAND_NOT_ALLOWED",
                f"Unknown command: {request.type}",
            )
            return

        try:
            payload = handler(request)
        except VyDrillError as exc:
            self.channel.send_response(
                Response(
                    request_id=request.request_id,
                    ok=False,
                    error={**exc.to_dict(), "correlation_id": request.request_id},
                )
            )
            return
        except Exception as exc:
            logger.exception("command failed", extra={"component": "ipc"})
            self.channel.send_response(
                Response(
                    request_id=request.request_id,
                    ok=False,
                    error={
                        "code": "INTERNAL_ERROR",
                        "message": str(exc)[:300],
                        "retryable": False,
                        "correlation_id": request.request_id,
                    },
                )
            )
            return

        self.channel.send_response(
            Response(request_id=request.request_id, ok=True, payload=payload)
        )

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
        return {
            "adapters": self.app.registry.capabilities(),
            "audio_formats": available_audio_formats(self.app.capabilities),
            "video_containers": VIDEO_CONTAINERS,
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
        config.url = f"file://{source}"
        config.extra["local_source"] = source
        config.extra["conversion"] = True

        job = self.app.jobs.create_job(config, title=Path(source).name)
        self.app.worker_pool.submit(job.id)
        return {"job_id": job.id, "job": job.to_dict()}

    def _handle_library_search(self, request: Request) -> dict[str, Any]:
        query = str(request.payload.get("query") or "")
        items = self.app.library_repo.search(query, limit=int(request.payload.get("limit") or 200))
        return {"items": items}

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
            self.app.capabilities = probe_capabilities(self.app.binaries)

        return {"settings": {**DEFAULT_SETTINGS, **self.app.settings_repo.all()}}

    def _handle_profiles_list(self, request: Request) -> dict[str, Any]:
        return {"profiles": [p.to_dict() for p in all_profiles()]}

    def _handle_capabilities(self, request: Request) -> dict[str, Any]:
        if request.payload.get("refresh"):
            self.app.capabilities = probe_capabilities(self.app.binaries)
        return {
            "capabilities": self.app.capabilities.to_dict(),
            "audio_formats": available_audio_formats(self.app.capabilities),
            "video_containers": VIDEO_CONTAINERS,
        }

    def _handle_diagnostics_health(self, request: Request) -> dict[str, Any]:
        return {
            "binaries": self.app.binaries.health(),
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
