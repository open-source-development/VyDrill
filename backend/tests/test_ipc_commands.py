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
from vydrill_engine.domain.models import JobConfig, ProcessingMode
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
