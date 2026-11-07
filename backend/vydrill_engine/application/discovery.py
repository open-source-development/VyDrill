"""Discovery service (architecture §9.4).

Validates a URL, picks the right source adapter and returns normalised
metadata. Playlist URLs are routed to the playlist discovery path.
"""

from __future__ import annotations

import threading
from typing import Any

from ..domain.errors import SourceNotSupportedError
from ..domain.models import MediaInfo, PlaylistInfo
from ..source_adapters.registry import SourceRegistry
from .url_policy import UrlPolicyService


class DiscoveryService:
    """Resolve a user-supplied URL into media or playlist metadata."""

    def __init__(
        self,
        registry: SourceRegistry,
        url_policy: UrlPolicyService,
        *,
        prefer_playlist: bool = True,
    ) -> None:
        self.registry = registry
        self.url_policy = url_policy
        self.prefer_playlist = prefer_playlist

    def validate(self, url: str) -> dict[str, Any]:
        """Validate a URL and report which adapter would handle it."""
        policy = self.url_policy.validate(url)
        if not policy.valid:
            return {
                "valid": False,
                "reason": policy.reason,
                "adapter_key": None,
                "adapter_name": None,
            }

        try:
            adapter = self.registry.resolve(url)
        except Exception as exc:
            return {
                "valid": False,
                "reason": str(exc),
                "adapter_key": None,
                "adapter_name": None,
            }

        ok, reason = adapter.validate(url)
        return {
            "valid": ok,
            "reason": reason,
            "adapter_key": adapter.capabilities.key,
            "adapter_name": adapter.capabilities.display_name,
            "policy_url": adapter.capabilities.policy_url,
        }

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        """Discover metadata and formats for a single media item."""
        self.url_policy.validate_or_raise(url)
        adapter = self.registry.resolve(url)
        return adapter.discover(url, cancel_event=cancel_event)

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Discover playlist metadata and entries."""
        self.url_policy.validate_or_raise(url)
        adapter = self.registry.resolve(url)
        if not adapter.capabilities.supports_playlists:
            raise SourceNotSupportedError(
                f"{adapter.capabilities.display_name} does not support playlists."
            )
        return adapter.discover_playlist(url, cancel_event=cancel_event)

    def discover_auto(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> tuple[str, Any]:
        """Discover either a playlist or a single item, whichever the URL is.

        The adapter decides which one a URL is. Most sources will happily turn
        a single video into a one-item playlist, so the decision is made from
        the extraction result rather than by asking the playlist extractor
        first.

        Returns:
            ``("playlist", PlaylistInfo)`` or ``("media", MediaInfo)``.
        """
        policy = self.url_policy.validate_or_raise(url)
        adapter = self.registry.resolve(policy)

        if self.prefer_playlist and adapter.capabilities.supports_playlists:
            discover_any = getattr(adapter, "discover_any", None)
            if callable(discover_any):
                result = discover_any(policy, cancel_event=cancel_event)
                if isinstance(result, PlaylistInfo):
                    if result.entries:
                        return "playlist", result
                    return "media", adapter.discover(policy, cancel_event=cancel_event)
                return "media", result

            # Adapters that cannot decide in one round trip are routed by the
            # shape of the URL instead.
            if adapter.is_playlist_url(policy):
                playlist = adapter.discover_playlist(policy, cancel_event=cancel_event)
                if playlist.entries:
                    return "playlist", playlist

        return "media", adapter.discover(policy, cancel_event=cancel_event)
