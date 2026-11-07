"""Tests for the universal (any-site) source adapter.

The universal adapter is what turns VyDrill from a YouTube downloader into a
general media acquisition tool. These tests never touch the network: yt-dlp is
replaced with a stub that returns a canned extraction, so the routing, the
translation and the format selection are all covered deterministically.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from yt_dlp.utils import DownloadError

from vydrill_engine.domain.errors import SourceError
from vydrill_engine.source_adapters import ytdlp as ytdlp_module
from vydrill_engine.source_adapters.generic import GenericAdapter
from vydrill_engine.source_adapters.registry import SourceRegistry
from vydrill_engine.source_adapters.youtube import YouTubeAdapter

#: A canned yt-dlp extraction of a single item.
SINGLE_ITEM: dict[str, Any] = {
    "id": "clip-42",
    "title": "A clip from somewhere",
    "webpage_url": "https://videos.example.test/watch/clip-42",
    "extractor_key": "Example",
    "duration": 42.0,
    "uploader": "Someone",
    "formats": [
        {
            "format_id": "137",
            "ext": "mp4",
            "vcodec": "avc1.640028",
            "acodec": "none",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "filesize": 1024,
        },
        {
            "format_id": "140",
            "ext": "m4a",
            "vcodec": "none",
            "acodec": "mp4a.40.2",
            "abr": 128,
            "filesize": 512,
        },
    ],
}

#: A canned yt-dlp extraction of a collection.
PLAYLIST: dict[str, Any] = {
    "_type": "playlist",
    "id": "set-1",
    "title": "A collection",
    "webpage_url": "https://videos.example.test/playlist/set-1",
    "extractor_key": "Example",
    "entries": [
        {
            "id": "clip-1",
            "title": "First clip",
            "url": "https://videos.example.test/watch/clip-1",
        },
        {
            "id": "clip-2",
            "title": "Second clip",
            "url": "https://videos.example.test/watch/clip-2",
        },
    ],
}


class FakeYoutubeDL:
    """A stand-in for ``yt_dlp.YoutubeDL`` that records its options."""

    #: The extraction the next call returns.
    result: ClassVar[dict[str, Any]] = SINGLE_ITEM
    #: The options of every constructed instance.
    calls: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params
        FakeYoutubeDL.calls.append(params)

    def __enter__(self) -> FakeYoutubeDL:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        return FakeYoutubeDL.result


@pytest.fixture()
def fake_yt_dlp(monkeypatch):
    """Replace yt-dlp with the stub above."""
    FakeYoutubeDL.result = SINGLE_ITEM
    FakeYoutubeDL.calls = []
    monkeypatch.setattr(ytdlp_module, "yt_dlp", _fake_module(FakeYoutubeDL))
    return FakeYoutubeDL


def _fake_module(youtube_dl: type) -> Any:
    """Build a stand-in for the ``yt_dlp`` module."""
    return SimpleNamespace(YoutubeDL=youtube_dl)


# -- matching ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://videos.example.test/watch/1",
        "http://another.example.org/video/2",
        "https://www.youtube.com/watch?v=abc",
        "https://soundcloud.com/artist/track",
    ],
)
def test_the_adapter_claims_public_web_urls(url: str) -> None:
    assert GenericAdapter().matches(url)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.test/file",
        "magnet:?xt=urn:btih:1234",
        "not a url",
        "",
    ],
)
def test_the_adapter_refuses_anything_that_is_not_a_web_url(url: str) -> None:
    assert not GenericAdapter().matches(url)


def test_the_adapter_reports_its_capabilities() -> None:
    capabilities = GenericAdapter().capabilities
    assert capabilities.key == "generic"
    assert capabilities.supports_playlists is True
    assert capabilities.priority < 0, "the universal adapter is the fallback"


# -- routing ----------------------------------------------------------------


def test_a_site_specific_adapter_wins_over_the_universal_one() -> None:
    registry = SourceRegistry([GenericAdapter(), YouTubeAdapter()])
    assert registry.resolve("https://www.youtube.com/watch?v=abc").capabilities.key == "youtube"
    assert registry.resolve("https://videos.example.test/x").capabilities.key == "generic"


def test_the_registry_is_ordered_by_priority() -> None:
    registry = SourceRegistry([GenericAdapter(), YouTubeAdapter()])
    keys = [adapter.capabilities.key for adapter in registry.adapters]
    assert keys == ["youtube", "generic"]


def test_a_disabled_adapter_is_not_used() -> None:
    registry = SourceRegistry([GenericAdapter(), YouTubeAdapter()])
    registry.set_enabled("youtube", False)
    assert registry.resolve("https://www.youtube.com/watch?v=abc").capabilities.key == "generic"


def test_an_unsupported_url_is_refused() -> None:
    from vydrill_engine.domain.errors import SourceNotSupportedError

    registry = SourceRegistry([YouTubeAdapter()])
    with pytest.raises(SourceNotSupportedError):
        registry.resolve("magnet:?xt=urn:btih:1234")


# -- discovery --------------------------------------------------------------


def test_an_item_is_translated_into_the_domain_model(fake_yt_dlp) -> None:
    adapter = GenericAdapter()
    info = adapter.discover_any("https://videos.example.test/watch/clip-42")

    assert info.title == "A clip from somewhere"
    assert info.creator == "Someone"
    assert info.adapter_key == "generic"
    assert len(info.formats) == 2
    video = next(f for f in info.formats if f.format_id == "137")
    assert video.height == 1080
    assert video.kind.value == "VIDEO_ONLY"
    audio = next(f for f in info.formats if f.format_id == "140")
    assert audio.kind.value == "AUDIO_ONLY"
    assert audio.abr == 128


def test_a_playlist_is_translated_into_ordered_entries(fake_yt_dlp) -> None:
    fake_yt_dlp.result = PLAYLIST
    adapter = GenericAdapter()
    result = adapter.discover_any("https://videos.example.test/playlist/set-1")

    assert result.title == "A collection"
    assert [entry.title for entry in result.entries] == ["First clip", "Second clip"]
    assert [entry.ordinal for entry in result.entries] == [0, 1]


def test_the_extraction_asks_for_playlists(fake_yt_dlp) -> None:
    """A generic URL carries no playlist marker, so the adapter must ask."""
    GenericAdapter().discover_any("https://videos.example.test/watch/clip-42")
    options = fake_yt_dlp.calls[-1]
    assert options["noplaylist"] is False
    assert options["quiet"] is True


def test_the_javascript_runtime_is_handed_to_ytdlp(fake_yt_dlp, tmp_path) -> None:
    """Sites that challenge the client need yt-dlp to know the runtime."""
    runtime = tmp_path / "node"
    runtime.write_text("#!/bin/sh\necho 'v24.2.0'\n", encoding="utf-8")
    runtime.chmod(runtime.stat().st_mode | 0o111)

    adapter = GenericAdapter(js_runtime_path=str(runtime))
    adapter.discover_any("https://videos.example.test/watch/clip-42")

    options = fake_yt_dlp.calls[-1]
    assert options["js_runtimes"] == {"node": {"path": str(runtime)}}


def test_no_javascript_runtime_is_declared_when_none_is_available(
    fake_yt_dlp, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    GenericAdapter().discover_any("https://videos.example.test/watch/clip-42")

    assert "js_runtimes" not in fake_yt_dlp.calls[-1]


def test_an_extraction_failure_becomes_a_typed_error(monkeypatch) -> None:
    class Failing(FakeYoutubeDL):
        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            raise DownloadError("ERROR: Video unavailable")

    monkeypatch.setattr(ytdlp_module, "yt_dlp", _fake_module(Failing))
    with pytest.raises(SourceError) as error:
        GenericAdapter().discover_any("https://videos.example.test/watch/gone")
    assert error.value.code in {"SOURCE_UNAVAILABLE", "SOURCE_EXTRACTION_FAILED"}


def test_a_drm_failure_is_reported_as_a_permission_error(monkeypatch) -> None:
    class Failing(FakeYoutubeDL):
        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            raise DownloadError("ERROR: This video is DRM protected")

    monkeypatch.setattr(ytdlp_module, "yt_dlp", _fake_module(Failing))
    with pytest.raises(SourceError) as error:
        GenericAdapter().discover_any("https://videos.example.test/watch/drm")
    assert error.value.code == "SOURCE_DRM_PROTECTED"


# -- format selection -------------------------------------------------------


def test_a_custom_selector_wins() -> None:
    from vydrill_engine.domain.models import JobConfig

    config = JobConfig(
        url="https://videos.example.test/x",
        output_dir="/tmp",
        custom_format="bestvideo[height<=720]+bestaudio",
    )
    assert (
        GenericAdapter().build_format_selector(config)
        == "bestvideo[height<=720]+bestaudio"
    )


def test_two_selected_streams_are_merged() -> None:
    from vydrill_engine.domain.models import JobConfig

    config = JobConfig(
        url="https://videos.example.test/x",
        output_dir="/tmp",
        video_format_id="137",
        audio_format_id="140",
    )
    assert GenericAdapter().build_format_selector(config) == "137+140"


def test_an_audio_only_request_asks_for_the_best_audio() -> None:
    from vydrill_engine.domain.models import JobConfig, ProcessingMode

    config = JobConfig(
        url="https://videos.example.test/x",
        output_dir="/tmp",
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="mp3",
    )
    assert GenericAdapter().build_format_selector(config) == "bestaudio/best"


def test_nothing_selected_asks_for_the_best_of_both() -> None:
    from vydrill_engine.domain.models import JobConfig

    config = JobConfig(url="https://videos.example.test/x", output_dir="/tmp")
    assert GenericAdapter().build_format_selector(config) == "bv*+ba/b"
