"""Job service orchestration tests.

These cover the state machine contract from architecture §4.1 and the playlist
ownership rule: a playlist parent drives its children, so an item is never
downloaded twice.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import (
    JobConfig,
    MediaFormat,
    MediaInfo,
    MediaKind,
    MediaProbe,
    PlaylistEntry,
    PlaylistInfo,
    ProcessingMode,
)
from vydrill_engine.source_adapters.base import AdapterCapabilities, SourceAdapter

VIDEO_URL = "https://example.test/watch/one"
PLAYLIST_URL = "https://example.test/playlist/two"


class FakeAdapter(SourceAdapter):
    """An in-memory adapter that never touches the network."""

    capabilities = AdapterCapabilities(
        key="fake",
        display_name="Fake",
        hosts=["example.test"],
        supports_playlists=True,
    )

    def __init__(self) -> None:
        self.discover_calls: list[str] = []

    def matches(self, url: str) -> bool:
        return "example.test" in url

    def _info(self, url: str, title: str) -> MediaInfo:
        return MediaInfo(
            source_key=url.rsplit("/", 1)[-1],
            url=url,
            title=title,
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

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        self.discover_calls.append(url)
        slug = url.rsplit("/", 1)[-1]
        # "item-2" -> "Item 2" so the title matches the playlist entry.
        title = "Item " + slug.rsplit("-", 1)[-1] if slug.startswith("item-") else f"Item {slug}"
        return self._info(url, title)

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        return PlaylistInfo(
            source_key="pl1",
            title="My Playlist",
            url=url,
            adapter_key="fake",
            entries=[
                PlaylistEntry(
                    source_key=f"item-{index}",
                    ordinal=index - 1,
                    title=f"Item {index}",
                    url=f"https://example.test/watch/item-{index}",
                )
                for index in range(1, 4)
            ],
        )


@pytest.fixture()
def fake_adapter(app):
    """Replace the registered YouTube adapter with an offline fake."""
    adapter = FakeAdapter()
    app.registry.register(adapter)
    return adapter


@pytest.fixture()
def patched_download(app, monkeypatch):
    """Stub out the network download and the probe of the produced file."""
    calls: list[str] = []

    def fake_download(adapter, info, config, output_path, job, cancel_event):
        calls.append(job.id)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-media-bytes")
        return path

    def fake_post_process(job, info, config, output_path, cancel_event):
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
    return calls


def _config(output_dir: Path, url: str = VIDEO_URL, **kwargs: Any) -> JobConfig:
    return JobConfig(
        url=url,
        output_dir=str(output_dir),
        container="mp4",
        processing_mode=ProcessingMode.MERGE,
        video_format_id="v1",
        audio_format_id="a1",
        **kwargs,
    )


def _states(app, job_id: str) -> list[str]:
    """Return the ordered state sequence recorded for a job."""
    states: list[str] = []
    for event in app.job_repo.events(job_id):
        if event.get("event_type") == "job.state_changed":
            states.append(event["payload"]["state"])
    return states


# -- single item ------------------------------------------------------------


def test_single_job_reaches_completed(app, fake_adapter, patched_download, tmp_path):
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.COMPLETED
    assert patched_download == [job.id]
    assert app.output_repo.list_for_job(job.id)
    assert app.library_repo.search("Item")


def test_single_job_never_transitions_downloading_to_downloading(
    app, fake_adapter, patched_download, tmp_path
):
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    states = _states(app, job.id)
    assert states == ["DOWNLOADING", "VERIFYING", "COMPLETED"]
    # A repeated state would have been rejected by the state machine.
    assert len(states) == len(set(states))


def test_failed_download_moves_job_to_failed(app, fake_adapter, monkeypatch, tmp_path):
    def boom(adapter, info, config, output_path, job, cancel_event):
        raise RuntimeError("network is down")

    monkeypatch.setattr(app.jobs, "_download", boom)
    job = app.jobs.create_job(_config(tmp_path))

    with pytest.raises(Exception):
        app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.FAILED
    assert stored.error_code == "INTERNAL_ERROR"


# -- playlists --------------------------------------------------------------


def test_playlist_parent_completes_via_verifying(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())

    stored = app.job_repo.get(parent.id)
    assert stored.state == JobState.COMPLETED

    states = _states(app, parent.id)
    assert states == ["DOWNLOADING", "VERIFYING", "COMPLETED"]

    for child in children:
        assert app.job_repo.get(child.id).state == JobState.COMPLETED


def test_playlist_downloads_each_item_exactly_once(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())

    child_ids = [child.id for child in children]
    assert sorted(patched_download) == sorted(child_ids)
    assert len(patched_download) == len(set(patched_download))


def test_playlist_retry_skips_items_that_already_completed(
    app, fake_adapter, patched_download, tmp_path
):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())
    first_round = list(patched_download)

    # Force a failure, then retry the parent.
    app.job_repo.update_state(parent.id, JobState.FAILED)
    parent = app.jobs.retry(parent.id)
    app.jobs.execute(parent.id, threading.Event())

    second_round = patched_download[len(first_round) :]
    # Every child already completed, so a retry must not download anything.
    assert second_round == []
    assert app.job_repo.get(parent.id).state == JobState.COMPLETED


def test_playlist_parent_failure_when_a_child_fails(app, fake_adapter, monkeypatch, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, _ = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])

    def boom(adapter, info, config, output_path, job, cancel_event):
        raise RuntimeError("network is down")

    monkeypatch.setattr(app.jobs, "_download", boom)
    app.jobs.execute(parent.id, threading.Event())

    stored = app.job_repo.get(parent.id)
    assert stored.state == JobState.FAILED
    assert stored.error_code == "SOURCE_PARTIAL_FAILURE"


def test_playlist_uses_index_in_filename(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    config = _config(tmp_path, PLAYLIST_URL, filename_template="{index:02d} - {title}.{ext}")
    parent, children = app.jobs.create_playlist_jobs(playlist, config, [])
    app.jobs.execute(parent.id, threading.Event())

    produced = sorted(p.name for p in tmp_path.glob("*.mp4"))
    assert produced == ["01 - Item 1.mp4", "02 - Item 2.mp4", "03 - Item 3.mp4"]
