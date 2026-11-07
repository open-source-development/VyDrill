"""Base contracts for source adapters."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..domain.models import MediaInfo, PlaylistInfo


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

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        """Build adapter-specific download options for yt-dlp style engines.

        The default implementation returns sensible generic options.
        """
        return {}

    def validate(self, url: str) -> tuple[bool, str | None]:
        """Return ``(ok, reason)`` for a URL without performing network I/O."""
        return True, None

    def is_playlist_url(self, url: str) -> bool:
        """Whether the URL denotes a playlist rather than a single item.

        Adapters that support playlists override this so the discovery service
        can route the URL without extracting anything. The default is
        ``False``, which means "a single item".
        """
        return False
