"""Source registry (architecture §9.4).

Keeps adapter selection deterministic: adapters are routed in descending
*priority* order, so a site-specific adapter always wins over the universal
adapter, and registration order breaks ties.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..domain.errors import SourceNotSupportedError
from .base import SourceAdapter


class SourceRegistry:
    """Hold the registered source adapters and route URLs to them."""

    def __init__(self, adapters: Iterable[SourceAdapter] | None = None) -> None:
        self._adapters: list[SourceAdapter] = []
        self._disabled: set[str] = set()
        for adapter in adapters or []:
            self.register(adapter)

    # -- registration -------------------------------------------------------

    def register(self, adapter: SourceAdapter) -> None:
        """Register an adapter, keeping the list sorted by priority.

        Higher priority wins. Adapters with the same priority keep their
        registration order, so the behaviour stays predictable.
        """
        self._adapters = [a for a in self._adapters if a.capabilities.key != adapter.capabilities.key]
        self._adapters.append(adapter)
        self._adapters.sort(key=lambda a: a.capabilities.priority, reverse=True)

    def unregister(self, key: str) -> None:
        self._adapters = [a for a in self._adapters if a.capabilities.key != key]
        self._disabled.discard(key)

    def set_enabled(self, key: str, enabled: bool) -> None:
        """Enable or disable an adapter by key."""
        if enabled:
            self._disabled.discard(key)
        else:
            self._disabled.add(key)

    def is_enabled(self, key: str) -> bool:
        return key not in self._disabled

    @property
    def adapters(self) -> list[SourceAdapter]:
        return list(self._adapters)

    def get(self, key: str) -> SourceAdapter | None:
        for adapter in self._adapters:
            if adapter.capabilities.key == key:
                return adapter
        return None

    # -- routing ------------------------------------------------------------

    def resolve(self, url: str) -> SourceAdapter:
        """Return the adapter that handles ``url``.

        Raises:
            SourceNotSupportedError: If no enabled adapter matches.
        """
        for adapter in self._adapters:
            if not self.is_enabled(adapter.capabilities.key):
                continue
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
