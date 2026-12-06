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
    READ_ONLY_SETTINGS,
    SETTINGS_ALLOWLIST,
    Application,
    build_application,
)
from ..application.profiles import all_profiles, get_profile, resolve_profile
from ..diagnostics.logging import export_diagnostic_bundle, get_logger
from ..domain.errors import VyDrillError
from ..domain.jobs import JobPriority, JobState
from ..domain.models import JobConfig, PlaylistInfo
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
from ..platform.android import AndroidNativeError
from ..platform.clipboard import read_text as read_clipboard_text
from ..platform.clipboard import write_text as write_clipboard_text
from ..platform.dialogs import reveal_in_folder, select_directory, select_file
from ..platform.js_runtime import clear_js_runtime_cache, js_runtime_health
from ..platform.paths import default_download_dir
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
        #: The WebView's real media state, keyed by playback-session id.
        self._media_states: dict[str, str] = {}
        self._media_titles: dict[str, str] = {}
        #: The media position, in seconds, reported with that state.
        self._media_positions: dict[str, float] = {}
        self._media_lock = threading.RLock()

    # -- handler registration ----------------------------------------------

    def _build_handlers(self) -> dict[str, Callable[[Request], dict[str, Any]]]:
        return {
            "ping": self._handle_ping,
            "app.get_status": self._handle_status,
            "source.validate_url": self._handle_validate_url,
            "source.list": self._handle_source_list,
            "source.search": self._handle_source_search,
            "source.discover": self._handle_discover,
            "playlist.discover": self._handle_playlist_discover,
            "playlist.related": self._handle_related_discover,
            "playlist.enqueue": self._handle_playlist_enqueue,
            "job.create": self._handle_job_create,
            "job.list": self._handle_job_list,
            "job.get": self._handle_job_get,
            "job.pause": self._handle_job_pause,
            "job.resume": self._handle_job_resume,
            "job.cancel": self._handle_job_cancel,
            "job.retry": self._handle_job_retry,
            "job.delete": self._handle_job_delete,
            "media.probe": self._handle_media_probe,
            "media.convert": self._handle_media_convert,
            "dialog.select_directory": self._handle_select_directory,
            "dialog.select_file": self._handle_select_file,
            "platform.reveal": self._handle_reveal,
            "platform.share": self._handle_share,
            "platform.native_fullscreen": self._handle_native_fullscreen,
            "platform.native_picture_in_picture": self._handle_native_picture_in_picture,
            "platform.native_picture_in_picture_status": (
                self._handle_native_picture_in_picture_status
            ),
            "platform.media_state": self._handle_media_state,
            "clipboard.read_text": self._handle_clipboard_read_text,
            "clipboard.write_text": self._handle_clipboard_write_text,
            "library.search": self._handle_library_search,
            "library.remove": self._handle_library_remove,
            "library.delete": self._handle_library_delete,
            "history.clear": self._handle_history_clear,
            "settings.get": self._handle_settings_get,
            "settings.update": self._handle_settings_update,
            "profiles.list": self._handle_profiles_list,
            "stream.open": self._handle_stream_open,
            "stream.status": self._handle_stream_status,
            "stream.close": self._handle_stream_close,
            "diagnostics.export": self._handle_diagnostics_export,
            "diagnostics.health": self._handle_diagnostics_health,
            "diagnostics.fetch_binaries": self._handle_fetch_binaries,
            "diagnostics.updater_status": self._handle_updater_status,
            "diagnostics.update_component": self._handle_update_component,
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
            self.channel.send_response(
                Response(
                    request_id=str(response.get("request_id") or ""),
                    ok=False,
                    error=error,
                )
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
        except AndroidNativeError as exc:
            return Response(
                request_id=request.request_id,
                ok=False,
                error={**exc.to_dict(), "correlation_id": request.request_id},
            ).to_dict()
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

    def _handle_source_search(self, request: Request) -> dict[str, Any]:
        """Search the integrated source without changing playback state."""
        payload = request.payload
        query = str(payload.get("query") or "").strip()
        limit = payload.get("limit", 10)
        results = self.app.discovery.search(query, limit=limit)
        return {"results": [result.to_dict() for result in results]}

    def _handle_discover(self, request: Request) -> dict[str, Any]:
        url = str(request.payload.get("url") or "")
        if request.payload.get("for_playback"):
            # The player reads the media with FFmpeg, not with the extractor
            # that discovered it, so it asks for the addresses the source
            # hands out freely. The extraction is remembered, so opening the
            # stream straight afterwards does not fetch everything again.
            result = self.app.stream.discover_any_for_playback(url)
            if isinstance(result, PlaylistInfo):
                return {"kind": "playlist", "playlist": result.to_dict()}
            return {"kind": "media", "media": result.to_dict()}
        kind, result = self.app.discovery.discover_auto(url)
        if kind == "playlist":
            return {"kind": "playlist", "playlist": result.to_dict()}
        return {"kind": "media", "media": result.to_dict()}

    def _handle_playlist_discover(self, request: Request) -> dict[str, Any]:
        url = str(request.payload.get("url") or "")
        playlist = self.app.discovery.discover_playlist(url)
        return {"playlist": playlist.to_dict()}

    def _handle_related_discover(self, request: Request) -> dict[str, Any]:
        """The videos the source offers as a follow-up to this one."""
        url = str(request.payload.get("url") or "")
        playlist = self.app.discovery.discover_related(url)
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

    def _handle_job_delete(self, request: Request) -> dict[str, Any]:
        """Delete a job's records, keeping the media the user downloaded.

        The downloaded video belongs to the user: deleting a job removes it
        from VyDrill, not from the disk. The default therefore keeps the
        finished media.

        The one exception is the data of a transfer that never finished —
        yt-dlp's ``.part`` files. Those are removed either way, because they
        belong to no finished file. ``delete_media`` is the explicit opt-in
        for removing the media too.
        """
        job_id = str(request.payload.get("job_id") or "")
        # ``delete_files`` was the old name of the flag; it is still accepted so
        # that older automation keeps working.
        raw = request.payload.get("delete_media")
        if raw is None:
            raw = request.payload.get("delete_files", False)
        delete_media = bool(raw)
        # Stop the worker first: a running download would otherwise write into
        # a file that is being deleted.
        self.app.worker_pool.cancel(job_id)
        return self.app.jobs.delete(job_id, delete_media=delete_media)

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

    def _handle_updater_status(self, request: Request) -> dict[str, Any]:
        """Report the state of the tools that can be updated."""
        return self.app.updater.status()

    def _handle_update_component(self, request: Request) -> dict[str, Any]:
        """Update one of the tools VyDrill depends on.

        The update is explicit and user-initiated, and it only ever touches
        the environment VyDrill itself runs in — a separate downloader of the
        user's own is left exactly as it was.
        """
        component = str(request.payload.get("component") or "")
        check_only = bool(request.payload.get("check_only"))
        result = self.app.updater.update(component, check_only=check_only)
        # A new FFmpeg may carry codecs the application did not know about,
        # so the capabilities are read again after the update.
        if result.get("component") == "ffmpeg" and result.get("updated"):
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

    def _handle_share(self, request: Request) -> dict[str, Any]:
        """Open the operating system's share sheet for a file."""
        path = str(request.payload.get("path") or "")
        if not path:
            raise VyDrillError("No path was given.", code="INPUT_INVALID_OPTION")
        from ..platform.paths import detect_platform

        if detect_platform() == "android":
            from ..platform.android import share_file

            return {"ok": share_file(path)}
        return {"ok": False}

    def _handle_native_fullscreen(self, request: Request) -> dict[str, Any]:
        """Enter or leave Android's native fullscreen mode.

        Desktop browsers use their own Fullscreen API, so this command is an
        explicit no-op there.  Android's WebView delegates the operation to
        the native shell, which owns the system bars.
        """
        active = request.payload.get("active")
        if not isinstance(active, bool):
            raise VyDrillError(
                "active must be true or false.",
                code="INPUT_INVALID_OPTION",
            )

        from ..platform.paths import detect_platform

        if detect_platform() != "android":
            return {"ok": True, "supported": False, "active": False}

        from ..platform.android import set_fullscreen

        return set_fullscreen(active)

    def _handle_native_picture_in_picture(self, request: Request) -> dict[str, Any]:
        """Enter or leave Android's activity-level Picture-in-Picture mode."""
        active = request.payload.get("active")
        if not isinstance(active, bool):
            raise VyDrillError(
                "active must be true or false.",
                code="INPUT_INVALID_OPTION",
            )

        from ..platform.paths import detect_platform

        if detect_platform() != "android":
            return {"ok": True, "supported": False, "active": False}

        from ..platform.android import set_native_picture_in_picture

        return set_native_picture_in_picture(active)

    def _handle_native_picture_in_picture_status(
        self, request: Request
    ) -> dict[str, Any]:
        """Return Android's native Picture-in-Picture capability and state."""
        from ..platform.paths import detect_platform

        if detect_platform() != "android":
            return {"ok": True, "supported": False, "active": False}

        from ..platform.android import native_picture_in_picture_status

        return native_picture_in_picture_status()

    def _handle_media_state(self, request: Request) -> dict[str, Any]:
        """Record the WebView's real playback state.

        The foreground media service follows the media element itself.  An
        open backend session is not enough: the user may have paused it, or
        the video may have reached its end while the session is still cached
        for a moment.
        """
        state = request.payload.get("state")
        if state not in {"playing", "paused", "stopped"}:
            raise VyDrillError(
                "state must be playing, paused or stopped.",
                code="INPUT_INVALID_OPTION",
            )
        session_id = str(request.payload.get("session_id") or "").strip()
        title_value = request.payload.get("title")
        title = str(title_value).strip() if isinstance(title_value, str) else ""
        position_value = request.payload.get("position_seconds")
        position: float | None = None
        if isinstance(position_value, (int, float)) and position_value >= 0:
            position = float(position_value)

        with self._media_lock:
            if state == "stopped":
                self._media_states.pop(session_id, None)
                self._media_titles.pop(session_id, None)
                self._media_positions.pop(session_id, None)
            else:
                self._media_states[session_id] = state
                # An empty title is meaningful for a new untitled item.  Do
                # not let it inherit the previous item's notification title.
                if "title" in request.payload:
                    self._media_titles[session_id] = title
                # The reported position is what Android's media surfaces
                # start their own running clock from.
                if position is not None:
                    self._media_positions[session_id] = position
            self._sync_android_media_service_locked()

        return {"ok": True}

    def _sync_android_media_service_locked(self) -> None:
        """Publish the combined media state to Android.

        The caller holds ``_media_lock``.  At least one playing session keeps
        the service alive; a pause or stop of the last one releases it.
        """
        from ..platform.paths import detect_platform

        if detect_platform() != "android":
            return
        playing_sessions = [
            session_id
            for session_id, state in self._media_states.items()
            if state == "playing"
        ]
        title = ""
        session_id = ""
        position: float | None = None
        if playing_sessions:
            session_id = playing_sessions[0]
            title = self._media_titles.get(session_id, "")
            position = self._media_positions.get(session_id)
        try:
            from ..platform.android import set_playback_active

            set_playback_active(
                bool(playing_sessions),
                playing=bool(playing_sessions),
                title=title,
                session_id=session_id,
                position=position,
            )
        except Exception:
            # The media itself must continue even when Android's notification
            # service cannot be reached while the activity is restarting.
            logger.warning(
                "could not update the Android playback service",
                extra={"component": "ipc"},
            )

    def _handle_clipboard_read_text(self, request: Request) -> dict[str, Any]:
        """Read the text on the system clipboard.

        The web view has no context menu of its own, so the interface asks
        the engine for the clipboard instead.
        """
        text = read_clipboard_text()
        return {"ok": text is not None, "text": text or ""}

    def _handle_clipboard_write_text(self, request: Request) -> dict[str, Any]:
        """Put text on the system clipboard.

        Copying is explicit: the command is reached only when the user
        chooses Copy in VyDrill's own text menu. The engine uses the
        operating system's native clipboard, which is the only reliable path
        in older Android WebViews.
        """
        text = request.payload.get("text")
        if not isinstance(text, str):
            raise VyDrillError(
                "The clipboard text must be a string.",
                code="INPUT_INVALID_OPTION",
            )
        # The Android native endpoint accepts one mebibyte of request data.
        # Keep the engine's contract within that bound so the same command
        # behaves the same way on every platform.
        if len(text.encode("utf-8")) > 1024 * 1024:
            raise VyDrillError(
                "The clipboard text is too large to copy.",
                code="INPUT_INVALID_OPTION",
            )
        return {"ok": write_clipboard_text(text)}

    def _handle_library_remove(self, request: Request) -> dict[str, Any]:
        library_id = str(request.payload.get("library_id") or "")
        # Removing a library record never deletes the media file.
        self.app.library_repo.remove(library_id)
        return {"ok": True}

    def _handle_library_delete(self, request: Request) -> dict[str, Any]:
        """Remove a library entry, keeping the media file on disk.

        The downloaded video belongs to the user. Deleting the entry removes
        it from VyDrill — the index row and the output row that points at it
        — and leaves the file exactly where it is.

        ``delete_media`` is the explicit opt-in for removing the file too; the
        interface never sends it.
        """
        library_id = str(request.payload.get("library_id") or "")
        record = self.app.library_repo.find_by_library_id(library_id)
        if record is None:
            raise VyDrillError("That library item no longer exists.", code="INPUT_INVALID_OPTION")

        path = Path(record["path"])
        delete_media = bool(request.payload.get("delete_media", False))

        deleted = False
        error: str | None = None
        if delete_media:
            try:
                path.unlink()
                deleted = True
            except FileNotFoundError:
                # The file was already gone; the index entry is still stale and
                # should be removed.
                deleted = True
            except OSError as exc:
                error = str(exc)

        if error is None:
            output_id = record.get("output_file_id")
            if output_id:
                self.app.library_repo.remove_for_output(str(output_id))
                self.app.output_repo.delete(str(output_id))
            else:  # pragma: no cover - defensive
                self.app.library_repo.remove(library_id)

        return {
            "ok": error is None,
            "deleted": deleted,
            "path": str(path),
            "error": error,
        }

    def _handle_settings_get(self, request: Request) -> dict[str, Any]:
        stored = self.app.settings_repo.all()
        return {"settings": {**DEFAULT_SETTINGS, **stored, **self._default_folders()}}

    def _handle_settings_update(self, request: Request) -> dict[str, Any]:
        incoming = request.payload.get("settings") or {}
        rejected = [
            key
            for key in incoming
            if key not in SETTINGS_ALLOWLIST and key not in READ_ONLY_SETTINGS
        ]
        if rejected:
            raise VyDrillError(
                f"Unknown setting(s): {', '.join(sorted(rejected))}",
                code="INPUT_INVALID_OPTION",
            )

        # The engine's own conveniences are among the settings it presents.
        # A client that sends them back is not wrong — they are simply not
        # settings to store, so they are let go of quietly.
        writable = {
            key: value for key, value in incoming.items() if key in SETTINGS_ALLOWLIST
        }
        for key, value in writable.items():
            self.app.settings_repo.set(key, value)

        # Re-resolve binaries if the user changed an external path.
        if "user_ffmpeg_path" in incoming or "user_ffprobe_path" in incoming:
            self.app.binaries.user_ffmpeg = incoming.get("user_ffmpeg_path")
            self.app.binaries.user_ffprobe = incoming.get("user_ffprobe_path")
            self.app.binaries.invalidate()
            self.app.refresh_capabilities()

        if "user_javascript_path" in incoming:
            configured = incoming.get("user_javascript_path")
            javascript_path = (
                configured.strip()
                if isinstance(configured, str) and configured.strip()
                else None
            )
            self.app.user_javascript_path = javascript_path
            # The source adapters ask yt-dlp for the runtime on every
            # extraction.  Give them the new path immediately instead of
            # waiting for the application to be restarted.
            for adapter in self.app.registry.adapters:
                if hasattr(adapter, "js_runtime_path"):
                    adapter.js_runtime_path = javascript_path
            clear_js_runtime_cache()

        return {
            "settings": {
                **DEFAULT_SETTINGS,
                **self.app.settings_repo.all(),
                **self._default_folders(),
            }
        }

    @staticmethod
    def _default_folders() -> dict[str, Any]:
        """The folders the interface may offer as the obvious choice."""
        return {"default_output_dir": str(default_download_dir())}

    def _handle_profiles_list(self, request: Request) -> dict[str, Any]:
        return {"profiles": [p.to_dict() for p in all_profiles()]}

    # -- streaming -----------------------------------------------------------

    def _handle_stream_open(self, request: Request) -> dict[str, Any]:
        """Open a playback session for a source.

        The session is either streamed straight from the source or prepared in
        the cache first; the payload says which. A session may also be opened
        at a position, which is how the player keeps its place when the user
        changes the quality.

        The audio may be levelled and carried at a higher rate than the
        source offers. Both take a re-encode of the sound on the way past,
        so the session is written by FFmpeg rather than relayed. Music-only
        playback selects an audio-only source track and never opens a video
        stream.
        """
        url = str(request.payload.get("url") or "")
        format_id = request.payload.get("format_id")
        max_height = request.payload.get("max_height")
        raw_start = request.payload.get("start_seconds")
        try:
            start_seconds = float(raw_start) if raw_start is not None else None
        except (TypeError, ValueError):
            start_seconds = None
        audio_enhance = request.payload.get("audio_enhance")
        audio_bitrate = request.payload.get("audio_bitrate")
        raw_audio_only = request.payload.get("audio_only", False)
        if not isinstance(raw_audio_only, bool):
            raise VyDrillError(
                "audio_only must be true or false.",
                code="INPUT_INVALID_OPTION",
            )
        audio_only = raw_audio_only
        raw_legacy_playback = request.payload.get("legacy_playback", False)
        if not isinstance(raw_legacy_playback, bool):
            raise VyDrillError(
                "legacy_playback must be true or false.",
                code="INPUT_INVALID_OPTION",
            )
        session = self.app.stream.open(
            url,
            format_id=str(format_id) if format_id else None,
            max_height=int(max_height) if max_height else None,
            start_seconds=start_seconds,
            audio_enhance=str(audio_enhance) if audio_enhance else None,
            audio_bitrate=str(audio_bitrate) if audio_bitrate else None,
            audio_only=audio_only,
            legacy_playback=raw_legacy_playback,
        )
        return {"session": session}

    def _handle_stream_status(self, request: Request) -> dict[str, Any]:
        session_id = str(request.payload.get("session_id") or "")
        return {"session": self.app.stream.status(session_id)}

    def _handle_stream_close(self, request: Request) -> dict[str, Any]:
        session_id = str(request.payload.get("session_id") or "")
        result = self.app.stream.close(session_id)
        # A closed stream cannot still be playing.  Remove its real media
        # state and let any other playing session decide whether Android's
        # foreground service remains active.
        with self._media_lock:
            self._media_states.pop(session_id, None)
            self._media_titles.pop(session_id, None)
            self._sync_android_media_service_locked()
        return result

    def _handle_capabilities(self, request: Request) -> dict[str, Any]:
        if request.payload.get("refresh"):
            self.app.refresh_capabilities()
        catalogue = format_catalogue(self.app.capabilities)
        return {
            "capabilities": self.app.capabilities.to_dict(),
            **catalogue,
        }

    def _handle_diagnostics_health(self, request: Request) -> dict[str, Any]:
        # Diagnostics is an explicit request, so it reports a freshly probed
        # runtime rather than the short-lived copy used by status polling.
        clear_js_runtime_cache()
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
