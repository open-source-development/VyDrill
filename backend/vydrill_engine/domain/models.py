"""Core domain models shared across the engine.

These dataclasses are the canonical in-memory representation of the entities
described in architecture §13.1. They are converted to and from plain dictionaries
at the IPC boundary so the wire format stays explicit and stable.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .errors import InvalidOptionError
from .jobs import JobPriority, JobState


def new_id() -> str:
    """Generate a lexicographically sortable identifier (ULID-like)."""
    ts = int(time.time() * 1000)
    rand = uuid.uuid4().int & ((1 << 80) - 1)
    return f"{ts:012x}{rand:020x}"


def now_ts() -> float:
    return time.time()


class MediaKind(StrEnum):
    """Whether a format carries video, audio, or both."""

    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    VIDEO_ONLY = "VIDEO_ONLY"
    AUDIO_ONLY = "AUDIO_ONLY"
    IMAGE = "IMAGE"


class ProcessingMode(StrEnum):
    """How a source stream becomes the output (architecture §11.2)."""

    DIRECT = "DIRECT"
    MERGE = "MERGE"
    REMUX = "REMUX"
    TRANSCODE = "TRANSCODE"
    AUDIO_EXTRACT = "AUDIO_EXTRACT"


class ContainerFormat(StrEnum):
    """Container candidates offered by the UI (architecture §6.2)."""

    MP4 = "mp4"
    MKV = "mkv"
    WEBM = "webm"
    MOV = "mov"
    AVI = "avi"
    MPG = "mpg"
    FLV = "flv"
    MP3 = "mp3"
    M4A = "m4a"
    AAC = "aac"
    WAV = "wav"
    FLAC = "flac"
    OPUS = "opus"
    OGG = "ogg"
    WMA = "wma"


@dataclass(slots=True)
class MediaFormat:
    """A single selectable source stream as reported by a source adapter."""

    format_id: str
    kind: MediaKind
    container: str | None = None
    ext: str | None = None
    url: str = ""
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    abr: float | None = None
    vbr: float | None = None
    tbr: float | None = None
    asr: int | None = None
    language: str | None = None
    filesize: int | None = None
    filesize_approx: int | None = None
    protocol: str | None = None
    format_note: str | None = None
    has_drm: bool = False
    # Free-form extras (e.g. dynamic_range, language_preference).
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def quality_label(self) -> str:
        """Human-readable quality label, e.g. ``1080p60`` or ``Audio only``."""
        if self.kind in (MediaKind.AUDIO_ONLY, MediaKind.AUDIO):
            if self.abr:
                return f"{round(self.abr)} kbps audio"
            return "Audio only"
        if not self.height:
            return "Unknown"
        label = f"{self.height}p"
        if self.fps and self.fps >= 50:
            label += str(int(self.fps))
        return label

    @property
    def resolution(self) -> str | None:
        if not self.width or not self.height:
            return None
        return f"{self.width}x{self.height}"

    @property
    def size_bytes(self) -> int | None:
        return self.filesize or self.filesize_approx

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_id": self.format_id,
            "kind": self.kind.value,
            "container": self.container,
            "ext": self.ext,
            "url": self.url,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "vcodec": self.vcodec,
            "acodec": self.acodec,
            "abr": self.abr,
            "vbr": self.vbr,
            "tbr": self.tbr,
            "asr": self.asr,
            "language": self.language,
            "filesize": self.filesize,
            "filesize_approx": self.filesize_approx,
            "protocol": self.protocol,
            "format_note": self.format_note,
            "has_drm": self.has_drm,
            "quality_label": self.quality_label,
            "resolution": self.resolution,
            "extra": self.extra,
        }


@dataclass(slots=True)
class MediaInfo:
    """Metadata and stream inventory for a single media item."""

    source_key: str
    url: str
    title: str
    adapter_key: str = "generic"
    creator: str | None = None
    description: str | None = None
    duration: float | None = None
    thumbnail: str | None = None
    upload_date: str | None = None
    is_playlist: bool = False
    playlist_count: int | None = None
    webpage_url: str | None = None
    extractor: str | None = None
    formats: list[MediaFormat] = field(default_factory=list)
    subtitles: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    def video_formats(self) -> list[MediaFormat]:
        return [f for f in self.formats if f.kind in (MediaKind.VIDEO, MediaKind.VIDEO_ONLY)]

    def audio_formats(self) -> list[MediaFormat]:
        return [f for f in self.formats if f.kind in (MediaKind.AUDIO, MediaKind.AUDIO_ONLY)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_key": self.source_key,
            "url": self.url,
            "title": self.title,
            "adapter_key": self.adapter_key,
            "creator": self.creator,
            "description": self.description,
            "duration": self.duration,
            "thumbnail": self.thumbnail,
            "upload_date": self.upload_date,
            "is_playlist": self.is_playlist,
            "playlist_count": self.playlist_count,
            "webpage_url": self.webpage_url,
            "extractor": self.extractor,
            "formats": [f.to_dict() for f in self.formats],
            "subtitles": self.subtitles,
        }


@dataclass(slots=True)
class SourceSearchResult:
    """One candidate returned by a source search.

    Search results are discovery hints, not discovered media. They carry no
    format inventory and their addresses may expire, so the selected result
    is discovered again before it is played or saved.
    """

    source_key: str
    title: str
    url: str
    adapter_key: str = "generic"
    creator: str | None = None
    description: str | None = None
    duration: float | None = None
    thumbnail: str | None = None
    upload_date: str | None = None
    view_count: int | None = None
    available: bool = True
    live_status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_key": self.source_key,
            "title": self.title,
            "url": self.url,
            "adapter_key": self.adapter_key,
            "creator": self.creator,
            "description": self.description,
            "duration": self.duration,
            "thumbnail": self.thumbnail,
            "upload_date": self.upload_date,
            "view_count": self.view_count,
            "available": self.available,
            "live_status": self.live_status,
        }


@dataclass(slots=True)
class PlaylistEntry:
    """One item within a discovered playlist (architecture §12.4)."""

    source_key: str
    ordinal: int
    title: str
    url: str
    duration: float | None = None
    thumbnail: str | None = None
    creator: str | None = None
    available: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_key": self.source_key,
            "ordinal": self.ordinal,
            "title": self.title,
            "url": self.url,
            "duration": self.duration,
            "thumbnail": self.thumbnail,
            "creator": self.creator,
            "available": self.available,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class PlaylistInfo:
    """A discovered playlist with its ordered entries."""

    source_key: str
    title: str
    url: str
    adapter_key: str = "generic"
    creator: str | None = None
    thumbnail: str | None = None
    description: str | None = None
    entries: list[PlaylistEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_key": self.source_key,
            "title": self.title,
            "url": self.url,
            "adapter_key": self.adapter_key,
            "creator": self.creator,
            "thumbnail": self.thumbnail,
            "description": self.description,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass(slots=True)
class JobConfig:
    """Immutable user-requested configuration snapshot for a job."""

    url: str
    output_dir: str
    filename_template: str = "{title}.{ext}"
    container: str | None = None
    video_format_id: str | None = None
    audio_format_id: str | None = None
    processing_mode: ProcessingMode = ProcessingMode.DIRECT
    audio_format: str | None = None
    audio_bitrate: str | None = None
    audio_codec: str | None = None
    #: The audio enhancement to apply while the audio is written.
    #:
    #: ``None`` writes the audio as it is. ``"normalise"`` levels the loudness
    #: to the EBU R128 target, so a quiet recording and a loud one end up at
    #: the same volume.
    audio_enhance: str | None = None
    audio_stream_index: int = 0
    video_codec: str | None = None
    video_height: int | None = None
    fps: float | None = None
    video_bitrate: str | None = None
    crf: int | None = None
    preset: str | None = None
    custom_format: str | None = None
    embed_thumbnail: bool = False
    embed_metadata: bool = True
    embed_subtitles: bool = False
    subtitle_langs: list[str] = field(default_factory=list)
    write_subs: bool = False
    playlist: bool = False
    playlist_items: list[str] = field(default_factory=list)
    overwrite: str = "ask"  # ask | auto-number | skip | overwrite
    limit_rate: str | None = None
    proxy: str | None = None
    cookies_from_browser: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "output_dir": self.output_dir,
            "filename_template": self.filename_template,
            "container": self.container,
            "video_format_id": self.video_format_id,
            "audio_format_id": self.audio_format_id,
            "processing_mode": self.processing_mode.value,
            "audio_format": self.audio_format,
            "audio_bitrate": self.audio_bitrate,
            "audio_codec": self.audio_codec,
            "audio_enhance": self.audio_enhance,
            "audio_stream_index": self.audio_stream_index,
            "video_codec": self.video_codec,
            "video_height": self.video_height,
            "fps": self.fps,
            "video_bitrate": self.video_bitrate,
            "crf": self.crf,
            "preset": self.preset,
            "custom_format": self.custom_format,
            "embed_thumbnail": self.embed_thumbnail,
            "embed_metadata": self.embed_metadata,
            "embed_subtitles": self.embed_subtitles,
            "subtitle_langs": self.subtitle_langs,
            "write_subs": self.write_subs,
            "playlist": self.playlist,
            "playlist_items": self.playlist_items,
            "overwrite": self.overwrite,
            "limit_rate": self.limit_rate,
            "proxy": self.proxy,
            "cookies_from_browser": self.cookies_from_browser,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> JobConfig:
        """Build a config from a wire payload.

        Unknown keys are rejected rather than silently dropped: a typo in a
        format option must not look like a successful request that quietly
        ignored what the user asked for.
        """
        known = set(cls.__slots__)
        unknown = sorted(k for k in data if k not in known)
        if unknown:
            raise InvalidOptionError(
                f"Unknown configuration field(s): {', '.join(unknown)}",
                details={"fields": unknown},
            )
        kwargs = dict(data)
        mode = kwargs.get("processing_mode")
        if isinstance(mode, str):
            kwargs["processing_mode"] = ProcessingMode(mode)
        return cls(**kwargs)


@dataclass(slots=True)
class Job:
    """A persistent unit of work."""

    id: str = field(default_factory=new_id)
    state: JobState = JobState.QUEUED
    priority: JobPriority = JobPriority.NORMAL
    config: JobConfig | None = None
    item_id: str | None = None
    parent_job_id: str | None = None
    source_key: str | None = None
    title: str | None = None
    attempt_no: int = 0
    percent: float = 0.0
    speed: float | None = None
    eta: float | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: float = field(default_factory=now_ts)
    updated_at: float = field(default_factory=now_ts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state.value,
            "priority": self.priority.value,
            "config": self.config.to_dict() if self.config else None,
            "item_id": self.item_id,
            "parent_job_id": self.parent_job_id,
            "source_key": self.source_key,
            "title": self.title,
            "attempt_no": self.attempt_no,
            "percent": self.percent,
            "speed": self.speed,
            "eta": self.eta,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(slots=True)
class OutputFile:
    """A produced (or partial) output artifact."""

    id: str = field(default_factory=new_id)
    job_id: str = ""
    path: str = ""
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    size_bytes: int = 0
    sha256: str | None = None
    verified_at: float | None = None
    partial: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "path": self.path,
            "container": self.container,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "verified_at": self.verified_at,
            "partial": self.partial,
        }


@dataclass(slots=True)
class MediaProbe:
    """Normalised FFprobe result (architecture §11.1)."""

    path: str
    duration: float | None = None
    size_bytes: int | None = None
    bit_rate: int | None = None
    format_name: str | None = None
    video_streams: list[dict[str, Any]] = field(default_factory=list)
    audio_streams: list[dict[str, Any]] = field(default_factory=list)
    subtitle_streams: list[dict[str, Any]] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def width(self) -> int | None:
        return self.video_streams[0].get("width") if self.video_streams else None

    @property
    def height(self) -> int | None:
        return self.video_streams[0].get("height") if self.video_streams else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "duration": self.duration,
            "size_bytes": self.size_bytes,
            "bit_rate": self.bit_rate,
            "format_name": self.format_name,
            "width": self.width,
            "height": self.height,
            "video_streams": self.video_streams,
            "audio_streams": self.audio_streams,
            "subtitle_streams": self.subtitle_streams,
            "tags": self.tags,
        }
