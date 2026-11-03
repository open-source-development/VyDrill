"""Source registry (architecture §9.4).

Keeps adapter selection deterministic: the first registered adapter that
matches a URL wins, and registration order is explicit.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..domain.errors import SourceNotSupportedError
from .base import SourceAdapter


class SourceRegistry:
    """Hold the registered source adapters and route URLs to them."""

    def __init__(self, adapters: Iterable[SourceAdapter] | None = None) -> None:
        self._adapters: list[SourceAdapter] = list(adapters or [])

    def register(self, adapter: SourceAdapter) -> None:
        """Register an adapter. Later registrations take precedence."""
        self._adapters.insert(0, adapter)

    def unregister(self, key: str) -> None:
        self._adapters = [a for a in self._adapters if a.capabilities.key != key]

    @property
    def adapters(self) -> list[SourceAdapter]:
        return list(self._adapters)

    def get(self, key: str) -> SourceAdapter | None:
        for adapter in self._adapters:
            if adapter.capabilities.key == key:
                return adapter
        return None

    def resolve(self, url: str) -> SourceAdapter:
        """Return the adapter that handles ``url``.

        Raises:
            SourceNotSupportedError: If no adapter matches.
        """
        for adapter in self._adapters:
            try:
                if adapter.matches(url):
                    return adapter
            except Exception:
                continue
        raise SourceNotSupportedError(
            "This URL is not from a supported source.",
            details={"url": url},
        )

    def capabilities(self) -> list[dict]:
        return [adapter.capabilities.to_dict() for adapter in self._adapters]
