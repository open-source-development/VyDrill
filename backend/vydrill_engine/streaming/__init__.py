"""Streaming playback for VyDrill.

The service in this package opens playback sessions for a source and keeps
track of them. The bridge serves the media bytes; see
:mod:`vydrill_engine.streaming.stream_service`.
"""

from __future__ import annotations

from .stream_service import (
    DEFAULT_MAX_HEIGHT,
    StreamService,
    StreamSession,
    content_type_for,
)

__all__ = [
    "DEFAULT_MAX_HEIGHT",
    "StreamService",
    "StreamSession",
    "content_type_for",
]
