"""Tests for the FFmpeg/FFprobe media layer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from vydrill_engine.domain.errors import MediaProcessError, OutputVerificationError
from vydrill_engine.media.capabilities import probe_capabilities
from vydrill_engine.media.probe import MediaProbeService
from vydrill_engine.media.process import MediaProcessService, redact
from vydrill_engine.media.verify import OutputVerifier
from vydrill_engine.platform.binaries import BinaryManager

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/FFprobe are not installed",
)


@pytest.fixture()
def binaries() -> BinaryManager:
    return BinaryManager()


@pytest.fixture()
def media_file(tmp_path: Path) -> Path:
    """Generate a small test video with a tone using FFmpeg."""
    target = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(target),
        ],
        check=True,
        capture_output=True,
    )
    return target


@pytest.fixture()
def audio_file(tmp_path: Path) -> Path:
    """Generate a small audio-only test file using FFmpeg."""
    target = tmp_path / "sample.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:a",
            "aac",
            str(target),
        ],
        check=True,
        capture_output=True,
    )
    return target


@pytest.fixture()
def subtitle_only_file(tmp_path: Path) -> Path:
    """A probe-readable file that carries no audio and no video stream."""
    target = tmp_path / "sample.srt"
    target.write_text("1\n00:00:00,000 --> 00:00:02,000\nhello\n\n", encoding="utf-8")
    return target


# -- capabilities -----------------------------------------------------------


def test_capabilities_are_discovered(binaries: BinaryManager) -> None:
    snapshot = probe_capabilities(binaries)
    assert snapshot.available
    assert snapshot.version
    assert "libx264" in snapshot.encoders
    assert "mp4" in snapshot.muxers


def test_capability_lookup_helpers(binaries: BinaryManager) -> None:
    snapshot = probe_capabilities(binaries)
    assert snapshot.has_encoder("libx264")
    assert not snapshot.has_encoder("definitely-not-an-encoder")
    assert snapshot.has_muxer("matroska")


# -- probe ------------------------------------------------------------------


def test_probe_reads_a_video(binaries: BinaryManager, media_file: Path) -> None:
    probe = MediaProbeService(binaries).probe(media_file)
    assert probe.width == 320
    assert probe.height == 240
    assert probe.duration is not None
    assert probe.duration == pytest.approx(2.0, abs=0.3)
    assert len(probe.video_streams) == 1
    assert len(probe.audio_streams) == 1
    assert probe.size_bytes and probe.size_bytes > 0


def test_probe_rejects_missing_file(binaries: BinaryManager, tmp_path: Path) -> None:
    from vydrill_engine.domain.errors import MediaError

    with pytest.raises(MediaError):
        MediaProbeService(binaries).probe(tmp_path / "nope.mp4")


# -- process ----------------------------------------------------------------


def test_remux_produces_a_playable_file(
    binaries: BinaryManager, media_file: Path, tmp_path: Path
) -> None:
    service = MediaProcessService(binaries)
    target = tmp_path / "remuxed.mkv"
    args = service.build_remux_args(binaries.ffmpeg_path(), str(media_file), str(target))

    result = service.run(args)
    assert result.ok, result.stderr[-500:]
    assert target.exists()

    probe = MediaProbeService(binaries).probe(target)
    assert probe.height == 240


def test_transcode_changes_resolution(
    binaries: BinaryManager, media_file: Path, tmp_path: Path
) -> None:
    service = MediaProcessService(binaries)
    target = tmp_path / "small.mp4"
    args = service.build_transcode_args(
        binaries.ffmpeg_path(),
        str(media_file),
        str(target),
        video_codec="libx264",
        video_height=120,
        crf=30,
    )
    result = service.run(args)
    assert result.ok, result.stderr[-500:]

    probe = MediaProbeService(binaries).probe(target)
    assert probe.height == 120


def test_audio_extraction(binaries: BinaryManager, media_file: Path, tmp_path: Path) -> None:
    service = MediaProcessService(binaries)
    target = tmp_path / "audio.mp3"
    args = service.build_audio_extract_args(
        binaries.ffmpeg_path(), str(media_file), str(target), audio_codec="libmp3lame"
    )
    result = service.run(args)
    assert result.ok, result.stderr[-500:]
    assert target.exists()

    probe = MediaProbeService(binaries).probe(target)
    assert len(probe.audio_streams) == 1
    assert not probe.video_streams


def test_merge_combines_video_and_audio(
    binaries: BinaryManager, media_file: Path, tmp_path: Path
) -> None:
    """Split the sample into separate streams, then merge them back."""
    service = MediaProcessService(binaries)
    video_only = tmp_path / "v.mp4"
    audio_only = tmp_path / "a.m4a"

    split = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(media_file),
            "-map",
            "0:v",
            "-c:v",
            "copy",
            str(video_only),
        ],
        check=True,
        capture_output=True,
    )
    assert split.returncode == 0
    split = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(media_file),
            "-map",
            "0:a",
            "-c:a",
            "copy",
            str(audio_only),
        ],
        check=True,
        capture_output=True,
    )
    assert split.returncode == 0

    merged = tmp_path / "merged.mp4"
    args = service.build_merge_args(
        binaries.ffmpeg_path(), str(video_only), str(audio_only), str(merged)
    )
    result = service.run(args)
    assert result.ok, result.stderr[-500:]

    probe = MediaProbeService(binaries).probe(merged)
    assert len(probe.video_streams) == 1
    assert len(probe.audio_streams) == 1


def test_cancellation_stops_the_process(
    binaries: BinaryManager, media_file: Path, tmp_path: Path
) -> None:
    import threading

    service = MediaProcessService(binaries)
    target = tmp_path / "cancelled.mp4"
    args = service.build_transcode_args(
        binaries.ffmpeg_path(),
        str(media_file),
        str(target),
        video_codec="libx264",
        preset="veryslow",
        video_height=1080,
    )

    cancel = threading.Event()
    threading.Timer(0.4, cancel.set).start()

    with pytest.raises(MediaProcessError):
        service.run(args, cancel_event=cancel)


def test_arguments_are_lists_not_strings(binaries: BinaryManager) -> None:
    service = MediaProcessService(binaries)
    args = service.build_remux_args("ffmpeg", "in.mp4", "out.mkv")
    assert isinstance(args, list)
    assert all(isinstance(a, str) for a in args)


# -- verification -----------------------------------------------------------


def test_verifier_accepts_a_good_file(binaries: BinaryManager, media_file: Path) -> None:
    verifier = OutputVerifier(MediaProbeService(binaries))
    probe = verifier.verify(media_file, expected_duration=2.0)
    assert probe.height == 240


def test_verifier_rejects_empty_file(binaries: BinaryManager, tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    verifier = OutputVerifier(MediaProbeService(binaries))
    with pytest.raises(OutputVerificationError):
        verifier.verify(empty)


def test_verifier_rejects_missing_file(binaries: BinaryManager, tmp_path: Path) -> None:
    verifier = OutputVerifier(MediaProbeService(binaries))
    with pytest.raises(OutputVerificationError):
        verifier.verify(tmp_path / "missing.mp4")


def test_verifier_rejects_duration_mismatch(binaries: BinaryManager, media_file: Path) -> None:
    verifier = OutputVerifier(MediaProbeService(binaries))
    with pytest.raises(OutputVerificationError):
        verifier.verify(media_file, expected_duration=600.0, duration_tolerance=2.0)


def test_verifier_accepts_an_audio_only_file_when_no_video_is_expected(
    binaries: BinaryManager, audio_file: Path
) -> None:
    """An audio-only download must not be rejected for missing a video track."""
    verifier = OutputVerifier(MediaProbeService(binaries))
    probe = verifier.verify(audio_file, expect_video=False, expect_audio=True)
    assert not probe.video_streams
    assert len(probe.audio_streams) == 1


def test_verifier_rejects_an_audio_only_file_when_video_is_expected(
    binaries: BinaryManager, audio_file: Path
) -> None:
    verifier = OutputVerifier(MediaProbeService(binaries))
    with pytest.raises(OutputVerificationError, match="no video stream"):
        verifier.verify(audio_file, expect_video=True, expect_audio=True)


def test_verifier_accepts_any_media_stream_for_an_unknown_selection(
    binaries: BinaryManager, audio_file: Path
) -> None:
    """A raw selector may resolve to audio-only, video-only or a merged file."""
    verifier = OutputVerifier(MediaProbeService(binaries))
    probe = verifier.verify(audio_file, expect_video=False, expect_audio=False)
    assert len(probe.audio_streams) == 1


def test_verifier_requires_at_least_one_media_stream(
    binaries: BinaryManager, subtitle_only_file: Path
) -> None:
    """A file without any media stream is never a valid download result."""
    verifier = OutputVerifier(MediaProbeService(binaries))
    with pytest.raises(OutputVerificationError, match="no media stream"):
        verifier.verify(subtitle_only_file, expect_video=False, expect_audio=False)


def test_sha256_is_stable(tmp_path: Path) -> None:
    from vydrill_engine.media.verify import OutputVerifier

    target = tmp_path / "data.bin"
    target.write_bytes(b"vydrill" * 1000)
    first = OutputVerifier.sha256(target)
    second = OutputVerifier.sha256(target)
    assert first == second
    assert len(first) == 64


# -- redaction --------------------------------------------------------------


def test_redaction_removes_secrets() -> None:
    assert "SECRETTOKEN" not in redact("Authorization: Bearer SECRETTOKEN")
    assert "password=hunter2" not in redact("https://x.com/a?password=hunter2&b=1")
    assert "SECRET" not in redact("cookie: SECRET")
