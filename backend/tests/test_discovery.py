"""Tests for URL routing between single items and playlists.

The discovery service has to decide from the URL alone which path to take.
Most sources will happily turn a single video into a one-item playlist, so
routing on "did the playlist extractor return anything?" would report every
video as a playlist.
"""

from __future__ import annotations

import pytest

from vydrill_engine.application.discovery import DiscoveryService
from vydrill_engine.domain.errors import InvalidOptionError, SourceNotSupportedError
from vydrill_engine.source_adapters.registry import SourceRegistry
from vydrill_engine.source_adapters.youtube import YouTubeAdapter


@pytest.fixture()
def adapter() -> YouTubeAdapter:
    return YouTubeAdapter()


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        "https://www.youtube.com/watch?v=jNQXAC9IVRw&list=PL1234567890",
        "https://youtu.be/jNQXAC9IVRw",
        "https://youtu.be/jNQXAC9IVRw?list=PL1234567890",
        "https://m.youtube.com/watch?v=jNQXAC9IVRw",
        "https://www.youtube.com/shorts/abcdefghijk",
        "https://www.youtube.com/embed/jNQXAC9IVRw",
        "https://www.youtube.com/live/jNQXAC9IVRw",
        "https://www.youtube.com/v/abcdefghijk",
    ],
)
def test_video_urls_are_not_playlists(adapter: YouTubeAdapter, url: str) -> None:
    assert adapter.is_playlist_url(url) is False


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PL1234567890",
        "https://www.youtube.com/watch?list=PL1234567890",
        "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuvwxyz",
        "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuvwxyz/videos",
        "https://www.youtube.com/c/SomeChannel",
        "https://www.youtube.com/user/SomeUser",
        "https://www.youtube.com/@SomeHandle",
        "https://www.youtube.com/@SomeHandle/videos",
        "https://www.youtube.com/@SomeHandle/shorts",
    ],
)
def test_playlist_urls_are_playlists(adapter: YouTubeAdapter, url: str) -> None:
    assert adapter.is_playlist_url(url) is True


def test_malformed_urls_are_not_playlists(adapter: YouTubeAdapter) -> None:
    assert adapter.is_playlist_url("not a url") is False
    assert adapter.is_playlist_url("https://www.youtube.com/") is False


class _FakePlaylist:
    def __init__(self) -> None:
        self.entries = ["entry"]


class _FakeAdapter:
    """A stand-in adapter that records which path the service took."""

    def __init__(self, *, playlist: bool) -> None:
        from vydrill_engine.source_adapters.base import AdapterCapabilities

        self.capabilities = AdapterCapabilities(
            key="fake",
            display_name="Fake",
            supports_playlists=True,
        )
        self.playlist = playlist
        self.discover_calls = 0
        self.playlist_calls = 0

    def matches(self, url: str) -> bool:
        return True

    def validate(self, url: str) -> tuple[bool, str | None]:
        return True, None

    def is_playlist_url(self, url: str) -> bool:
        return self.playlist

    def discover(self, url: str, *, cancel_event=None):  # type: ignore[no-untyped-def]
        self.discover_calls += 1
        return "media"

    def discover_playlist(self, url: str, *, cancel_event=None):  # type: ignore[no-untyped-def]
        self.playlist_calls += 1
        return _FakePlaylist()


class _FakeRegistry:
    def __init__(self, adapter: _FakeAdapter) -> None:
        self.adapter = adapter

    def resolve(self, url: str) -> _FakeAdapter:
        return self.adapter


class _FakePolicy:
    def validate_or_raise(self, url: str) -> str:
        return url


def _service(adapter: _FakeAdapter) -> DiscoveryService:
    return DiscoveryService(_FakeRegistry(adapter), _FakePolicy())  # type: ignore[arg-type]


def test_a_video_url_takes_the_media_path() -> None:
    adapter = _FakeAdapter(playlist=False)
    kind, _ = _service(adapter).discover_auto("https://example.test/watch?v=1")

    assert kind == "media"
    assert adapter.discover_calls == 1
    assert adapter.playlist_calls == 0


def test_a_playlist_url_takes_the_playlist_path() -> None:
    adapter = _FakeAdapter(playlist=True)
    kind, _ = _service(adapter).discover_auto("https://example.test/playlist?list=1")

    assert kind == "playlist"
    assert adapter.playlist_calls == 1
    assert adapter.discover_calls == 0


# -- search ------------------------------------------------------------------


def _search_service() -> tuple[DiscoveryService, SourceRegistry, YouTubeAdapter]:
    adapter = YouTubeAdapter()
    registry = SourceRegistry([adapter])
    service = DiscoveryService(registry, _FakePolicy())  # type: ignore[arg-type]
    return service, registry, adapter


@pytest.mark.parametrize("query", ["", "   ", "x" * 501])
def test_an_invalid_search_query_is_refused(query: str) -> None:
    service, _, _ = _search_service()

    with pytest.raises(InvalidOptionError):
        service.search(query)


@pytest.mark.parametrize("limit", [0, 51, True, "10", 1.5, None])
def test_an_invalid_search_result_count_is_refused(limit: object) -> None:
    service, _, _ = _search_service()

    with pytest.raises(InvalidOptionError):
        service.search("lofi beats", limit=limit)  # type: ignore[arg-type]


def test_the_search_query_is_trimmed_and_the_result_count_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, adapter = _search_service()
    captured: dict[str, object] = {}

    def search(query: str, *, limit: int, cancel_event=None):  # type: ignore[no-untyped-def]
        captured["query"] = query
        captured["limit"] = limit
        return []

    monkeypatch.setattr(adapter, "search", search)

    assert service.search("  lofi beats  ") == []
    assert captured == {"query": "lofi beats", "limit": 10}


def test_a_disabled_youtube_adapter_is_not_used_for_search() -> None:
    service, registry, _ = _search_service()
    registry.set_enabled("youtube", False)

    with pytest.raises(SourceNotSupportedError):
        service.search("lofi beats")
