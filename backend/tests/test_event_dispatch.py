"""Tests for the engine event dispatcher (architecture §12.3).

The desktop shell installs its event sink **after** the engine has been
composed — the bridge has to exist before it can receive anything — so the
engine services must resolve the sink when an event is emitted, never when
they are constructed.

These tests pin that behaviour: a sink installed after
:func:`build_application` must still receive every job event.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vydrill_engine.application.bootstrap import (
    EventDispatcher,
    build_application,
    set_event_sink,
)
from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import (
    JobConfig,
    MediaFormat,
    MediaInfo,
    MediaKind,
    MediaProbe,
    PlaylistInfo,
    ProcessingMode,
)
from vydrill_engine.source_adapters.base import AdapterCapabilities, SourceAdapter

VIDEO_URL = "https://example.test/watch/one"


class FakeAdapter(SourceAdapter):
    """An in-memory adapter that never touches the network."""

    capabilities = AdapterCapabilities(
        key="fake",
        display_name="Fake",
        hosts=["example.test"],
        supports_playlists=True,
    )

    def matches(self, url: str) -> bool:
        return "example.test" in url

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        return MediaInfo(
            source_key="one",
            url=url,
            title="Item one",
            adapter_key="fake",
            duration=10.0,
            formats=[
                MediaFormat(
                    format_id="v1",
                    kind=MediaKind.VIDEO_ONLY,
                    ext="mp4",
                    height=720,
                    vcodec="avc1",
                ),
                MediaFormat(
                    format_id="a1",
                    kind=MediaKind.AUDIO_ONLY,
                    ext="m4a",
                    abr=128,
                    acodec="mp4a",
                ),
            ],
        )

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        return PlaylistInfo(source_key="pl", title="Empty", url=url, adapter_key="fake", entries=[])


@pytest.fixture()
def fake_adapter(app):
    adapter = FakeAdapter()
    app.registry.register(adapter)
    return adapter


@pytest.fixture()
def patched_download(app, monkeypatch):
    """Stub out the network download and the probe of the produced file."""

    def fake_download(adapter, info, config, output_path, job, cancel_event):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-media-bytes")
        return path

    def fake_post_process(job, info, config, output_path, cancel_event, *, planned_path=None):
        return Path(output_path)

    def fake_verify(path, *, expect_video=True, expect_audio=True, expected_duration=None):
        target = Path(path)
        return MediaProbe(
            path=str(target),
            duration=10.0,
            size_bytes=target.stat().st_size,
            format_name="mp4",
            video_streams=[{"codec_name": "h264"}] if expect_video else [],
            audio_streams=[{"codec_name": "aac"}] if expect_audio else [],
        )

    monkeypatch.setattr(app.jobs, "_download", fake_download)
    monkeypatch.setattr(app.jobs, "_post_process", fake_post_process)
    monkeypatch.setattr(app.jobs.verifier, "verify", fake_verify)


def _config(output_dir: Path) -> JobConfig:
    return JobConfig(
        url=VIDEO_URL,
        output_dir=str(output_dir),
        container="mp4",
        processing_mode=ProcessingMode.MERGE,
        video_format_id="v1",
        audio_format_id="a1",
    )


def _recorder(
    received: list[tuple[str, str, dict[str, Any]]],
):
    """Build a sink that appends every event it receives."""

    def sink(job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        received.append((job_id, event_type, payload))

    return sink


def _type_recorder(received: list[str]):
    """Build a sink that records only the event types."""

    def sink(job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        received.append(event_type)

    return sink


# -- the dispatcher itself ----------------------------------------------------


def test_dispatcher_resolves_the_sink_late() -> None:
    """A sink installed after construction must still receive events."""
    dispatcher = EventDispatcher()
    received: list[tuple[str, str, dict[str, Any]]] = []

    # The dispatcher exists before the sink does — this is the exact order the
    # desktop shell uses.
    dispatcher.set_sink(_recorder(received))
    dispatcher.emit("job-1", "job.started", {"x": 1})

    assert received == [("job-1", "job.started", {"x": 1})]


def test_dispatcher_without_a_sink_drops_events_quietly() -> None:
    dispatcher = EventDispatcher()
    assert dispatcher.has_sink is False
    # Must not raise.
    dispatcher.emit("job-1", "job.started", {})


def test_dispatcher_sink_can_be_replaced_and_cleared() -> None:
    dispatcher = EventDispatcher()
    first: list[str] = []
    second: list[str] = []

    dispatcher.set_sink(_type_recorder(first))
    dispatcher.emit("job-1", "job.started", {})
    dispatcher.set_sink(_type_recorder(second))
    dispatcher.emit("job-1", "job.progress", {})
    dispatcher.set_sink(None)
    dispatcher.emit("job-1", "job.completed", {})

    assert first == ["job.started"]
    assert second == ["job.progress"]
    assert dispatcher.has_sink is False


# -- the wiring in the composed application -----------------------------------


def test_application_forwards_events_to_a_late_installed_sink(
    app, fake_adapter, patched_download, tmp_path
) -> None:
    """Regression: the sink is installed after the engine is composed.

    Before the dispatcher existed, ``build_application`` captured the sink
    while it was still ``None``, so no progress event ever reached the UI.
    """
    received: list[tuple[str, str, dict[str, Any]]] = []
    app.set_event_sink(_recorder(received))

    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    assert received, "no event reached the sink"
    assert all(job_id == job.id for job_id, _, _ in received)
    types = [event_type for _, event_type, _ in received]
    assert "job.created" in types
    assert "job.completed" in types


def test_module_level_set_event_sink_targets_the_latest_application(
    app, fake_adapter, patched_download, tmp_path
) -> None:
    """``set_event_sink`` stays usable for hosts that do not hold the app."""
    received: list[str] = []
    set_event_sink(_type_recorder(received))
    try:
        job = app.jobs.create_job(_config(tmp_path))
        app.jobs.execute(job.id, threading.Event())
    finally:
        set_event_sink(None)

    assert "job.created" in received
    assert "job.completed" in received


def test_worker_pool_events_reach_the_sink(app, fake_adapter, patched_download, tmp_path) -> None:
    """The worker pool publishes lifecycle events through the same sink."""
    received: list[str] = []
    app.set_event_sink(_type_recorder(received))

    job = app.jobs.create_job(_config(tmp_path))
    app.worker_pool.start()
    try:
        app.worker_pool.submit(job.id)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            stored = app.job_repo.get(job.id)
            if stored is not None and stored.state == JobState.COMPLETED:
                break
            time.sleep(0.02)
    finally:
        app.worker_pool.stop()

    assert "job.started" in received
    assert "job.completed" in received


def test_build_application_creates_an_independent_dispatcher(tmp_path: Path) -> None:
    """Two engines never share an event dispatcher."""
    first = build_application(
        data_root=str(tmp_path / "a"),
        config_root=str(tmp_path / "a"),
    )
    second = build_application(
        data_root=str(tmp_path / "b"),
        config_root=str(tmp_path / "b"),
    )
    try:
        assert first.events is not second.events
    finally:
        first.stop()
        second.stop()
