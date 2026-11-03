"""Tests for smart profiles and format selection (architecture §6.5)."""

from __future__ import annotations

import pytest

from vydrill_engine.application.profiles import (
    Profile,
    all_profiles,
    get_profile,
    resolve_profile,
)
from vydrill_engine.domain.models import (
    MediaFormat,
    MediaInfo,
    MediaKind,
    ProcessingMode,
)


def make_format(
    format_id: str,
    kind: MediaKind,
    *,
    height: int | None = None,
    abr: float | None = None,
    vbr: float | None = None,
    ext: str | None = None,
) -> MediaFormat:
    return MediaFormat(
        format_id=format_id,
        kind=kind,
        height=height,
        abr=abr,
        vbr=vbr,
        ext=ext,
        width=height * 16 // 9 if height else None,
        fps=30 if height else None,
    )


@pytest.fixture()
def media_info() -> MediaInfo:
    return MediaInfo(
        source_key="abc123",
        url="https://www.youtube.com/watch?v=abc123",
        title="Sample Video",
        creator="Test Channel",
        duration=120.0,
        formats=[
            make_format("160", MediaKind.VIDEO_ONLY, height=144, vbr=100_000),
            make_format("278", MediaKind.VIDEO_ONLY, height=480, vbr=500_000),
            make_format("137", MediaKind.VIDEO_ONLY, height=1080, vbr=4_500_000),
            make_format("313", MediaKind.VIDEO_ONLY, height=2160, vbr=18_000_000),
            make_format("140", MediaKind.AUDIO_ONLY, abr=128, ext="m4a"),
            make_format("251", MediaKind.AUDIO_ONLY, abr=256, ext="webm"),
        ],
    )


def test_builtin_profiles_are_registered() -> None:
    keys = {p.key for p in all_profiles()}
    assert {"best", "high", "mobile", "audio", "archive"} <= keys
    assert get_profile("best") is not None
    assert get_profile("nonexistent") is None


def test_best_profile_picks_highest_quality(media_info: MediaInfo) -> None:
    selection = resolve_profile(get_profile("best"), media_info)
    assert selection.video_format is not None
    assert selection.video_format.format_id == "313"
    assert selection.audio_format is not None
    assert selection.audio_format.format_id == "251"


def test_mobile_profile_respects_the_height_ceiling(media_info: MediaInfo) -> None:
    selection = resolve_profile(get_profile("mobile"), media_info)
    assert selection.video_format is not None
    assert selection.video_format.height is not None
    assert selection.video_format.height <= 720


def test_audio_profile_selects_audio_only(media_info: MediaInfo) -> None:
    selection = resolve_profile(get_profile("audio"), media_info)
    assert selection.video_format is None
    assert selection.processing_mode == ProcessingMode.AUDIO_EXTRACT
    assert selection.audio_output_format == "mp3"
    assert selection.audio_bitrate == "320"


def test_separate_streams_need_a_merge(media_info: MediaInfo) -> None:
    selection = resolve_profile(get_profile("best"), media_info)
    assert selection.processing_mode == ProcessingMode.MERGE
    assert selection.needs_merge
    assert any("merged" in note for note in selection.notes)


def test_combined_stream_needs_no_merge() -> None:
    info = MediaInfo(
        source_key="x",
        url="https://example.com/x",
        title="Combined",
        formats=[
            MediaFormat(format_id="18", kind=MediaKind.VIDEO, height=360, ext="mp4"),
        ],
    )
    selection = resolve_profile(get_profile("best"), info)
    assert selection.processing_mode == ProcessingMode.DIRECT
    assert not selection.needs_merge


def test_profile_never_invents_a_quality(media_info: MediaInfo) -> None:
    """A ceiling below every source height falls back rather than failing."""
    profile = Profile(
        key="tiny",
        name="Tiny",
        description="Test profile",
        max_height=144,
    )
    selection = resolve_profile(profile, media_info)
    assert selection.video_format is not None
    assert selection.video_format.format_id in {f.format_id for f in media_info.formats}


def test_audio_profile_without_audio_streams() -> None:
    info = MediaInfo(
        source_key="x",
        url="https://example.com/x",
        title="Silent",
        formats=[MediaFormat(format_id="137", kind=MediaKind.VIDEO_ONLY, height=1080)],
    )
    selection = resolve_profile(get_profile("audio"), info)
    assert selection.audio_format is None
    assert selection.notes
