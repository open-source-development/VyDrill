"""Tests for the FFmpeg/FFprobe media layer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from vydrill_engine.domain.errors import MediaProcessError, OutputVerificationError
from vydrill_engine.media.capabilities import (
    CapabilitySnapshot,
    probe_audio_bitrates,
    probe_capabilities,
)
from vydrill_engine.media.formats import (
    AUDIO_BITRATE_LADDERS,
    AUDIO_OUTPUT_FORMATS,
    available_audio_formats,
)
from vydrill_engine.media.probe import MediaProbeService
from vydrill_engine.media.process import (
    MediaProcessService,
    ProgressReader,
    audio_filter_for,
    bitrate_argument,
    redact,
)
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


# -- audio bitrates ----------------------------------------------------------


def test_a_bare_bitrate_is_read_as_kilobits() -> None:
    """FFmpeg reads a bare number as bits per second.

    The catalogue keeps the rates as plain numbers, so the unit has to be
    added before they reach FFmpeg — otherwise every requested rate turns
    into a few hundred bits per second and the encoder clamps it to its
    own minimum.
    """
    assert bitrate_argument("320") == "320k"
    assert bitrate_argument("640") == "640k"
    assert bitrate_argument("192.5") == "192.5k"
    # A rate that already carries a unit is left alone.
    assert bitrate_argument("320k") == "320k"
    assert bitrate_argument("8M") == "8M"
    assert bitrate_argument("") is None
    assert bitrate_argument(None) is None


def test_the_requested_bitrate_reaches_ffmpeg(
    binaries: BinaryManager, media_file: Path, tmp_path: Path
) -> None:
    """The rate the user picked is the rate that is encoded."""
    service = MediaProcessService(binaries)
    target = tmp_path / "loud.mp3"
    args = service.build_audio_extract_args(
        binaries.ffmpeg_path(),
        str(media_file),
        str(target),
        audio_codec="libmp3lame",
        audio_bitrate="320",
    )
    assert "-b:a" in args
    assert args[args.index("-b:a") + 1] == "320k"

    result = service.run(args)
    assert result.ok, result.stderr[-500:]
    probe = MediaProbeService(binaries).probe(target)
    assert probe.audio_streams


def test_the_audio_ladder_never_exceeds_the_codecs_ceiling() -> None:
    """MP3 tops out at 320 kbps; there is no such thing as a 640 kbps MP3."""
    assert AUDIO_OUTPUT_FORMATS["mp3"]["max_bitrate"] == "320"
    assert "640" not in AUDIO_OUTPUT_FORMATS["mp3"]["bitrates"]
    # The formats that can carry more do offer it.
    assert "640" in AUDIO_OUTPUT_FORMATS["wma"]["bitrates"]
    assert "320" in AUDIO_OUTPUT_FORMATS["m4a"]["bitrates"]
    # The lossless formats are the genuine enhancement.
    assert AUDIO_OUTPUT_FORMATS["flac"]["lossless"]
    assert AUDIO_OUTPUT_FORMATS["wav"]["lossless"]


def test_the_bitrate_ladder_is_trimmed_to_what_the_build_delivers() -> None:
    """An encoder that has reached its ceiling must not be offered above it."""
    snapshot = CapabilitySnapshot(
        available=True,
        encoders={"libmp3lame", "aac"},
        muxers={"mp3", "ipod"},
    )
    # The build reaches 320 kbps with MP3 and only 192 kbps with AAC.
    snapshot.audio_bitrates = {"libmp3lame": 320, "aac": 192}

    formats = available_audio_formats(snapshot)
    assert formats["mp3"]["bitrates"] == ["128", "192", "256", "320"]
    assert formats["m4a"]["bitrates"] == ["128", "192"]
    assert formats["m4a"]["max_bitrate"] == "192"
    # A default the build cannot reach falls back to the highest it can.
    assert formats["m4a"]["default_bitrate"] == "192"


def test_an_unmeasured_encoder_keeps_the_catalogue_ladder() -> None:
    """Without a measurement the catalogue stands rather than being emptied."""
    snapshot = CapabilitySnapshot(
        available=True,
        encoders={"libmp3lame"},
        muxers={"mp3"},
    )
    formats = available_audio_formats(snapshot)
    assert formats["mp3"]["bitrates"] == ["128", "192", "256", "320"]


def test_the_probe_measures_the_real_ceiling(binaries: BinaryManager) -> None:
    """The measured ceiling is a rate the build really delivers."""
    measured = probe_audio_bitrates(
        str(binaries.ffmpeg_path()),
        {"libmp3lame": AUDIO_BITRATE_LADDERS["libmp3lame"]},
    )
    ceiling = measured.get("libmp3lame")
    assert ceiling is not None
    # MP3 cannot go beyond 320 kbps, and a build with libmp3lame reaches it.
    assert 128 <= ceiling <= 320
    assert ceiling in AUDIO_BITRATE_LADDERS["libmp3lame"]["rates"]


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
    started: list[subprocess.Popen[bytes]] = []

    def cancel_while_running(process: subprocess.Popen[bytes]) -> None:
        """Ask for the cancellation as soon as FFmpeg is running.

        The request is made from the start callback rather than from a timer,
        so the test does not depend on how quickly the machine encodes: the
        cancellation is always seen while the process is still alive.
        """
        started.append(process)
        cancel.set()

    with pytest.raises(MediaProcessError) as error:
        service.run(args, cancel_event=cancel, on_start=cancel_while_running)

    assert error.value.code == "MEDIA_PROCESS_CANCELLED"
    # The process really was stopped rather than left behind.
    assert started and started[0].poll() is not None


def test_arguments_are_lists_not_strings(binaries: BinaryManager) -> None:
    service = MediaProcessService(binaries)
    args = service.build_remux_args("ffmpeg", "in.mp4", "out.mkv")
    assert isinstance(args, list)
    assert all(isinstance(a, str) for a in args)


# -- the progress report ------------------------------------------------------


#: A real report, exactly as FFmpeg writes it: **one field per line**.
FFMPEG_PROGRESS = b"""frame=0
fps=0.00
stream_0_0_q=0.0
bitrate=N/A
total_size=0
out_time_us=N/A
out_time_ms=N/A
out_time=N/A
dup_frames=0
drop_frames=0
speed=N/A
progress=continue
frame=60
fps=25.00
stream_0_0_q=-1.0
bitrate= 179.1kbits/s
total_size=134091
out_time_us=5990748
out_time_ms=5990748
out_time=00:00:05.990748
dup_frames=0
drop_frames=0
speed=24.7x
progress=end
"""


def test_the_progress_report_produces_an_estimate_of_the_time_left() -> None:
    """The estimate needs the speed, and the speed arrives on its own line.

    FFmpeg writes **one field per line**, so the elapsed time and the
    speed never arrive together. A reader that only looked at the line
    that carried the elapsed time never saw a speed — and never said how
    long the work would take.
    """
    seen: list[tuple[float, float | None, float | None]] = []
    reader = ProgressReader(10.0, lambda percent, speed, eta: seen.append((percent, speed, eta)))
    for line in FFMPEG_PROGRESS.splitlines(keepends=True):
        reader.feed(line)

    etas = [eta for _, _, eta in seen if eta is not None]
    assert etas, "no estimate of the time left was ever produced"
    # 4 seconds left, at 24.7 times real time.
    assert etas[-1] == pytest.approx(4.0 / 24.7, rel=0.01)


def test_the_progress_report_reports_the_share_that_is_done() -> None:
    """The percentage comes from the elapsed time against the total."""
    seen: list[tuple[float, float | None, float | None]] = []
    reader = ProgressReader(10.0, lambda percent, speed, eta: seen.append((percent, speed, eta)))
    for line in FFMPEG_PROGRESS.splitlines(keepends=True):
        reader.feed(line)
    assert seen[-1][0] == pytest.approx(59.9, abs=0.1)


def test_the_first_report_is_ignored() -> None:
    """The first report says ``N/A`` for every field, because nothing is written yet."""
    seen: list[tuple[float, float | None, float | None]] = []
    reader = ProgressReader(10.0, lambda percent, speed, eta: seen.append((percent, speed, eta)))
    reader.feed(b"out_time_ms=N/A\n")
    reader.feed(b"speed=N/A\n")
    assert seen == []


def test_the_elapsed_time_is_read_from_the_clock_form() -> None:
    """``out_time`` carries ``HH:MM:SS.micro``, and is read as well."""
    seen: list[tuple[float, float | None, float | None]] = []
    reader = ProgressReader(100.0, lambda percent, speed, eta: seen.append((percent, speed, eta)))
    reader.feed(b"out_time=00:01:30.000000\n")
    assert seen[-1][0] == pytest.approx(90.0)


def test_a_reader_without_a_total_reports_no_estimate() -> None:
    """Without a total there is nothing to measure the progress against."""
    seen: list[tuple[float, float | None, float | None]] = []
    reader = ProgressReader(0.0, lambda percent, speed, eta: seen.append((percent, speed, eta)))
    reader.feed(b"out_time_ms=5000000\n")
    reader.feed(b"speed=10.0x\n")
    assert seen
    assert all(eta is None for _, _, eta in seen)


# -- enhancing the audio of a file --------------------------------------------


def test_the_audio_enhancement_leaves_the_picture_alone() -> None:
    """Only the sound is re-encoded; the picture is copied over byte for byte."""
    args = MediaProcessService.build_audio_enhance_args(
        "ffmpeg",
        "in.mp4",
        "out.mp4",
        audio_codec="aac",
        audio_bitrate="320",
        audio_filter="loudnorm=I=-14:TP=-1.5:LRA=11",
    )
    assert "-c:v" in args
    assert args[args.index("-c:v") + 1] == "copy"
    assert args[args.index("-c:a") + 1] == "aac"
    assert args[args.index("-b:a") + 1] == "320k"
    assert args[args.index("-af") + 1] == "loudnorm=I=-14:TP=-1.5:LRA=11"


def test_a_file_that_is_only_re_rated_still_re_encodes_the_sound() -> None:
    """A copied stream cannot be carried at a different rate."""
    args = MediaProcessService.build_audio_enhance_args(
        "ffmpeg",
        "in.mp4",
        "out.mp4",
        audio_codec="aac",
        audio_bitrate="640",
    )
    assert args[args.index("-c:a") + 1] == "aac"
    assert args[args.index("-b:a") + 1] == "640k"
    assert "-af" not in args


def test_the_rate_the_source_carried_is_kept() -> None:
    """The loudness filter leaves its output at twice the rate it measured at.

    Left alone, the file would carry audio at a rate it never had, which
    costs bandwidth and adds nothing at all.
    """
    args = MediaProcessService.build_audio_enhance_args(
        "ffmpeg",
        "in.mp4",
        "out.mp4",
        audio_codec="aac",
        audio_bitrate="320",
        audio_filter="loudnorm=I=-14:TP=-1.5:LRA=11",
        audio_sample_rate=44100,
    )
    assert args[args.index("-ar") + 1] == "44100"


def test_no_rate_is_forced_when_the_source_did_not_report_one() -> None:
    """An unknown rate must never make the writer fail."""
    args = MediaProcessService.build_audio_enhance_args(
        "ffmpeg",
        "in.mp4",
        "out.mp4",
        audio_codec="aac",
        audio_bitrate="320",
    )
    assert "-ar" not in args


def test_the_loudness_filter_is_the_streaming_target() -> None:
    """The filter is shared with the streaming services, so both sound the same."""
    assert audio_filter_for("normalise") == "loudnorm=I=-14:TP=-1.5:LRA=11"
    assert audio_filter_for(None) is None
    with pytest.raises(MediaProcessError):
        audio_filter_for("something-else")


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
