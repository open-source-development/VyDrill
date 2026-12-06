"""Tests for the engine's command surface.

The desktop bridge forwards every command to :meth:`IpcServer.handle_message`,
so these tests cover exactly what the interface can ask the engine to do:
clearing the history, converting a local file, reading the capability
catalogue and listing the available sources.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from typing import Any

import pytest

from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import JobConfig, ProcessingMode, SourceSearchResult
from vydrill_engine.ipc.server import IpcServer


@pytest.fixture()
def server(app) -> IpcServer:
    """An IPC server bound to the test application."""
    return IpcServer(app)


def call(server: IpcServer, command: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send one command and return the response envelope."""
    return server.handle_message(
        {
            "protocol_version": 1,
            "request_id": "test-1",
            "type": command,
            "payload": payload or {},
        }
    )


# -- the allowlist ----------------------------------------------------------


def test_an_unknown_command_is_refused(server: IpcServer) -> None:
    response = call(server, "definitely.not.a.command")
    assert response["ok"] is False
    assert response["error"]["code"] == "COMMAND_NOT_ALLOWED"


def test_a_malformed_request_is_refused(server: IpcServer) -> None:
    response = server.handle_message({"protocol_version": 99, "type": "ping"})
    assert response["ok"] is False
    assert response["error"]["code"] == "PROTOCOL_INVALID"


def test_a_ping_is_answered(server: IpcServer) -> None:
    response = call(server, "ping")
    assert response["ok"] is True
    assert response["payload"]["pong"] is True


# -- streaming ---------------------------------------------------------------


def test_native_fullscreen_is_available_only_on_android(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Desktop browsers keep their own Fullscreen API."""
    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "linux",
    )

    response = call(server, "platform.native_fullscreen", {"active": True})

    assert response["ok"] is True
    assert response["payload"] == {
        "ok": True,
        "supported": False,
        "active": False,
    }


def test_native_fullscreen_reaches_the_android_shell(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android owns the system bars and reports their resulting state."""
    requested: list[bool] = []

    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "android",
    )
    monkeypatch.setattr(
        "vydrill_engine.platform.android.set_fullscreen",
        lambda active: requested.append(active)
        or {"ok": True, "supported": True, "active": active},
    )

    response = call(server, "platform.native_fullscreen", {"active": True})

    assert response["ok"] is True
    assert response["payload"]["active"] is True
    assert requested == [True]


def test_native_fullscreen_refuses_a_text_boolean(
    server: IpcServer,
) -> None:
    response = call(server, "platform.native_fullscreen", {"active": "false"})

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_android_native_failures_keep_their_structured_error(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A native Android error must reach the interface with every field."""
    from vydrill_engine.platform.android import AndroidNativeError

    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "android",
    )

    def fail(_active: bool):
        raise AndroidNativeError(
            "Android refused to publish the foreground service.",
            code="ANDROID_FOREGROUND_SERVICE_PUBLISH_FAILED",
            retryable=True,
            status=503,
            details={"service": "playback"},
        )

    monkeypatch.setattr("vydrill_engine.platform.android.set_fullscreen", fail)

    response = call(server, "platform.native_fullscreen", {"active": True})

    assert response["ok"] is False
    assert response["error"] == {
        "code": "ANDROID_FOREGROUND_SERVICE_PUBLISH_FAILED",
        "message": "Android refused to publish the foreground service.",
        "retryable": True,
        "details": {"service": "playback"},
        "status": 503,
        "correlation_id": "test-1",
    }


def test_android_playback_service_follows_the_real_media_state(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The foreground service follows the media element, not session count."""
    states: list[bool] = []

    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "android",
    )
    monkeypatch.setattr(
        "vydrill_engine.platform.android.set_playback_active",
        lambda active, **_kwargs: states.append(active) or True,
    )
    monkeypatch.setattr(
        app.stream,
        "close",
        lambda session_id: {"ok": True, "session_id": session_id},
    )

    response = call(
        server,
        "platform.media_state",
        {"session_id": "session-1", "state": "playing"},
    )
    assert response["ok"] is True
    assert states == [True]

    # A second playing session keeps the service alive when the first one is
    # closed.
    response = call(
        server,
        "platform.media_state",
        {"session_id": "session-2", "state": "playing"},
    )
    assert response["ok"] is True
    response = call(server, "stream.close", {"session_id": "session-1"})
    assert response["ok"] is True
    assert states[-1] is True

    response = call(server, "stream.close", {"session_id": "session-2"})
    assert response["ok"] is True
    assert states[-1] is False


def test_android_media_service_receives_the_session_and_explicit_title(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new untitled item must not inherit the previous notification title."""
    publications: list[dict[str, Any]] = []

    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "android",
    )
    monkeypatch.setattr(
        "vydrill_engine.platform.android.set_playback_active",
        lambda active, **kwargs: publications.append({"active": active, **kwargs}) or True,
    )

    response = call(
        server,
        "platform.media_state",
        {
            "session_id": "session-new",
            "state": "playing",
            "title": "",
        },
    )

    assert response["ok"] is True
    assert publications[-1] == {
        "active": True,
        "playing": True,
        "title": "",
        "session_id": "session-new",
        "position": None,
    }


def test_android_media_service_receives_the_reported_position(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The media position travels with the state.

    Android's media surfaces run their own clock from the reported position,
    so the notification and the lock screen show the time of the media that
    is actually playing instead of a counter stuck at the beginning.
    """
    publications: list[dict[str, Any]] = []

    monkeypatch.setattr(
        "vydrill_engine.platform.paths.detect_platform",
        lambda: "android",
    )
    monkeypatch.setattr(
        "vydrill_engine.platform.android.set_playback_active",
        lambda active, **kwargs: publications.append({"active": active, **kwargs}) or True,
    )

    response = call(
        server,
        "platform.media_state",
        {
            "session_id": "session-playing",
            "state": "playing",
            "title": "A song",
            "position_seconds": 12.5,
        },
    )

    assert response["ok"] is True
    assert publications[-1] == {
        "active": True,
        "playing": True,
        "title": "A song",
        "session_id": "session-playing",
        "position": 12.5,
    }

    # A position that is not a usable number is dropped rather than
    # forwarded as garbage. And a paused state publishes no position at
    # all — nothing is playing — so the service keeps the frozen clock it
    # already holds from the last playing report.
    call(
        server,
        "platform.media_state",
        {
            "session_id": "session-playing",
            "state": "paused",
            "title": "A song",
            "position_seconds": "not-a-number",
        },
    )
    assert publications[-1]["active"] is False
    assert publications[-1]["playing"] is False
    assert publications[-1]["position"] is None


def test_music_only_playback_reaches_the_stream_service(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The command carries the mode as a real boolean."""
    captured: dict[str, Any] = {}

    def open_stream(url: str, **kwargs: Any) -> dict[str, Any]:
        captured["url"] = url
        captured.update(kwargs)
        return {"session_id": "session-1"}

    monkeypatch.setattr(app.stream, "open", open_stream)

    response = call(
        server,
        "stream.open",
        {"url": "https://example.test/watch", "audio_only": True},
    )

    assert response["ok"] is True
    assert captured["audio_only"] is True


def test_legacy_playback_reaches_the_stream_service(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The compatibility request is carried as a real boolean."""
    captured: dict[str, Any] = {}

    def open_stream(url: str, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"session_id": "session-1"}

    monkeypatch.setattr(app.stream, "open", open_stream)
    response = call(
        server,
        "stream.open",
        {"url": "https://example.test/watch", "legacy_playback": True},
    )

    assert response["ok"] is True
    assert captured["legacy_playback"] is True


def test_legacy_playback_refuses_a_text_boolean(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The string ``"false`` must never select the compatibility path."""
    monkeypatch.setattr(
        app.stream,
        "open",
        lambda _url, **_kwargs: {"session_id": "session-1"},
    )
    response = call(
        server,
        "stream.open",
        {"url": "https://example.test/watch", "legacy_playback": "false"},
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_music_only_playback_refuses_a_text_boolean(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The string ``"false"`` must never be read as true."""
    monkeypatch.setattr(
        app.stream,
        "open",
        lambda _url, **_kwargs: {"session_id": "session-1"},
    )

    response = call(
        server,
        "stream.open",
        {"url": "https://example.test/watch", "audio_only": "false"},
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


# -- sources ----------------------------------------------------------------


def test_the_universal_adapter_is_offered(server: IpcServer) -> None:
    """Any site yt-dlp supports must be reachable, not only YouTube."""
    response = call(server, "source.list")
    assert response["ok"] is True
    keys = [adapter["key"] for adapter in response["payload"]["adapters"]]
    assert "youtube" in keys
    assert "generic" in keys
    # The site-specific adapter must be offered first.
    assert keys.index("youtube") < keys.index("generic")


def test_source_search_returns_normalized_results(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def search(query: str, *, limit: int) -> list[SourceSearchResult]:
        captured["query"] = query
        captured["limit"] = limit
        return [
            SourceSearchResult(
                source_key="abc123",
                title="A result",
                url="https://www.youtube.com/watch?v=abc123",
                adapter_key="youtube",
                creator="A channel",
                duration=120,
            )
        ]

    monkeypatch.setattr(app.discovery, "search", search)

    response = call(
        server,
        "source.search",
        {"query": "lofi beats", "limit": 5},
    )

    assert response["ok"] is True
    assert captured == {"query": "lofi beats", "limit": 5}
    result = response["payload"]["results"][0]
    assert result["source_key"] == "abc123"
    assert result["title"] == "A result"
    assert result["url"] == "https://www.youtube.com/watch?v=abc123"
    assert result["adapter_key"] == "youtube"


def test_source_search_defaults_to_ten_results(
    server: IpcServer,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def search(query: str, *, limit: int) -> list[SourceSearchResult]:
        captured["limit"] = limit
        return []

    monkeypatch.setattr(app.discovery, "search", search)

    response = call(server, "source.search", {"query": "lofi beats"})

    assert response["ok"] is True
    assert response["payload"]["results"] == []
    assert captured["limit"] == 10


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 501},
        {"query": "lofi beats", "limit": 0},
        {"query": "lofi beats", "limit": 51},
        {"query": "lofi beats", "limit": "10"},
        {"query": "lofi beats", "limit": True},
    ],
)
def test_source_search_refuses_invalid_payloads(
    server: IpcServer,
    payload: dict[str, Any],
) -> None:
    response = call(server, "source.search", payload)

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_the_capability_catalogue_lists_real_containers(server: IpcServer) -> None:
    response = call(server, "capabilities.get")
    assert response["ok"] is True
    payload = response["payload"]
    assert "capabilities" in payload
    assert "video_containers" in payload
    assert "video_codecs" in payload
    assert "audio_codecs" in payload
    assert isinstance(payload["audio_formats"], dict)


def test_an_unknown_setting_is_refused(server: IpcServer) -> None:
    response = call(server, "settings.update", {"settings": {"not_a_setting": 1}})
    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_a_setting_can_be_stored_and_read_back(server: IpcServer) -> None:
    response = call(server, "settings.update", {"settings": {"download_concurrency": 4}})
    assert response["ok"] is True
    assert response["payload"]["settings"]["download_concurrency"] == 4

    response = call(server, "settings.get")
    assert response["payload"]["settings"]["download_concurrency"] == 4


def test_a_new_javascript_runtime_path_is_used_without_a_restart(
    server: IpcServer,
) -> None:
    """Settings changes must reach the health check and the source adapters."""
    response = call(
        server,
        "settings.update",
        {"settings": {"user_javascript_path": "/opt/runtime/quickjs"}},
    )

    assert response["ok"] is True
    assert server.app.user_javascript_path == "/opt/runtime/quickjs"


def test_the_settings_the_engine_presents_may_be_sent_back(server: IpcServer) -> None:
    """A client that sends the settings back must not be told it is wrong.

    The engine puts conveniences of its own among the settings — the
    folder the operating system keeps its downloads in, for one — so that
    the interface can show them. Those are not settings to change, and they
    are let go of quietly when they come back. The real setting — where the
    downloads are written — is stored as usual.
    """
    presented = call(server, "settings.get")["payload"]["settings"]
    assert "default_output_dir" in presented

    response = call(
        server,
        "settings.update",
        {
            "settings": {
                **presented,
                "output_dir": "/tmp/vydrill-somewhere",
                "legal_terms_accepted": True,
                "legal_terms_version": "1.0",
            }
        },
    )
    assert response["ok"] is True

    stored = call(server, "settings.get")["payload"]["settings"]
    assert stored["output_dir"] == "/tmp/vydrill-somewhere"
    assert stored["legal_terms_accepted"] is True
    assert stored["legal_terms_version"] == "1.0"
    # The convenience is still the operating system's own folder, and not
    # something the client was able to change.
    assert stored["default_output_dir"] == presented["default_output_dir"]


# -- the clipboard -----------------------------------------------------------


def test_the_clipboard_can_be_read(server: IpcServer) -> None:
    """The web view has no context menu, so the interface asks the engine."""
    response = call(server, "clipboard.read_text")
    assert response["ok"] is True
    payload = response["payload"]
    assert "ok" in payload
    assert "text" in payload
    assert isinstance(payload["text"], str)


def test_the_clipboard_read_never_fails_the_request(server: IpcServer) -> None:
    """A clipboard the machine will not give is an empty answer, not an error."""
    response = call(server, "clipboard.read_text")
    assert response["ok"] is True
    assert response["payload"]["ok"] in {True, False}


def test_the_clipboard_can_be_written(
    server: IpcServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Copy uses the operating system's native clipboard through the engine."""
    copied: list[str] = []

    monkeypatch.setattr(
        "vydrill_engine.ipc.server.write_clipboard_text",
        lambda text: copied.append(text) or True,
    )

    response = call(server, "clipboard.write_text", {"text": "https://example.test/video"})

    assert response["ok"] is True
    assert response["payload"]["ok"] is True
    assert copied == ["https://example.test/video"]


def test_a_failed_clipboard_write_is_reported(server: IpcServer, monkeypatch) -> None:
    monkeypatch.setattr(
        "vydrill_engine.ipc.server.write_clipboard_text",
        lambda _text: False,
    )

    response = call(server, "clipboard.write_text", {"text": "hello"})

    assert response["ok"] is True
    assert response["payload"]["ok"] is False


@pytest.mark.parametrize("text", [None, 42, True, [], {}])
def test_the_clipboard_write_refuses_non_text(
    server: IpcServer,
    text: object,
) -> None:
    response = call(server, "clipboard.write_text", {"text": text})

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_the_clipboard_write_refuses_an_oversized_value(server: IpcServer) -> None:
    response = call(server, "clipboard.write_text", {"text": "x" * (1024 * 1024 + 1)})

    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


# -- the history ------------------------------------------------------------


def _make_job(app, state: JobState, *, parent_job_id: str | None = None) -> str:
    from vydrill_engine.domain.models import Job

    job = Job(
        state=state,
        parent_job_id=parent_job_id,
        title=f"job-{state.value}",
        config=JobConfig(url="https://example.test/x", output_dir="/tmp"),
    )
    app.job_repo.create(job)
    return job.id


def test_clearing_the_history_removes_finished_jobs(server: IpcServer, app) -> None:
    finished = _make_job(app, JobState.COMPLETED)
    active = _make_job(app, JobState.DOWNLOADING)

    response = call(server, "history.clear")
    assert response["ok"] is True
    assert response["payload"]["removed"] >= 1

    assert app.job_repo.get(finished) is None
    assert app.job_repo.get(active) is not None


def test_clearing_the_history_keeps_the_parents_of_active_children(
    server: IpcServer, app
) -> None:
    parent = _make_job(app, JobState.DOWNLOADING)
    child = _make_job(app, JobState.QUEUED, parent_job_id=parent)

    call(server, "history.clear")

    # Deleting the parent would cascade to the running child.
    assert app.job_repo.get(parent) is not None
    assert app.job_repo.get(child) is not None


def test_clearing_the_history_removes_finished_playlist_items(
    server: IpcServer, app
) -> None:
    parent = _make_job(app, JobState.DOWNLOADING)
    child = _make_job(app, JobState.COMPLETED, parent_job_id=parent)

    response = call(server, "history.clear")

    assert response["payload"]["removed"] == 1
    assert app.job_repo.get(child) is None
    assert app.job_repo.get(parent) is not None


def test_clearing_the_history_never_deletes_media_files(server: IpcServer, app, tmp_path) -> None:
    media = tmp_path / "keep-me.mp4"
    media.write_bytes(b"not really a video")

    _make_job(app, JobState.COMPLETED)
    call(server, "history.clear")

    assert media.exists(), "clearing the history must never delete media"


# -- converting a local file ------------------------------------------------


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/FFprobe are not installed",
)
def test_a_local_file_can_be_converted(server: IpcServer, app, tmp_path) -> None:
    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    response = call(
        server,
        "media.convert",
        {
            "path": str(source),
            "title": "converted",
            "config": {
                "url": "",
                "output_dir": str(output_dir),
                "filename_template": "{title}.{ext}",
                "container": "mkv",
                "processing_mode": ProcessingMode.REMUX.value,
            },
        },
    )

    assert response["ok"] is True
    job_id = response["payload"]["job_id"]

    # The job is queued; run it the way the worker pool would.
    app.jobs.execute(job_id, threading.Event())

    stored = app.job_repo.get(job_id)
    assert stored.state == JobState.COMPLETED
    assert source.exists(), "the original file must survive the conversion"

    produced = list(output_dir.glob("*.mkv"))
    assert produced, "the converted file must be written to the output folder"


def test_converting_a_missing_file_is_refused(server: IpcServer, tmp_path) -> None:
    response = call(
        server,
        "media.convert",
        {
            "path": str(tmp_path / "missing.mp4"),
            "config": {
                "url": "",
                "output_dir": str(tmp_path),
                "filename_template": "{title}.{ext}",
            },
        },
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OUTPUT_PATH"


def test_an_unknown_configuration_field_is_refused(server: IpcServer, tmp_path) -> None:
    """A typo in an option must not look like a successful request."""
    response = call(
        server,
        "media.convert",
        {
            "path": str(tmp_path / "whatever.mp4"),
            "config": {
                "url": "",
                "output_dir": str(tmp_path),
                "filename_template": "{title}.{ext}",
                "video_formta": "720",
            },
        },
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


# -- the library ------------------------------------------------------------


def test_the_library_can_be_searched(server: IpcServer) -> None:
    response = call(server, "library.search", {"query": ""})
    assert response["ok"] is True
    assert isinstance(response["payload"]["items"], list)


def test_deleting_a_library_entry_keeps_the_file(
    server: IpcServer, app, fake_adapter, patched_download, tmp_path
) -> None:
    """The downloaded video belongs to the user: it stays on the disk."""
    job = app.jobs.create_job(
        JobConfig(url="https://example.test/one", output_dir=str(tmp_path))
    )
    app.jobs.execute(job.id, threading.Event())

    produced = list(tmp_path.glob("*.mp4"))
    assert produced, "the job should have produced a file"

    items = app.library_repo.search("")
    assert items, "the output should have been indexed"

    response = call(server, "library.delete", {"library_id": items[0]["id"]})

    assert response["ok"] is True
    assert response["payload"]["deleted"] is False, "the file must not be deleted"
    assert produced[0].exists(), "the downloaded file was deleted"
    assert app.library_repo.search("") == []


def test_deleting_a_job_keeps_the_downloaded_media(
    server: IpcServer, app, fake_adapter, patched_download, tmp_path
) -> None:
    """Deleting a job takes it out of VyDrill, not off the disk."""
    job = app.jobs.create_job(
        JobConfig(url="https://example.test/one", output_dir=str(tmp_path))
    )
    app.jobs.execute(job.id, threading.Event())

    produced = list(tmp_path.glob("*.mp4"))
    assert produced

    response = call(server, "job.delete", {"job_id": job.id})

    assert response["ok"] is True
    assert response["payload"]["deleted_files"] == []
    assert produced[0].exists(), "the downloaded file was deleted"
    assert app.job_repo.get(job.id) is None
