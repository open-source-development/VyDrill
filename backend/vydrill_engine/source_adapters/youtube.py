"""YouTube source adapter.

Built on yt-dlp, which handles YouTube's evolving player protocol. The adapter
translates between yt-dlp's format inventory and VyDrill's domain model, and
translates a :class:`JobConfig` into a yt-dlp format selector.

Scope note: this adapter retrieves content the user owns, is licensed to use,
or that the source explicitly permits. It does not bypass DRM, age gates,
authentication or any other access control — yt-dlp's own extraction limits
apply, and DRM-protected streams are surfaced as unavailable rather than
worked around.
"""

from __future__ import annotations

import threading
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from ..domain.errors import SourceError
from ..domain.models import MediaInfo, SourceSearchResult
from .base import AdapterCapabilities
from .translate import translate_error
from .ytdlp import JsFailureKind, YtDlpAdapter, classify_js_failure

#: Hosts handled by this adapter.
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

#: URL paths that always identify a single video.
_VIDEO_PATH_SEGMENTS = frozenset({"shorts", "embed", "live", "v"})

#: URL paths that identify a playlist or a playlist listing.
_PLAYLIST_PATH_SEGMENTS = frozenset({"playlist", "playlists", "channel", "c", "user", "browse"})

#: Channel tabs that list a collection of videos.
_CHANNEL_TAB_SEGMENTS = frozenset({"videos", "streams", "shorts", "playlists"})


class YouTubeAdapter(YtDlpAdapter):
    """Discover and retrieve media from YouTube."""

    source_label = "YouTube"

    def __init__(
        self,
        *,
        proxy: str | None = None,
        cookies_from_browser: str | None = None,
        js_runtime_path: str | None = None,
    ) -> None:
        super().__init__(
            proxy=proxy,
            cookies_from_browser=cookies_from_browser,
            js_runtime_path=js_runtime_path,
        )
        self.capabilities = AdapterCapabilities(
            key="youtube",
            display_name="YouTube",
            hosts=sorted(YOUTUBE_HOSTS),
            policy_url="https://www.youtube.com/static?template=terms",
            supports_playlists=True,
            supports_pause=True,
            supports_resume=True,
            supports_subtitles=True,
            supports_thumbnails=True,
            supports_metadata_edit=True,
            max_concurrent=2,
            priority=100,
        )

    # -- search -------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        cancel_event: threading.Event | None = None,
    ) -> list[SourceSearchResult]:
        """Search YouTube through yt-dlp's flat search extraction.

        The search result carries enough metadata to choose an item, but no
        format inventory. The chosen item is discovered again before it is
        played, because search metadata and stream addresses may expire.
        """
        try:
            raw = self._extract(
                f"ytsearch{limit}:{query}",
                noplaylist=False,
                extract_flat=True,
                playlistend=limit,
                cancel_event=cancel_event,
                use_js_runtime=False,
            )
        except Exception as exc:
            if classify_js_failure(exc) is not JsFailureKind.JS_CHALLENGE:
                raise
            # A flat search normally needs no JavaScript runtime. Retry once
            # only when the source withheld the results behind a genuine
            # challenge; access restrictions are never bypassed here.
            raw = self._extract(
                f"ytsearch{limit}:{query}",
                noplaylist=False,
                extract_flat=True,
                playlistend=limit,
                cancel_event=cancel_event,
            )

        results: list[SourceSearchResult] = []
        seen: set[str] = set()
        for entry in raw.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            result = self._build_search_result(entry)
            if result is None:
                continue
            identity = result.source_key or result.url
            if identity in seen:
                continue
            seen.add(identity)
            results.append(result)
            if len(results) >= limit:
                break
        return results

    def _build_search_result(self, entry: dict[str, Any]) -> SourceSearchResult | None:
        """Normalize one flat yt-dlp search entry."""
        video_id = self._search_video_id(entry)
        if not video_id:
            return None

        duration = entry.get("duration")
        if duration is not None:
            try:
                duration = float(duration)
            except (TypeError, ValueError):
                duration = None

        view_count = entry.get("view_count")
        if view_count is not None:
            try:
                view_count = int(view_count)
            except (TypeError, ValueError):
                view_count = None

        availability = entry.get("availability")
        available = availability in (None, "public", "unlisted", "premiered")
        description = entry.get("description")
        if description is not None:
            description = str(description).strip() or None

        thumbnail = entry.get("thumbnail") or (
            f"https://i.ytimg.com/vi/{quote(video_id, safe='')}/hqdefault.jpg"
        )

        return SourceSearchResult(
            source_key=video_id,
            title=str(entry.get("title") or "Untitled video").strip() or "Untitled video",
            url=f"https://www.youtube.com/watch?v={quote(video_id, safe='')}",
            adapter_key=self.capabilities.key,
            creator=entry.get("channel") or entry.get("uploader") or entry.get("creator"),
            description=description,
            duration=duration,
            thumbnail=thumbnail,
            upload_date=entry.get("upload_date"),
            view_count=view_count,
            available=available,
            live_status=entry.get("live_status"),
        )

    @staticmethod
    def _search_video_id(entry: dict[str, Any]) -> str:
        """Return the YouTube video identifier carried by a search entry."""
        video_id = str(entry.get("id") or "").strip()
        if video_id:
            return video_id

        for key in ("webpage_url", "original_url", "url"):
            value = str(entry.get(key) or "").strip()
            if not value:
                continue
            try:
                query = parse_qs(urlsplit(value).query)
            except ValueError:
                continue
            candidates = query.get("v") or query.get("video_id")
            if candidates and candidates[0]:
                return str(candidates[0]).strip()
        return ""

    # -- matching -----------------------------------------------------------

    def matches(self, url: str) -> bool:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            return False
        if host in YOUTUBE_HOSTS:
            return True
        return host.endswith(".youtube.com")

    def validate(self, url: str) -> tuple[bool, str | None]:
        if not self.matches(url):
            return False, "This is not a YouTube URL."
        return True, None

    def is_playlist_url(self, url: str) -> bool:
        """Whether the URL denotes a playlist rather than a single video.

        YouTube is generous with playlist URLs: a plain watch link can carry a
        ``list`` parameter, and a channel link is really a playlist of uploads.
        The rules below mirror how YouTube itself resolves these links:

        * ``youtu.be`` links and the ``/shorts``, ``/embed``, ``/live`` and
          ``/v`` paths always denote one video.
        * ``?v=...`` always wins — ``watch?v=ID&list=PL...`` is a video that
          happens to sit inside a playlist, and the user asked for the video.
        * ``?list=...`` without ``v`` is a playlist.
        * ``/playlist``, ``/playlists``, ``/channel/...``, ``/c/...`` and
          ``/user/...`` are playlist listings.
        * A channel handle (``/@name``) and its listing tabs are playlists.
        * Everything else — ``/watch`` — is a single video.
        """
        try:
            parts = urlsplit(url)
        except ValueError:
            return False

        host = (parts.hostname or "").lower()
        segments = [segment for segment in parts.path.split("/") if segment]
        first = segments[0].lower() if segments else ""

        # A short link always points at one video.
        if host in {"youtu.be", "www.youtu.be"}:
            return False

        # These paths identify one video regardless of any list parameter.
        if first in _VIDEO_PATH_SEGMENTS:
            return False

        query = parse_qs(parts.query)
        if query.get("v"):
            return False
        if query.get("list"):
            return True

        if first in _PLAYLIST_PATH_SEGMENTS:
            return True

        if first.startswith("@"):
            # A channel handle, or one of its listing tabs.
            return len(segments) == 1 or segments[1].lower() in _CHANNEL_TAB_SEGMENTS

        return False

    def playlist_entry_url(self, entry: dict[str, Any]) -> str:
        """Return the URL one item of a playlist can be opened with.

        YouTube reports the bare video ID of an item, not its URL — the list
        is extracted flat, so the page URL is never handed out. The watch URL
        is built from the ID instead, so every item of the list can be opened
        again: played, downloaded, or moved on to.
        """
        url = super().playlist_entry_url(entry)
        if url.startswith(("http://", "https://")):
            return url
        video_id = str(entry.get("id") or entry.get("url") or "").strip()
        if not video_id:
            return url
        return f"https://www.youtube.com/watch?v={video_id}"


def _translate_error(exc: Exception, url: str = "") -> SourceError:
    """Map a yt-dlp error onto VyDrill's error taxonomy (legacy helper).

    The implementation lives in :mod:`vydrill_engine.source_adapters.translate`
    so that every adapter reports failures identically.
    """
    return translate_error(exc, source_label="YouTube")


__all__ = ["MediaInfo", "SourceSearchResult", "YouTubeAdapter"]
