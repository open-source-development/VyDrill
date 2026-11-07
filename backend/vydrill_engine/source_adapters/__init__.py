"""Source adapters: discovery and retrieval of permitted media."""

from .base import AdapterCapabilities, SourceAdapter, SourceAdapterError
from .generic import GenericAdapter
from .registry import SourceRegistry
from .youtube import YouTubeAdapter

__all__ = [
    "AdapterCapabilities",
    "GenericAdapter",
    "SourceAdapter",
    "SourceAdapterError",
    "SourceRegistry",
    "YouTubeAdapter",
]
