"""Base contracts for source adapters."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..domain.errors import SourceNotSupportedError, VyDrillError
from ..domain.models import MediaInfo, PlaylistInfo, SourceSearchResult


@dataclass(slots=True)
class AdapterCapabilities:
    """What a source adapter supports.

    The UI uses these flags to show or hide controls — for example, a source
    that cannot pause will show "Pause unavailable" rather than a button that
    silently does nothing (architecture §12.3).
    """

    key: str
    display_name: str
    hosts: list[str] = field(default_factory=list)
    policy_url: str | None = None
    supports_playlists: bool = False
    supports_pause: bool = False
    supports_resume: bool = False
    supports_subtitles: bool = False
    supports_thumbnails: bool = True
    supports_metadata_edit: bool = True
    max_concurrent: int = 2
    #: Routing priority. Higher wins when several adapters match a URL.
    #: The universal adapter deliberately sits below the site-specific ones.
    priority: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "display_name": self.display_name,
            "hosts": self.hosts,
            "policy_url": self.policy_url,
            "supports_playlists": self.supports_playlists,
            "supports_pause": self.supports_pause,
            "supports_resume": self.supports_resume,
            "supports_subtitles": self.supports_subtitles,
            "supports_thumbnails": self.supports_thumbnails,
            "supports_metadata_edit": self.supports_metadata_edit,
            "max_concurrent": self.max_concurrent,
            "priority": self.priority,
        }


class SourceAdapterError(Exception):
    """Raised by adapters for source-specific failures."""


class SourceAdapter(ABC):
    """The contract every source adapter implements."""

    capabilities: AdapterCapabilities

    @abstractmethod
    def matches(self, url: str) -> bool:
        """Whether this adapter handles the given URL."""

    @abstractmethod
    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        """Fetch metadata and the available format inventory for one item."""

    @abstractmethod
    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Fetch playlist metadata and its ordered entries."""

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        cancel_event: threading.Event | None = None,
    ) -> list[SourceSearchResult]:
        """Search the source and return candidate media items.

        Most adapters cannot search without knowing a source-specific query
        language, so the default reports that search is not supported. A
        source that does support it overrides this method.
        """
        raise SourceNotSupportedError("This source does not support search.")

    def discover_for_playback(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo:
        """Return metadata whose stream addresses another program may open.

        A stream is read by FFmpeg or relayed by the bridge, not by the
        extractor that discovered it, and some sources hand out addresses
        that only the extractor itself may use. Adapters that know about
        that override this; the default behaves like :meth:`discover`.
        """
        return self.discover(url, cancel_event=cancel_event)

    def discover_any(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo | PlaylistInfo:
        """Return either a single item or a playlist for ``url``.

        Adapters that can tell the two apart from the URL shape override this
        for a single round trip. The default implementation routes on
        :meth:`is_playlist_url` and therefore performs two extractions when the
        guess turns out to be wrong.
        """
        if self.is_playlist_url(url):
            return self.discover_playlist(url, cancel_event=cancel_event)
        return self.discover(url, cancel_event=cancel_event)

    def discover_related(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Return the videos the source offers as a follow-up to this one.

        A single video has no playlist of its own, so the player needs
        something else to move on to when it ends. Adapters whose source
        offers such a list override this; the default says that there is
        none, which leaves the player where it is.
        """
        raise VyDrillError(
            "This source does not offer a list of videos to move on to.",
            code="SOURCE_NO_PLAYABLE_STREAM",
        )

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        """Build adapter-specific download options for yt-dlp style engines.

        The default implementation returns sensible generic options.
        """
        return {}

    def prepare_stream_options(
        self,
        *,
        url: str,
        format_selector: str,
        outtmpl: str,
        merge_format: str = "mp4",
        on_progress: Any = None,
        ffmpeg_location: str | None = None,
    ) -> dict[str, Any]:
        """Build the options used to fetch and merge a stream for playback.

        Adapters that cannot prepare a stream return an empty mapping, which
        the streaming service reports as "this source cannot be played back".
        """
        return {}

    def validate(self, url: str) -> tuple[bool, str | None]:
        """Return ``(ok, reason)`` for a URL without performing network I/O."""
        return True, None

    def challenge_failure_message(self) -> str:
        """Explain what to do when the source withheld its real streams.

        A source that answers with a storyboard instead of a video has failed
        a check of its own — usually a JavaScript challenge or a bot check.
        The message has to name the piece that is missing, otherwise the
        user is left with "Only images are available for download" and no
        way forward.
        """
        return (
            "The source returned only still images instead of a video. Its "
            "JavaScript challenge could not be solved, so the real streams "
            "were withheld. A JavaScript runtime and the challenge solver are "
            "both required."
        )

    def is_playlist_url(self, url: str) -> bool:
        """Whether the URL denotes a playlist rather than a single item.

        Adapters that support playlists override this so the discovery service
        can route the URL without extracting anything. The default is
        ``False``, which means "a single item".
        """
        return False

    def playlist_entry_url(self, entry: dict[str, Any]) -> str:
        """Return the URL one item of a playlist can be opened with.

        The default reads the page URL the source handed out. A source that
        reports a bare identifier instead of a URL overrides this, so every
        item of the list can be opened again — and played, and downloaded.
        """
        from .translate import playlist_entry_url

        return playlist_entry_url(entry)
