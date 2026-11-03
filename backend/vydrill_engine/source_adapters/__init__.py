"""Source adapter framework (architecture §9.1, §9.4).

A source adapter knows how to discover and retrieve media from exactly one
approved source. It must not hide source errors, bypass access controls, or
leak source-specific behaviour into the general queue engine.
"""

from .base import AdapterCapabilities, SourceAdapter, SourceAdapterError
from .registry import SourceRegistry
from .youtube import YouTubeAdapter

__all__ = [
    "AdapterCapabilities",
    "SourceAdapter",
    "SourceAdapterError",
    "SourceRegistry",
    "YouTubeAdapter",
]
