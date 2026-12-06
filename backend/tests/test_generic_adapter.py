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

from vydrill_engine.domain.errors import SourceError, SourceNotSupportedError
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
    #: The extraction to return for a particular address.
    results: ClassVar[dict[str, dict[str, Any]]] = {}
    #: The options of every constructed instance.
    calls: ClassVar[list[dict[str, Any]]] = []
    #: The address every extraction was asked for.
    urls: ClassVar[list[str]] = []

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params
        FakeYoutubeDL.calls.append(params)

    def __enter__(self) -> FakeYoutubeDL:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        FakeYoutubeDL.urls.append(url)
        return FakeYoutubeDL.results.get(url, FakeYoutubeDL.result)


@pytest.fixture()
def fake_yt_dlp(monkeypatch):
    """Replace yt-dlp with the stub above."""
    FakeYoutubeDL.result = SINGLE_ITEM
    FakeYoutubeDL.results = {}
    FakeYoutubeDL.calls = []
    FakeYoutubeDL.urls = []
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


def test_a_direct_video_with_unknown_codecs_is_kept(fake_yt_dlp) -> None:
    """A direct file is playable even when yt-dlp did not probe its codecs."""
    fake_yt_dlp.result = {
        "id": "sample-5s",
        "title": "sample-5s",
        "webpage_url": "https://media.example.test/sample-5s.mp4",
        "extractor_key": "Generic",
        "formats": [
            {
                "format_id": "mp4",
                "url": "https://media.example.test/sample-5s.mp4",
                "ext": "mp4",
                "video_ext": "mp4",
                "audio_ext": "none",
                "vcodec": None,
                "acodec": None,
                "protocol": "https",
            }
        ],
    }

    info = GenericAdapter().discover_any(
        "https://media.example.test/sample-5s.mp4"
    )

    assert len(info.formats) == 1
    assert info.formats[0].kind.value == "VIDEO"
    assert info.formats[0].url == "https://media.example.test/sample-5s.mp4"


def test_a_top_level_direct_video_is_kept_when_ytdlp_has_no_formats(
    fake_yt_dlp,
) -> None:
    """Some generic extractors report the only format at the top level."""
    fake_yt_dlp.result = {
        "id": "direct-video",
        "title": "direct-video",
        "webpage_url": "https://media.example.test/direct-video.mp4",
        "original_url": "https://media.example.test/direct-video.mp4",
        "extractor_key": "Generic",
        "format_id": "0",
        "url": "https://media.example.test/direct-video.mp4",
        "ext": "mp4",
        "video_ext": "mp4",
        "audio_ext": "none",
        "vcodec": None,
        "acodec": None,
        "protocol": "https",
        "direct": True,
    }

    info = GenericAdapter().discover_any(
        "https://media.example.test/direct-video.mp4"
    )

    assert len(info.formats) == 1
    assert info.formats[0].format_id == "0"
    assert info.formats[0].kind.value == "VIDEO"
    assert info.formats[0].url == "https://media.example.test/direct-video.mp4"


def test_a_top_level_direct_audio_file_is_kept(fake_yt_dlp) -> None:
    """A direct MP3 is an audio-only source even without codec metadata."""
    fake_yt_dlp.result = {
        "id": "direct-audio",
        "title": "direct-audio",
        "webpage_url": "https://media.example.test/direct-audio.mp3",
        "extractor_key": "Generic",
        "format_id": "mp3",
        "url": "https://media.example.test/direct-audio.mp3",
        "ext": "mp3",
        "video_ext": "none",
        "audio_ext": "mp3",
        "vcodec": None,
        "acodec": None,
        "protocol": "https",
        "direct": True,
    }

    info = GenericAdapter().discover_any(
        "https://media.example.test/direct-audio.mp3"
    )

    assert len(info.formats) == 1
    assert info.formats[0].kind.value == "AUDIO_ONLY"


def test_a_playlist_is_translated_into_ordered_entries(fake_yt_dlp) -> None:
    fake_yt_dlp.result = PLAYLIST
    adapter = GenericAdapter()
    result = adapter.discover_any("https://videos.example.test/playlist/set-1")

    assert result.title == "A collection"
    assert [entry.title for entry in result.entries] == ["First clip", "Second clip"]
    assert [entry.ordinal for entry in result.entries] == [0, 1]
    assert [entry.url for entry in result.entries] == [
        "https://videos.example.test/watch/clip-1",
        "https://videos.example.test/watch/clip-2",
    ]


def test_a_playlist_item_keeps_the_url_it_can_be_opened_with(fake_yt_dlp) -> None:
    """yt-dlp reports a bare identifier for an item; the page URL is used.

    The identifier cannot be handed back to the extractor — an item that is
    picked in the playlist screen would fail to load — so the page URL is
    preferred when the source offers one.
    """
    fake_yt_dlp.result = {
        "_type": "playlist",
        "id": "set-2",
        "title": "A collection",
        "entries": [
            {
                "id": "clip-9",
                "title": "A clip",
                "url": "clip-9",
                "webpage_url": "https://videos.example.test/watch/clip-9",
            }
        ],
    }
    adapter = GenericAdapter()
    result = adapter.discover_any("https://videos.example.test/playlist/set-2")

    assert result.entries[0].url == "https://videos.example.test/watch/clip-9"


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


# -- search ------------------------------------------------------------------


def test_youtube_search_uses_a_flat_ytdlp_extraction(fake_yt_dlp) -> None:
    """The whole result list is fetched in one flat extraction."""
    fake_yt_dlp.result = {
        "_type": "playlist",
        "entries": [
            {
                "id": "abc123",
                "title": "A search result",
                "url": "abc123",
                "channel": "A channel",
                "duration": 125,
            }
        ],
    }

    results = YouTubeAdapter().search("lofi beats", limit=5)

    assert fake_yt_dlp.urls[-1] == "ytsearch5:lofi beats"
    options = fake_yt_dlp.calls[-1]
    assert options["noplaylist"] is False
    assert options["extract_flat"] is True
    assert options["playlistend"] == 5
    assert len(results) == 1


def test_a_youtube_search_result_is_normalized(fake_yt_dlp) -> None:
    fake_yt_dlp.result = {
        "_type": "playlist",
        "entries": [
            {
                "id": "abc123",
                "title": "A search result",
                "url": "abc123",
                "channel": "A channel",
                "description": "A description",
                "duration": 125.5,
                "thumbnail": "https://i.ytimg.com/vi/abc123/default.jpg",
                "upload_date": "20261116",
                "view_count": "1234",
                "availability": "public",
                "live_status": "not_live",
            }
        ],
    }

    result = YouTubeAdapter().search("lofi beats")[0]

    assert result.source_key == "abc123"
    assert result.title == "A search result"
    assert result.url == "https://www.youtube.com/watch?v=abc123"
    assert result.adapter_key == "youtube"
    assert result.creator == "A channel"
    assert result.description == "A description"
    assert result.duration == 125.5
    assert result.thumbnail == "https://i.ytimg.com/vi/abc123/default.jpg"
    assert result.upload_date == "20261116"
    assert result.view_count == 1234
    assert result.available is True
    assert result.live_status == "not_live"


def test_invalid_and_duplicate_search_entries_are_left_out(fake_yt_dlp) -> None:
    fake_yt_dlp.result = {
        "_type": "playlist",
        "entries": [
            None,
            {},
            {"id": "same", "title": "The first copy"},
            {"id": "same", "title": "A duplicate"},
            {"id": "other", "title": "Another result"},
        ],
    }

    results = YouTubeAdapter().search("lofi beats")

    assert [result.source_key for result in results] == ["same", "other"]
    assert results[0].title == "The first copy"


def test_an_empty_youtube_search_returns_no_results(fake_yt_dlp) -> None:
    fake_yt_dlp.result = {"_type": "playlist", "entries": []}

    assert YouTubeAdapter().search("nothing matches this") == []


def test_the_universal_adapter_does_not_inherit_youtube_search() -> None:
    """YouTube search is specific to the YouTube adapter."""
    with pytest.raises(SourceNotSupportedError):
        GenericAdapter().search("lofi beats")


# -- playlists ---------------------------------------------------------------


def test_a_youtube_item_keeps_the_url_it_can_be_opened_with() -> None:
    """YouTube reports the bare video ID, so the watch URL is built from it.

    The identifier cannot be handed back to the extractor, so an item that
    is picked in the playlist screen would fail to load without this.
    """
    adapter = YouTubeAdapter()

    url = adapter.playlist_entry_url({"id": "cHn-4YPaV4I", "url": "cHn-4YPaV4I"})

    assert url == "https://www.youtube.com/watch?v=cHn-4YPaV4I"


def test_a_youtube_item_that_carries_its_page_url_keeps_it() -> None:
    adapter = YouTubeAdapter()

    url = adapter.playlist_entry_url(
        {"id": "cHn-4YPaV4I", "url": "cHn-4YPaV4I", "webpage_url": "https://youtu.be/cHn-4YPaV4I"}
    )

    assert url == "https://youtu.be/cHn-4YPaV4I"


def test_a_watch_link_carries_the_playlist_it_belongs_to(fake_yt_dlp) -> None:
    """A watch link with a ``list`` parameter resolves to the video itself.

    yt-dlp answers with the video and the list of its siblings beside it.
    That list is what lets the player move on to the next item when the
    video ends, so it is read as a playlist.
    """
    fake_yt_dlp.result = {
        "_type": "video",
        "id": "cHn-4YPaV4I",
        "title": "A video",
        "webpage_url": "https://www.youtube.com/watch?v=cHn-4YPaV4I",
        "playlist_id": "RDO4GorB4N2Kg",
        "playlist_title": "A playlist",
        "playlist": [
            {"id": "first", "title": "The first video", "url": "first"},
            {"id": "cHn-4YPaV4I", "title": "A video", "url": "cHn-4YPaV4I"},
            {"id": "third", "title": "The third video", "url": "third"},
        ],
    }
    adapter = YouTubeAdapter()

    playlist = adapter.discover_playlist(
        "https://www.youtube.com/watch?v=cHn-4YPaV4I&list=RDO4GorB4N2Kg&index=10"
    )

    assert [entry.title for entry in playlist.entries] == [
        "The first video",
        "A video",
        "The third video",
    ]
    assert playlist.entries[1].url == "https://www.youtube.com/watch?v=cHn-4YPaV4I"
    assert playlist.entries[0].url == "https://www.youtube.com/watch?v=first"


def test_a_video_without_a_playlist_is_a_playlist_of_one(fake_yt_dlp) -> None:
    """A single video is presented as a one-item playlist, as before."""
    fake_yt_dlp.result = SINGLE_ITEM
    adapter = YouTubeAdapter()

    playlist = adapter.discover_playlist("https://www.youtube.com/watch?v=abc")

    assert len(playlist.entries) == 1
    assert playlist.entries[0].url == "https://www.youtube.com/watch?v=abc"


# -- the videos that follow ----------------------------------------------------


#: A canned extraction of the source's own "up next" list.
RADIO: dict[str, Any] = {
    "_type": "playlist",
    "id": "RDcHn-4YPaV4I",
    "playlist_title": "Up next",
    "entries": [
        {"id": "cHn-4YPaV4I", "title": "The video itself"},
        {"id": "second", "title": "The second video"},
        {"id": "third", "title": "The third video"},
    ],
}


def test_a_single_video_is_offered_the_videos_that_follow_it(fake_yt_dlp) -> None:
    """A single video has no playlist, so the source's own list is used.

    The player's "move on to the next video" means the items the source
    puts next to the video — and the source knows them.
    """
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    playlist = adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")

    # The list begins with the video itself, which is left out.
    assert [entry.title for entry in playlist.entries] == [
        "The second video",
        "The third video",
    ]


def test_the_radio_address_is_built_from_the_video(fake_yt_dlp) -> None:
    """The list is asked for by name, so the source knows which video."""
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")

    asked_for = fake_yt_dlp.urls[-1]
    assert asked_for is not None
    assert "cHn-4YPaV4I" in asked_for
    assert "list=" in asked_for


def test_the_source_own_mix_is_asked_for_first(fake_yt_dlp) -> None:
    """The "My Mix" radio is the one the source still serves as a list.

    The older radio is answered with the single video alone, which leaves
    the player with nothing to move on to — so the mix is asked for first.
    """
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")

    assert fake_yt_dlp.urls[0] == (
        "https://www.youtube.com/watch?v=cHn-4YPaV4I&list=RDMMcHn-4YPaV4I"
    )


def test_the_older_radio_is_tried_when_the_mix_is_not_a_list(fake_yt_dlp) -> None:
    """A radio that answers with the video alone is passed over.

    The source does not always hand the list over in the same shape. The
    next radio is tried, so that the player still has something to move on
    to when the video ends.
    """
    mix = "https://www.youtube.com/watch?v=cHn-4YPaV4I&list=RDMMcHn-4YPaV4I"
    older = "https://www.youtube.com/watch?v=cHn-4YPaV4I&list=RDcHn-4YPaV4I"
    fake_yt_dlp.results = {mix: SINGLE_ITEM, older: RADIO}
    adapter = YouTubeAdapter()

    playlist = adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")

    assert fake_yt_dlp.urls == [mix, older]
    assert [entry.title for entry in playlist.entries] == [
        "The second video",
        "The third video",
    ]


def test_a_source_that_offers_no_radio_at_all_says_so(fake_yt_dlp) -> None:
    """When no radio holds a list, the player is told there is none."""
    from vydrill_engine.domain.errors import VyDrillError

    fake_yt_dlp.result = SINGLE_ITEM
    adapter = YouTubeAdapter()

    with pytest.raises(VyDrillError):
        adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")


def test_a_link_that_already_names_a_list_keeps_it(fake_yt_dlp) -> None:
    """A watch link with a ``list`` parameter already says which list it is."""
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    assert (
        adapter._radio_urls("https://www.youtube.com/watch?v=abc&list=PL123")[0]
        == "https://www.youtube.com/watch?v=abc&list=PL123"
    )


def test_a_short_link_is_recognised(fake_yt_dlp) -> None:
    """A ``youtu.be`` link carries the identifier in its path."""
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    assert adapter._video_key("https://youtu.be/cHn-4YPaV4I") == "cHn-4YPaV4I"
    assert adapter._radio_urls("https://youtu.be/cHn-4YPaV4I") == [
        "https://youtu.be/cHn-4YPaV4I?list=RDMMcHn-4YPaV4I",
        "https://youtu.be/cHn-4YPaV4I?list=RDcHn-4YPaV4I",
    ]


def test_only_a_short_list_of_follow_ups_is_asked_for(fake_yt_dlp) -> None:
    """The source's own list runs to hundreds of items; a few are enough.

    The player only ever moves on to the next one, and every item that is
    fetched is an entry the interface has to draw.
    """
    fake_yt_dlp.result = RADIO
    adapter = YouTubeAdapter()

    adapter.discover_related("https://www.youtube.com/watch?v=cHn-4YPaV4I")

    asked_for = fake_yt_dlp.calls[-1]
    assert asked_for is not None
    assert asked_for["playlistend"] == adapter.max_related_entries
    assert asked_for["playlistend"] <= 50


def test_a_source_without_a_follow_up_list_says_so() -> None:
    """The default adapter says there is nothing to move on to."""
    from vydrill_engine.domain.errors import VyDrillError

    with pytest.raises(VyDrillError):
        GenericAdapter().discover_related("https://videos.example.test/watch/1")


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
