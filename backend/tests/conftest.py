"""Shared pytest fixtures."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from _support import DownloadRecorder

from vydrill_engine.application.bootstrap import build_application
from vydrill_engine.domain.models import (
    MediaFormat,
    MediaInfo,
    MediaKind,
    MediaProbe,
    PlaylistEntry,
    PlaylistInfo,
)
from vydrill_engine.persistence.db import Database
from vydrill_engine.source_adapters.base import AdapterCapabilities, SourceAdapter


@pytest.fixture()
def temp_data_root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    return root


@pytest.fixture()
def database(tmp_path: Path) -> Database:
    db = Database(tmp_path / "test.db")
    yield db
    db.close()


@pytest.fixture()
def app(temp_data_root: Path):
    """A fully wired engine application with an isolated data directory."""
    application = build_application(
        data_root=str(temp_data_root),
        config_root=str(temp_data_root),
    )
    yield application
    application.stop()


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
    calls = DownloadRecorder()

    def fake_download(adapter, info, config, output_path, job, cancel_event):
        calls.append(job.id)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-media-bytes")
        return path

    def fake_post_process(job, info, config, output_path, cancel_event, *, planned_path=None):
        return Path(output_path)

    def fake_verify(
        path,
        *,
        expect_video=True,
        expect_audio=True,
        expect_media=True,
        expected_duration=None,
    ):
        calls.verify_calls.append(
            {
                "path": str(path),
                "expect_video": expect_video,
                "expect_audio": expect_audio,
                "expect_media": expect_media,
            }
        )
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


@pytest.fixture()
def ffmpeg_available() -> bool:
    from vydrill_engine.platform.binaries import BinaryManager

    manager = BinaryManager()
    return manager.status("ffmpeg").found and manager.status("ffprobe").found


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests away from the developer's real VyDrill data directory."""
    monkeypatch.setenv("VYDRILL_PORTABLE", "")
    monkeypatch.delenv("VYDRILL_FFMPEG_DIR", raising=False)
    monkeypatch.delenv("VYDRILL_ANDROID_FFMPEG_PATH", raising=False)
    monkeypatch.delenv("VYDRILL_ANDROID_FFPROBE_PATH", raising=False)
    monkeypatch.delenv("VYDRILL_ANDROID_JS_RUNTIME_PATH", raising=False)
    monkeypatch.delenv("VYDRILL_ANDROID_NATIVE_LIBRARY_DIR", raising=False)
