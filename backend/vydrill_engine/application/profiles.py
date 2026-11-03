"""Smart output profiles (architecture §6.5).

Profiles are named policies that resolve to concrete format selections. They
are applied to source metadata at enqueue time; the resulting configuration is
copied into each job so later profile edits never change historical jobs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..domain.models import MediaFormat, MediaInfo, MediaKind, ProcessingMode


@dataclass(slots=True)
class Profile:
    """A reusable output policy."""

    key: str
    name: str
    description: str
    builtin: bool = True
    max_height: int | None = None
    audio_only: bool = False
    container: str | None = None
    audio_format: str | None = None
    audio_bitrate: str | None = None
    prefer_stream_copy: bool = True
    max_video_bitrate: int | None = None
    embed_thumbnail: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "builtin": self.builtin,
            "max_height": self.max_height,
            "audio_only": self.audio_only,
            "container": self.container,
            "audio_format": self.audio_format,
            "audio_bitrate": self.audio_bitrate,
            "prefer_stream_copy": self.prefer_stream_copy,
            "max_video_bitrate": self.max_video_bitrate,
            "embed_thumbnail": self.embed_thumbnail,
            "extra": self.extra,
        }


BUILTIN_PROFILES: list[Profile] = [
    Profile(
        key="best",
        name="Best Available",
        description="Highest available quality, stream-copied where possible.",
        container="mp4",
        prefer_stream_copy=True,
    ),
    Profile(
        key="high",
        name="High Quality",
        description="High resolution with a generous bitrate ceiling.",
        max_height=2160,
        container="mp4",
        max_video_bitrate=40_000_000,
    ),
    Profile(
        key="mobile",
        name="Mobile",
        description="Compact 720p output suited to phones and slow links.",
        max_height=720,
        container="mp4",
        max_video_bitrate=3_500_000,
    ),
    Profile(
        key="audio",
        name="Audio Only",
        description="Extracts the best audio stream as a standalone file.",
        audio_only=True,
        audio_format="mp3",
        audio_bitrate="320",
        container="mp3",
    ),
    Profile(
        key="archive",
        name="Archive",
        description="Preserves the source streams without re-encoding.",
        container="mkv",
        prefer_stream_copy=True,
    ),
]


def get_profile(key: str) -> Profile | None:
    """Return a built-in profile by key."""
    for profile in BUILTIN_PROFILES:
        if profile.key == key:
            return profile
    return None


def all_profiles() -> list[Profile]:
    return list(BUILTIN_PROFILES)


@dataclass(slots=True)
class ResolvedSelection:
    """A concrete format selection derived from a profile and source metadata."""

    video_format: MediaFormat | None
    audio_format: MediaFormat | None
    processing_mode: ProcessingMode
    container: str | None
    audio_output_format: str | None = None
    audio_bitrate: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def needs_merge(self) -> bool:
        return self.processing_mode in (ProcessingMode.MERGE, ProcessingMode.TRANSCODE)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_format_id": self.video_format.format_id if self.video_format else None,
            "audio_format_id": self.audio_format.format_id if self.audio_format else None,
            "processing_mode": self.processing_mode.value,
            "container": self.container,
            "audio_output_format": self.audio_output_format,
            "audio_bitrate": self.audio_bitrate,
            "needs_merge": self.needs_merge,
            "notes": self.notes,
        }


def resolve_profile(profile: Profile, info: MediaInfo) -> ResolvedSelection:
    """Pick the best source formats that satisfy ``profile``.

    Only formats actually present in the source are chosen. The UI shows the
    result, so the user always knows whether a merge will happen.
    """
    notes: list[str] = []

    if profile.audio_only:
        audio = _best_audio(info.audio_formats())
        if audio is None:
            return ResolvedSelection(
                None,
                None,
                ProcessingMode.AUDIO_EXTRACT,
                profile.container,
                notes=["No audio stream available."],
            )
        return ResolvedSelection(
            video_format=None,
            audio_format=audio,
            processing_mode=ProcessingMode.AUDIO_EXTRACT,
            container=profile.container or "m4a",
            audio_output_format=profile.audio_format,
            audio_bitrate=profile.audio_bitrate,
            notes=["Audio will be extracted and re-encoded."],
        )

    video = _best_video(info.video_formats(), profile.max_height, profile.max_video_bitrate)
    if video is None:
        notes.append("No video stream matched the profile; falling back to the best available.")
        video = _best_video(info.video_formats(), None, None)

    audio = _best_audio(info.audio_formats())

    if video is None:
        return ResolvedSelection(
            None, audio, ProcessingMode.AUDIO_EXTRACT, profile.container, notes=notes
        )

    container = profile.container or video.container or "mp4"

    if audio is not None and audio.format_id != video.format_id:
        # Video-only + audio-only streams must be merged.
        return ResolvedSelection(
            video_format=video,
            audio_format=audio,
            processing_mode=ProcessingMode.MERGE,
            container=container,
            notes=[*notes, "Separate video and audio streams will be merged."],
        )

    if video.kind == MediaKind.VIDEO and audio is not None:
        return ResolvedSelection(
            video_format=video,
            audio_format=audio,
            processing_mode=ProcessingMode.DIRECT,
            container=container,
            notes=[
                *notes,
                "The source provides a single combined stream; it will be copied as-is.",
            ],
        )

    return ResolvedSelection(
        video_format=video,
        audio_format=None,
        processing_mode=ProcessingMode.DIRECT,
        container=container,
        notes=[*notes, "Video only — the source stream has no audio."],
    )


def _best_video(
    formats: list[MediaFormat], max_height: int | None, max_bitrate: int | None
) -> MediaFormat | None:
    """Choose the highest-quality video format within the profile limits."""
    candidates = list(formats)
    if max_height:
        limited = [f for f in candidates if f.height and f.height <= max_height]
        # Prefer the best format at or below the ceiling.
        candidates = limited or candidates
    if max_bitrate:
        limited = [f for f in candidates if not f.vbr or f.vbr <= max_bitrate]
        candidates = limited or candidates

    if not candidates:
        return None

    def sort_key(fmt: MediaFormat) -> tuple:
        return (
            fmt.height or 0,
            fmt.fps or 0,
            fmt.vbr or fmt.tbr or 0,
            fmt.abr or 0,
        )

    return sorted(candidates, key=sort_key, reverse=True)[0]


def _best_audio(formats: list[MediaFormat]) -> MediaFormat | None:
    """Choose the highest-bitrate audio format."""
    if not formats:
        return None
    return sorted(
        formats,
        key=lambda f: (f.abr or 0, f.asr or 0),
        reverse=True,
    )[0]
