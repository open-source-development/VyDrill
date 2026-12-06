"""Tests for the streaming playback service (architecture §7.4).

Three delivery modes exist:

* **proxy** — one combined file, streamed straight from the source;
* **live** — separate video and audio, joined into a fragmented MP4 as they
  arrive, so playback starts in seconds rather than after the whole
  download;
* **prepare** — separate streams that cannot be joined on the fly, fetched
  once and merged.

These tests pin the rules that decide between them.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from vydrill_engine.domain.errors import SourceError, VyDrillError
from vydrill_engine.domain.models import MediaFormat, MediaInfo, MediaKind
from vydrill_engine.media.capabilities import CapabilitySnapshot
from vydrill_engine.streaming.stream_service import (
    LEGACY_MAX_HEIGHT,
    MP4_AUDIO_CODECS,
    MP4_VIDEO_CODECS,
    StreamService,
    StreamSession,
    _best_audio,
    _codec_matches,
    _is_access_denied,
)

# -- fixtures ----------------------------------------------------------------


def combined(height: int, format_id: str = "18") -> MediaFormat:
    """A stream that already carries both a video and an audio track."""
    return MediaFormat(
        format_id=format_id,
        kind=MediaKind.VIDEO,
        ext="mp4",
        url=f"https://example.test/{format_id}.mp4",
        height=height,
        vcodec="avc1.42001E",
        acodec="mp4a.40.2",
    )


def direct_video(format_id: str = "mp4") -> MediaFormat:
    """A direct file whose codecs the extractor did not inspect."""
    return MediaFormat(
        format_id=format_id,
        kind=MediaKind.VIDEO,
        ext="mp4",
        url=f"https://example.test/{format_id}.mp4",
        protocol="https",
    )


def video_only(
    height: int,
    vcodec: str = "avc1.4D401F",
    format_id: str = "136",
    fps: float | None = None,
    protocol: str = "https",
) -> MediaFormat:
    """A video on its own."""
    return MediaFormat(
        format_id=format_id,
        kind=MediaKind.VIDEO_ONLY,
        ext="mp4",
        url=f"https://example.test/{format_id}.mp4",
        height=height,
        fps=fps,
        vcodec=vcodec,
        protocol=protocol,
    )


def audio_only(abr: float = 130.0, acodec: str = "mp4a.40.2", format_id: str = "140") -> MediaFormat:
    """An audio track on its own."""
    return MediaFormat(
        format_id=format_id,
        kind=MediaKind.AUDIO_ONLY,
        ext="m4a",
        url=f"https://example.test/{format_id}.m4a",
        acodec=acodec,
        abr=abr,
    )


def media_info(*formats: MediaFormat) -> MediaInfo:
    return MediaInfo(
        source_key="fake",
        url="https://example.test/watch",
        title="A video",
        duration=120.0,
        formats=list(formats),
    )


class _Snapshot:
    """A capability snapshot with a fixed encoder list."""

    def __init__(self, *encoders: str) -> None:
        self.encoders = {name.lower() for name in encoders}

    def __call__(self) -> CapabilitySnapshot:
        return CapabilitySnapshot(available=True, encoders=set(self.encoders))


def service(tmp_path: Path, *encoders: str) -> StreamService:
    return StreamService(
        registry=None,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot(*encoders),
    )


class _FakeAdapter:
    """An adapter that answers every URL with the same format inventory."""

    def __init__(self, info: MediaInfo) -> None:
        self.info = info
        #: Whether the playback kind of extraction was asked for.
        self.playback_asked_for = False

    def discover(self, url: str, *, cancel_event=None) -> MediaInfo:
        return self.info

    def discover_for_playback(self, url: str, *, cancel_event=None) -> MediaInfo:
        self.playback_asked_for = True
        return self.info

    def challenge_failure_message(self) -> str:
        return "The source withheld its streams."


class _FakeRegistry:
    """A registry that hands out one adapter."""

    def __init__(self, info: MediaInfo) -> None:
        self.adapter = _FakeAdapter(info)

    def resolve(self, url: str) -> _FakeAdapter:
        return self.adapter


# -- codec matching ----------------------------------------------------------


def test_a_decorated_codec_name_is_recognised() -> None:
    """The sources decorate their codec names; only the part before the dot counts."""
    assert _codec_matches("avc1.640028", MP4_VIDEO_CODECS)
    assert _codec_matches("mp4a.40.2", MP4_AUDIO_CODECS)
    assert _codec_matches("h264", MP4_VIDEO_CODECS)
    assert not _codec_matches("vp09.00.10.08", MP4_VIDEO_CODECS)
    assert not _codec_matches("opus", MP4_AUDIO_CODECS)
    assert not _codec_matches(None, MP4_AUDIO_CODECS)
    assert not _codec_matches("none", MP4_AUDIO_CODECS)


def test_the_best_audio_track_prefers_one_that_can_be_copied() -> None:
    """Copying the bytes is instant and loses nothing; re-encoding does neither."""
    formats = [audio_only(130.0, "mp4a.40.2", "140"), audio_only(160.0, "opus", "251")]
    assert _best_audio(formats).format_id == "140"


# -- music-only playback ------------------------------------------------------


def test_a_stream_session_exposes_a_safe_media_extension() -> None:
    """The playback URL names the container that the bridge will serve."""
    session = StreamSession(
        id="session-1",
        url="https://example.test/watch",
        title="A video",
        ext="M4A",
    )

    assert session.to_dict()["stream_path"] == "/api/v1/stream/session-1.m4a"

    session.ext = "mp4?not-an-extension"
    assert session.to_dict()["stream_path"] == "/api/v1/stream/session-1.mp4"


def test_the_session_count_tracks_the_remaining_playback_sessions(
    tmp_path: Path,
) -> None:
    """Android's foreground service belongs to the set of open sessions."""
    streaming = service(tmp_path)
    streaming._sessions["session-1"] = StreamSession(
        id="session-1",
        url="https://example.test/one",
        title="One",
    )
    streaming._sessions["session-2"] = StreamSession(
        id="session-2",
        url="https://example.test/two",
        title="Two",
    )

    assert streaming.session_count() == 2

    streaming.close("session-1")

    assert streaming.session_count() == 1


def test_music_only_playback_relays_only_the_audio_track(tmp_path: Path) -> None:
    """No video is requested when the user asks for music only."""
    info = media_info(combined(1080), video_only(720), audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open("https://example.test/watch", audio_only=True)

    assert session["audio_only"] is True
    assert session["format_id"] == "140"
    assert session["quality_label"] == "130 kbps audio"
    assert session["mode"] == "proxy"
    assert session["status"] == "ready"
    assert session["stream_path"].endswith(".m4a")


def test_music_only_playback_announces_an_audio_content_type(tmp_path: Path) -> None:
    """An audio-only WebM track is not announced as a video."""
    opus = MediaFormat(
        format_id="251",
        kind=MediaKind.AUDIO_ONLY,
        ext="webm",
        url="https://example.test/251.webm",
        acodec="opus",
        abr=160,
    )
    streaming = StreamService(
        registry=_FakeRegistry(media_info(opus)),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open("https://example.test/watch", audio_only=True)

    assert session["mode"] == "proxy"
    assert session["content_type"] == "audio/webm"


def test_music_only_playback_never_uses_the_video_url(tmp_path: Path) -> None:
    """The selected upstream address is the audio track, not the picture."""
    info = media_info(combined(1080), audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open("https://example.test/watch", audio_only=True)
    upstream = streaming.get(session["session_id"]).upstream_url

    assert upstream == "https://example.test/140.m4a"
    assert "18.mp4" not in (upstream or "")


def test_music_only_playback_needs_an_audio_track(tmp_path: Path) -> None:
    """A source with no sound cannot be played in music-only mode."""
    info = media_info(combined(360))
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    with pytest.raises(SourceError):
        streaming.open("https://example.test/watch", audio_only=True)


def test_a_compatible_audio_track_is_played_without_a_re_encode(tmp_path: Path) -> None:
    """AAC in an M4A file can be relayed exactly as the source sent it."""
    streaming = service(tmp_path, "aac")

    assert streaming._browser_can_play_audio(audio_only())
    assert not streaming._browser_can_play_audio(audio_only(160.0, "opus"))


def test_music_only_playback_refuses_a_combined_format(tmp_path: Path) -> None:
    """A combined track can never be mistaken for an audio-only source."""
    info = media_info(combined(1080), audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    with pytest.raises(VyDrillError) as caught:
        streaming.open(
            "https://example.test/watch",
            audio_only=True,
            format_id="18",
        )

    assert caught.value.code == "INPUT_INVALID_OPTION"


def test_music_only_playback_ignores_a_non_audio_only_classification(
    tmp_path: Path,
) -> None:
    """The invariant depends on the track itself, not on an adapter's label."""
    ambiguous = MediaFormat(
        format_id="141",
        kind=MediaKind.AUDIO,
        ext="m4a",
        url="https://example.test/141.m4a",
        acodec="mp4a.40.2",
        abr=96,
    )
    info = media_info(ambiguous, audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open("https://example.test/watch", audio_only=True)

    assert session["format_id"] == "140"


def test_an_audio_live_session_knows_its_type_before_it_is_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bridge must not label fragmented MP4 bytes with the source type."""
    info = media_info(audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )
    observed: dict[str, str] = {}

    def capture(session, audio, media, adapter, **kwargs):
        observed["ext"] = session.ext
        observed["content_type"] = session.content_type

    monkeypatch.setattr(streaming, "_start_audio", capture)

    session = streaming.open(
        "https://example.test/watch",
        audio_only=True,
        audio_enhance="normalise",
    )

    assert session["status"] == "preparing"
    assert observed == {"ext": "mp4", "content_type": "audio/mp4"}


# -- the live plan -----------------------------------------------------------


def test_an_mp4_pair_is_copied_rather_than_re_encoded(tmp_path: Path) -> None:
    """H.264 and AAC need no re-encoding, so the copy is instant."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720), audio_only()
    )
    assert plan == ["-c:v", "copy", "-c:a", "copy"]


def test_a_pair_a_browser_cannot_play_is_re_encoded(tmp_path: Path) -> None:
    """VP9 video and Opus audio are re-encoded into something playable."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(1080, vcodec="vp09.00.40.08"), audio_only(160.0, "opus")
    )
    assert plan is not None
    assert plan[:2] == ["-c:v", "libx264"]
    assert "aac" in plan


def test_a_pair_the_build_cannot_carry_has_no_plan(tmp_path: Path) -> None:
    """Without the encoders there is nothing to join the streams with."""
    assert service(tmp_path)._live_plan(
        video_only(1080, vcodec="vp09.00.40.08"), audio_only(160.0, "opus")
    ) is None


# -- the enhanced audio --------------------------------------------------------


def test_the_sound_is_re_encoded_when_the_loudness_is_levelled(tmp_path: Path) -> None:
    """A copied stream cannot be filtered, so the sound has to be re-encoded."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720),
        audio_only(),
        audio_enhance="normalise",
        audio_bitrate="320",
    )
    assert plan is not None
    assert plan[:2] == ["-c:v", "copy"]
    assert plan[plan.index("-c:a") + 1] == "aac"
    assert plan[plan.index("-b:a") + 1] == "320k"
    assert plan[plan.index("-af") + 1] == "loudnorm=I=-14:TP=-1.5:LRA=11"


def test_a_combined_stream_is_levelled_too(tmp_path: Path) -> None:
    """A combined stream carries its own sound, and that sound is levelled."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        combined(720),
        None,
        audio_enhance="normalise",
        audio_bitrate="256",
    )
    assert plan is not None
    assert plan[plan.index("-c:a") + 1] == "aac"
    assert plan[plan.index("-b:a") + 1] == "256k"
    assert "-af" in plan


def test_the_rate_the_source_carried_is_kept(tmp_path: Path) -> None:
    """The loudness filter leaves its output at twice the rate it measured at.

    Left alone, the stream would carry audio at a rate it never had, which
    costs bandwidth and adds nothing at all.
    """
    track = audio_only()
    track.asr = 48000
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720),
        track,
        audio_enhance="normalise",
        audio_bitrate="320",
    )
    assert plan is not None
    assert plan[plan.index("-ar") + 1] == "48000"


def test_the_sound_is_copied_when_nothing_was_asked_for(tmp_path: Path) -> None:
    """Copying the bytes is instant and loses nothing."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(video_only(720), audio_only())
    assert plan == ["-c:v", "copy", "-c:a", "copy"]


def test_a_source_that_already_carries_the_rate_is_left_alone(tmp_path: Path) -> None:
    """Re-encoding a track that is already at the rate asked for gains nothing."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720),
        audio_only(abr=320.0),
        audio_enhance=None,
        audio_bitrate="320",
    )
    assert plan == ["-c:v", "copy", "-c:a", "copy"]


def test_a_rate_the_source_does_not_carry_forces_a_re_encode(tmp_path: Path) -> None:
    """The user asked for a rate the source does not have, so it is produced."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720),
        audio_only(abr=130.0),
        audio_enhance=None,
        audio_bitrate="320",
    )
    assert plan is not None
    assert plan[plan.index("-c:a") + 1] == "aac"
    assert plan[plan.index("-b:a") + 1] == "320k"


def test_an_unknown_rate_falls_back_to_the_default(tmp_path: Path) -> None:
    """A bad value must never make the writer fail."""
    from vydrill_engine.streaming.stream_service import _stream_bitrate

    assert _stream_bitrate("320") == "320k"
    assert _stream_bitrate("999") == "320k"
    assert _stream_bitrate(None) == "320k"
    assert _stream_bitrate("") == "320k"


def test_the_session_says_that_the_sound_was_levelled(tmp_path: Path) -> None:
    """The interface tells the user what it is listening to."""
    info = media_info(combined(360))
    registry = _FakeRegistry(info)
    streams = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    payload = streams.open(
        "https://example.test/watch",
        audio_enhance="normalise",
        audio_bitrate="320",
    )

    assert payload["audio_enhance"] == "normalise"
    assert payload["audio_bitrate"] == "320"


# -- format selection --------------------------------------------------------


def test_the_higher_resolution_wins_when_it_can_be_joined_as_it_arrives(
    tmp_path: Path,
) -> None:
    """The old choice — quality or an immediate start — is gone.

    A source that keeps the video and the audio apart used to force a
    choice between the two. Joining them while they arrive means the
    higher resolution wins and playback still begins in seconds.
    """
    info = media_info(combined(360), video_only(720), audio_only())
    chosen, audio, selector = service(tmp_path, "libx264", "aac")._choose_format(
        info, format_id=None, max_height=720
    )
    assert chosen is not None and chosen.height == 720
    assert audio is not None
    assert selector == "136+140"


def test_a_combined_stream_is_used_when_nothing_better_fits(tmp_path: Path) -> None:
    """At 360p the combined stream is as good as the separate ones, and simpler."""
    info = media_info(combined(360), video_only(360, format_id="134"), audio_only())
    chosen, audio, selector = service(tmp_path, "libx264", "aac")._choose_format(
        info, format_id=None, max_height=360
    )
    assert chosen is not None and chosen.height == 360
    assert chosen.kind == MediaKind.VIDEO
    assert audio is None
    assert selector == "18"


def test_a_combined_stream_is_used_when_the_pair_cannot_be_joined(
    tmp_path: Path,
) -> None:
    """Without the encoders the combined stream starts at once instead."""
    info = media_info(combined(360), video_only(720), audio_only(160.0, "opus"))
    chosen, audio, _ = service(tmp_path)._choose_format(
        info, format_id=None, max_height=720
    )
    assert chosen is not None and chosen.kind == MediaKind.VIDEO
    assert audio is None


def test_a_progressive_stream_is_preferred_over_hls_at_the_same_quality(
    tmp_path: Path,
) -> None:
    """The default must not select the HLS copy path when an equal MP4 exists."""
    info = media_info(
        video_only(720, format_id="232", protocol="m3u8_native"),
        video_only(720, format_id="136", protocol="https"),
        audio_only(),
    )

    chosen, audio, selector = service(tmp_path, "libx264", "aac")._choose_format(
        info, format_id=None, max_height=720
    )

    assert chosen is not None
    assert chosen.format_id == "136"
    assert audio is not None
    assert selector == "136+140"


def test_an_explicit_hls_stream_is_re_encoded_instead_of_copied(
    tmp_path: Path,
) -> None:
    """Copying HLS into a fragmented MP4 can omit the H.264 parameter sets."""
    hls = video_only(720, format_id="232", protocol="m3u8_native")

    plan = service(tmp_path, "libx264", "aac")._live_plan(hls, audio_only())

    assert plan is not None
    assert plan[:2] == ["-c:v", "libx264"]
    assert "-c:a" in plan


def test_an_explicit_selection_is_honoured(tmp_path: Path) -> None:
    """The user picks a quality, and that quality is the one that plays."""
    info = media_info(combined(360), video_only(720), video_only(1080, format_id="312"), audio_only())
    chosen, audio, _ = service(tmp_path, "libx264", "aac")._choose_format(
        info, format_id="312", max_height=720
    )
    assert chosen is not None and chosen.height == 1080
    assert audio is not None


def test_an_unknown_selection_is_refused(tmp_path: Path) -> None:
    from vydrill_engine.domain.errors import VyDrillError

    info = media_info(combined(360))
    with pytest.raises(VyDrillError):
        service(tmp_path)._choose_format(info, format_id="nope", max_height=720)


# -- old WebView compatibility ------------------------------------------------


def test_legacy_playback_uses_a_safe_progressive_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 720p60 Main-profile stream is replaced by a 360p30 compatible one."""
    info = media_info(
        video_only(720, "avc1.4D4020", "298", fps=60),
        video_only(360, "avc1.4D401E", "134", fps=30),
        audio_only(),
    )
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )
    observed: dict[str, object] = {}

    def capture(session, video, audio, media, adapter, **kwargs):
        observed["video"] = video.format_id
        observed["fragmented"] = kwargs.get("fragmented")
        observed["legacy"] = kwargs.get("legacy")

    monkeypatch.setattr(streaming, "_start_live", capture)
    payload = streaming.open(
        "https://example.test/watch",
        format_id="298",
        max_height=720,
        legacy_playback=True,
    )

    assert payload["format_id"] == "134"
    assert payload["mode"] == "prepare"
    assert payload["status"] == "preparing"
    assert observed == {
        "video": "134",
        "fragmented": False,
        "legacy": True,
    }


def test_legacy_playback_prefers_progressive_over_hls_at_the_same_quality(
    tmp_path: Path,
) -> None:
    """The compatibility writer must not choose its corrupt HLS copy path."""
    info = media_info(
        video_only(360, format_id="232", fps=30, protocol="m3u8_native"),
        video_only(360, format_id="134", fps=30, protocol="https"),
        audio_only(),
    )

    chosen, audio, _ = service(tmp_path, "libx264", "aac")._choose_legacy_format(
        info, format_id=None, max_height=720
    )

    assert chosen.format_id == "134"
    assert audio is not None


def test_legacy_playback_copies_a_safe_h264_aac_pair(tmp_path: Path) -> None:
    """No re-encode is needed for the conservative H.264/AAC profile."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(360, "avc1.4D401E", fps=30),
        audio_only(),
        legacy=True,
    )

    assert plan == ["-c:v", "copy", "-c:a", "copy"]


def test_legacy_playback_reencodes_an_incompatible_video(tmp_path: Path) -> None:
    """VP9 and 60-frame video are converted to the old decoder's profile."""
    plan = service(tmp_path, "libx264", "aac")._live_plan(
        video_only(720, "vp09.00.40.08", fps=60),
        audio_only(160.0, "opus"),
        legacy=True,
    )

    assert plan is not None
    assert plan[:2] == ["-c:v", "libx264"]
    assert "-profile:v" in plan
    assert plan[plan.index("-profile:v") + 1] == "baseline"
    assert plan[plan.index("-level:v") + 1] == "3.1"
    assert "-vf" in plan
    assert plan[plan.index("-r") + 1] == "30"
    assert plan[-2:] == ["-c:a", "aac"] or "-c:a" in plan


def test_the_legacy_quality_ceiling_is_conservative() -> None:
    """The compatibility profile is pinned to the old WebView's safe range."""
    assert LEGACY_MAX_HEIGHT == 360


# -- starting at a position --------------------------------------------------


def test_a_live_session_carries_the_position_it_starts_at(tmp_path: Path) -> None:
    """A stream opened at a position says so, so the player can show the time.

    The user changes the quality half-way through a video: the new stream
    picks up there instead of starting over, and the player needs the offset
    to put the two timelines back together.
    """
    info = media_info(video_only(720), audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    session = streaming.open(
        "https://example.test/watch", format_id="136", start_seconds=42.5
    )

    assert session["mode"] == "live"
    assert session["start_seconds"] == 42.5


def test_a_proxied_session_begins_at_the_start_of_the_source(tmp_path: Path) -> None:
    """A proxied file is served whole, so it begins at the beginning.

    The player seeks inside a complete file by itself; the offset would
    only shift the timeline away from the media that is being served.
    """
    info = media_info(combined(360))
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open(
        "https://example.test/watch", format_id="18", start_seconds=42.5
    )

    assert session["mode"] == "proxy"
    assert session["start_seconds"] == 0.0
    assert session["status"] == "ready"


def test_a_direct_file_with_unknown_codecs_can_be_relayed(tmp_path: Path) -> None:
    """A direct source is playable even when its codecs were not probed."""
    streaming = StreamService(
        registry=_FakeRegistry(media_info(direct_video())),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    session = streaming.open("https://example.test/direct.mp4")

    assert session["mode"] == "proxy"
    assert session["status"] == "ready"
    assert streaming.get(session["session_id"]).upstream_url == (
        "https://example.test/mp4.mp4"
    )


def test_a_direct_file_is_prepared_for_an_old_webview(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chromium 37 gets a conservative copy instead of the unknown source."""
    streaming = StreamService(
        registry=_FakeRegistry(media_info(direct_video())),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )
    captured: dict[str, object] = {}

    def capture_live(session, chosen, audio, info, adapter, **kwargs):
        captured["chosen"] = chosen
        captured["audio"] = audio
        captured["kwargs"] = kwargs

    monkeypatch.setattr(streaming, "_start_live", capture_live)

    session = streaming.open(
        "https://example.test/direct.mp4",
        legacy_playback=True,
    )

    assert session["mode"] == "prepare"
    assert session["status"] == "preparing"
    assert captured["chosen"] is not None
    assert captured["audio"] is None
    assert captured["kwargs"] == {
        "max_height": 720,
        "audio_enhance": None,
        "audio_bitrate": None,
        "fragmented": False,
        "legacy": True,
    }


def test_a_position_past_the_end_of_the_source_is_clamped(tmp_path: Path) -> None:
    """There is nothing to play past the end of the source."""
    info = media_info(video_only(720), audio_only())
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    session = streaming.open(
        "https://example.test/watch", format_id="136", start_seconds=10_000
    )

    assert session["start_seconds"] < info.duration


def test_the_live_writer_seeks_to_the_position(tmp_path: Path) -> None:
    """The writer starts at the position instead of fetching what came before."""
    info = media_info(video_only(720), audio_only())

    arguments = service(tmp_path)._input_arguments(video_only(720), info, 30.0)

    assert "-ss" in arguments
    assert arguments[arguments.index("-ss") + 1] == "30.000"


def test_a_stream_that_starts_at_the_beginning_does_not_seek(tmp_path: Path) -> None:
    """The ordinary case carries no seek at all."""
    info = media_info(video_only(720), audio_only())
    arguments = service(tmp_path)._input_arguments(video_only(720), info)

    assert "-ss" not in arguments



# -- the address the source hands out -----------------------------------------


def test_a_stream_asks_for_an_address_another_program_may_open(tmp_path: Path) -> None:
    """The address FFmpeg is about to read has to be one it may open.

    Some sources hand out addresses that only their own extractor may open,
    and those are refused by the CDN with "403 Forbidden" the moment
    anything else tries. The stream therefore asks for the kind of address
    that can be read.
    """
    info = media_info(combined(360))
    registry = _FakeRegistry(info)
    streaming = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
    )

    streaming.open("https://example.test/watch", format_id="18")

    assert registry.adapter.playback_asked_for


def test_a_refused_address_is_extracted_afresh(tmp_path: Path) -> None:
    """An address the source refuses is not the end of the story.

    The address has expired, or the source only lets its own extractor open
    it. Either way a fresh extraction gives a new one, and the writer gets
    a second chance before the stream is given up on.
    """
    info = media_info(video_only(720), audio_only())
    registry = _FakeRegistry(info)
    streaming = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )
    session = StreamSession(
        id="session-1",
        url="https://example.test/watch",
        title="A video",
        creator=None,
        thumbnail=None,
        duration=600,
        format_id="136",
        quality_label="720p",
        ext="mp4",
        content_type="video/mp4",
    )

    refreshed = streaming._refresh_for_retry(session, registry.adapter, 1080)

    assert refreshed is not None
    video, audio, fresh_info = refreshed
    assert video.format_id == "136"
    assert audio is not None
    assert fresh_info is not None
    # The address is fetched again, because the old one was refused.
    assert registry.adapter.playback_asked_for


@pytest.mark.parametrize(
    ("formats", "options", "expected_selector", "expected_kwargs"),
    [
        ([combined(360)], {}, "18", {}),
        ([video_only(720), audio_only()], {}, "136+140", {}),
        ([audio_only()], {"audio_only": True}, "140", {"audio_only": True}),
        (
            [audio_only()],
            {"audio_only": True, "legacy_playback": True},
            "140",
            {"audio_only": True, "legacy": True},
        ),
        ([combined(360)], {"legacy_playback": True}, "18", {"legacy": True}),
    ],
)
def test_extractor_only_media_is_fetched_by_ytdlp_instead_of_being_relayed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    formats: list[MediaFormat],
    options: dict[str, object],
    expected_selector: str,
    expected_kwargs: dict[str, object],
) -> None:
    """A runtime-produced address must be fetched by the extractor that owns it."""
    info = media_info(*formats)
    info.raw["_vydrill_extractor_only"] = True
    streaming = StreamService(
        registry=_FakeRegistry(info),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )
    prepared: list[tuple[StreamSession, str, dict[str, object]]] = []

    def capture_prepare(session, adapter, selector, **kwargs):
        prepared.append((session, selector, kwargs))

    def unexpected_writer(*args, **kwargs):
        pytest.fail("extractor-only media must not be handed to FFmpeg or the bridge")

    monkeypatch.setattr(streaming, "_start_prepare", capture_prepare)
    monkeypatch.setattr(streaming, "_start_live", unexpected_writer)
    monkeypatch.setattr(streaming, "_start_audio", unexpected_writer)

    payload = streaming.open("https://example.test/watch", **options)

    assert payload["mode"] == "prepare"
    assert payload["status"] == "preparing"
    assert len(prepared) == 1
    session, selector, kwargs = prepared[0]
    assert session.upstream_url is None
    assert selector == expected_selector
    for name, value in expected_kwargs.items():
        assert kwargs.get(name) == value


def test_legacy_audio_preparation_is_always_aac_in_an_mp4(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chromium 37 must not be handed an Opus or WebM audio source."""
    streaming = service(tmp_path, "aac")
    streaming.cache_dir.mkdir(parents=True, exist_ok=True)
    produced = tmp_path / "source.webm"
    produced.write_bytes(b"source audio")
    session = StreamSession(
        id="session-audio",
        url="https://example.test/watch",
        title="Music",
        ext="webm",
        content_type="audio/webm",
    )
    captured: dict[str, object] = {}

    class _CompletedProcess:
        returncode = 0
        stderr = io.BytesIO(b"")

        def poll(self) -> int:
            return 0

    def fake_popen(command, **_kwargs):
        captured["command"] = command
        return _CompletedProcess()

    monkeypatch.setattr(streaming, "_ffmpeg_path", lambda: "/ffmpeg")
    monkeypatch.setattr(
        "vydrill_engine.streaming.stream_service.subprocess.Popen",
        fake_popen,
    )

    result = streaming._make_legacy_compatible(
        session,
        produced,
        audio_only=True,
    )

    command = captured["command"]
    assert isinstance(command, list)
    assert command[command.index("-map") + 1] == "0:a:0"
    assert command[command.index("-c:a") + 1] == "aac"
    assert "-vn" in command
    assert "-c:v" not in command
    assert result.suffix == ".mp4"
    assert result.name.endswith("-legacy-audio.mp4")


def test_a_refused_address_is_not_refreshed_when_the_item_is_gone(tmp_path: Path) -> None:
    """A retry that cannot find the item again is not attempted."""

    class _GoneAdapter:
        def discover_for_playback(self, url: str, *, cancel_event=None) -> MediaInfo:
            raise RuntimeError("the item is gone")

    streaming = StreamService(
        registry=_FakeRegistry(media_info(video_only(720), audio_only())),  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )
    session = StreamSession(
        id="session-1",
        url="https://example.test/watch",
        title="A video",
        creator=None,
        thumbnail=None,
        duration=600,
        format_id="136",
        quality_label="720p",
        ext="mp4",
        content_type="video/mp4",
    )

    assert streaming._refresh_for_retry(session, _GoneAdapter(), 1080) is None


def test_a_refusal_is_recognised_as_a_refusal() -> None:
    """The writer's complaint is understood as "try again"."""
    assert _is_access_denied("Server returned 403 Forbidden (access denied)")
    assert _is_access_denied("HTTP error 403")
    assert not _is_access_denied("No such file or directory")


# -- the extraction is not fetched twice ---------------------------------------


class _CountingAdapter(_FakeAdapter):
    """An adapter that counts how often it was asked for the item."""

    def __init__(self, info: MediaInfo) -> None:
        super().__init__(info)
        self.extractions = 0

    def discover_for_playback(self, url: str, *, cancel_event=None) -> MediaInfo:
        self.extractions += 1
        return super().discover_for_playback(url, cancel_event=cancel_event)


class _CountingRegistry:
    """A registry that hands out one counting adapter."""

    def __init__(self, info: MediaInfo) -> None:
        self.adapter = _CountingAdapter(info)

    def resolve(self, url: str) -> _CountingAdapter:
        return self.adapter


def test_looking_at_an_item_and_playing_it_uses_one_extraction(tmp_path: Path) -> None:
    """The second step of the screen must not fetch what the first one fetched.

    Looking at a video and then pressing Play are two steps that happen one
    after the other, and the second one needs the very same extraction. The
    source is asked once, which is the difference between a stream that
    starts at once and one that starts after a second round trip.
    """
    info = media_info(video_only(720), audio_only())
    registry = _CountingRegistry(info)
    streaming = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    streaming.discover_for_playback("https://example.test/watch")
    streaming.open("https://example.test/watch", format_id="136")

    assert registry.adapter.extractions == 1


def test_a_refused_address_is_extracted_afresh_even_though_one_is_remembered(
    tmp_path: Path,
) -> None:
    """The remembered address is the one that was refused.

    Handing it out again would fail in exactly the same way, so the retry
    has to fetch a new one.
    """
    info = media_info(video_only(720), audio_only())
    registry = _CountingRegistry(info)
    streaming = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    streaming.discover_for_playback("https://example.test/watch")
    streaming._playback_info("https://example.test/watch", registry.adapter, fresh=True)

    assert registry.adapter.extractions == 2


def test_the_item_is_remembered_under_its_own_address_too(tmp_path: Path) -> None:
    """A link that carries a playlist points at the video in another way.

    The player asks for the item's own address, so the extraction has to be
    remembered under that one as well.
    """
    info = media_info(video_only(720), audio_only())
    registry = _CountingRegistry(info)
    streaming = StreamService(
        registry=registry,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        capabilities=_Snapshot("libx264", "aac"),
    )

    streaming.discover_for_playback("https://example.test/watch?v=one&list=three")
    streaming.discover_for_playback(info.url)

    assert registry.adapter.extractions == 1
