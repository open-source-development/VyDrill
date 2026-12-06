"""Universal source adapter — any site yt-dlp supports.

This adapter is what makes VyDrill a general media acquisition tool rather
than a YouTube-only downloader. It claims any public HTTP(S) URL that no
more specific adapter handles, and lets yt-dlp's extractors do the work.
yt-dlp currently supports well over a thousand sites (video platforms, audio
platforms, broadcasters, lecture archives, podcasts, …) and the list grows
with every yt-dlp release.

Routing priority is deliberately **lower** than the site-specific adapters, so
YouTube URLs keep using the YouTube adapter, which knows more about playlist
URL shapes.

Scope note: this adapter retrieves content the user owns, is licensed to use,
or that the source explicitly permits. It does not bypass DRM, paywalls,
authentication controls, age gates or any other technical protection measure.
Streams that a site protects are reported as unavailable rather than worked
around.
"""

from __future__ import annotations

import threading
from urllib.parse import urlsplit

from ..domain.models import MediaInfo, PlaylistInfo
from .base import AdapterCapabilities
from .translate import build_media_info, build_playlist_info
from .ytdlp import YtDlpAdapter

#: Schemes the universal adapter is willing to look at.
ALLOWED_SCHEMES = frozenset({"http", "https"})


class GenericAdapter(YtDlpAdapter):
    """Handle any public media URL supported by yt-dlp."""

    source_label = "The source"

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
            key="generic",
            display_name="Any supported site",
            hosts=[],
            policy_url="https://github.com/yt-dlp/yt-dlp",
            supports_playlists=True,
            supports_pause=True,
            supports_resume=True,
            supports_subtitles=True,
            supports_thumbnails=True,
            supports_metadata_edit=True,
            max_concurrent=2,
            # The universal adapter is the fallback of last resort: every
            # site-specific adapter outranks it.
            priority=-100,
        )

    # -- matching -----------------------------------------------------------

    def matches(self, url: str) -> bool:
        """Whether the URL is a public HTTP(S) URL this adapter can try."""
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if parts.scheme.lower() not in ALLOWED_SCHEMES:
            return False
        try:
            host = (parts.hostname or "").lower()
        except ValueError:
            return False
        if not host:
            return False
        # Local and private hosts are handled by the URL policy service, not
        # here; this adapter only claims ordinary public web addresses.
        return "." in host or host == "localhost"

    def validate(self, url: str) -> tuple[bool, str | None]:
        if not self.matches(url):
            return False, "Enter a public http:// or https:// media URL."
        return True, None

    def discover_any(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo | PlaylistInfo:
        """Decide between an item and a playlist from the extraction itself.

        A generic URL carries no reliable playlist marker, so the adapter asks
        yt-dlp for the collection and lets the result decide. Playlists are
        extracted flat (fast); a single item is extracted fully so its format
        inventory is complete.
        """
        raw = self._extract(
            url,
            noplaylist=False,
            extract_flat="in_playlist",
            playlistend=self.max_playlist_entries,
            cancel_event=cancel_event,
        )
        if raw.get("_type") == "playlist":
            return build_playlist_info(
                raw,
                adapter_key=self.capabilities.key,
                url=url,
                entry_url=self.playlist_entry_url,
            )
        return build_media_info(raw, adapter_key=self.capabilities.key)
