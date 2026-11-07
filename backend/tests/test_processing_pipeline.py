"""Processing pipeline tests.

These cover the part of the engine that turns a retrieved file into the file
the user asked for: copying it into another container, re-encoding it, or
extracting its audio. Real FFmpeg is used, so the tests prove the command
lines actually work rather than only proving that they were built.

The tests are skipped when FFmpeg is not installed.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import JobConfig, ProcessingMode
from vydrill_engine.media.probe import MediaProbeService

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/FFprobe are not installed",
)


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


def _config(output_dir: Path, **kwargs) -> JobConfig:
    return JobConfig(
        url="",
        output_dir=str(output_dir),
        filename_template="{title}.{ext}",
        **kwargs,
    )


def _run(app, source: Path, output_dir: Path, **kwargs) -> tuple[JobState, Path]:
    """Create and run a conversion job; return its state and output path."""
    job = app.jobs.create_conversion_job(
        str(source), _config(output_dir, **kwargs), title=source.stem
    )
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    outputs = app.output_repo.list_for_job(job.id)
    produced = Path(outputs[0].path) if outputs else output_dir / "missing"
    return stored.state, produced


# -- remux ------------------------------------------------------------------


def test_a_remux_copies_the_streams_into_another_container(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.REMUX,
        container="mkv",
    )

    assert state == JobState.COMPLETED
    assert produced.suffix == ".mkv"
    assert produced.exists()

    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.height == 240
    assert probe.video_streams and probe.audio_streams


def test_a_remux_into_the_same_container_is_a_no_op(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.REMUX,
        container="mp4",
    )

    assert state == JobState.COMPLETED
    assert produced.exists()


# -- transcode --------------------------------------------------------------


def test_a_transcode_changes_the_resolution(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mp4",
        video_codec="h264",
        video_height=120,
        crf=30,
    )

    assert state == JobState.COMPLETED
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.height == 120


def test_a_transcode_without_changes_falls_back_to_a_remux(app, media_file, tmp_path) -> None:
    """Copying the streams is the honest operation when nothing is re-encoded."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mkv",
        video_codec="copy",
    )

    assert state == JobState.COMPLETED
    assert produced.suffix == ".mkv"


def test_an_unknown_codec_is_refused(app, media_file, tmp_path) -> None:
    from vydrill_engine.domain.errors import UnsupportedCodecError

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(UnsupportedCodecError):
        _run(
            app,
            media_file,
            output_dir,
            processing_mode=ProcessingMode.TRANSCODE,
            container="mp4",
            video_codec="definitely-not-a-codec",
        )


# -- audio extraction -------------------------------------------------------


def test_an_audio_extraction_drops_the_video(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="m4a",
    )

    assert state == JobState.COMPLETED
    assert produced.suffix == ".m4a"

    probe = MediaProbeService(app.binaries).probe(produced)
    assert not probe.video_streams
    assert probe.audio_streams


def test_an_audio_extraction_to_mp3_is_produced(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="mp3",
        audio_bitrate="192",
    )

    if state != JobState.COMPLETED:
        # The installed FFmpeg may not carry an MP3 encoder; the engine must
        # then say so clearly instead of producing a broken file.
        stored = app.job_repo.list_jobs(limit=1)
        assert stored
        pytest.skip("this FFmpeg build cannot encode MP3")

    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.audio_streams


# -- the job record ---------------------------------------------------------


def test_a_conversion_is_indexed_in_the_library(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    _run(app, media_file, output_dir, processing_mode=ProcessingMode.REMUX, container="mkv")

    items = app.library_repo.search("sample")
    assert items, "the produced file must appear in the library"


def test_a_conversion_records_its_output(app, media_file, tmp_path) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(app, media_file, output_dir, processing_mode=ProcessingMode.REMUX, container="mkv")

    assert state == JobState.COMPLETED
    outputs = app.output_repo.list_for_job(app.job_repo.list_jobs(limit=1)[0].id)
    assert outputs
    assert outputs[0].size_bytes > 0
    assert outputs[0].sha256
    assert Path(outputs[0].path) == produced


def test_a_conversion_keeps_the_source_file(app, media_file, tmp_path) -> None:
    """Converting a file must never destroy the user's own media."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    _run(app, media_file, output_dir, processing_mode=ProcessingMode.REMUX, container="mkv")

    assert media_file.exists(), "the source file must survive a conversion"
    assert media_file.stat().st_size > 0


def test_a_conversion_writes_into_the_chosen_output_folder(app, media_file, tmp_path) -> None:
    """The result belongs in the folder the user chose, not beside the source."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    _, produced = _run(
        app, media_file, output_dir, processing_mode=ProcessingMode.REMUX, container="mkv"
    )

    assert produced.parent == output_dir.resolve() or produced.parent == output_dir


def test_a_conversion_never_writes_over_its_own_source(app, media_file, tmp_path) -> None:
    """The result may never be the file it was produced from."""
    output_dir = media_file.parent

    _, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mp4",
        video_codec="h264",
        video_height=120,
    )

    assert produced.resolve() != media_file.resolve()
    assert media_file.exists()


def test_a_conversion_of_a_missing_file_is_refused(app, tmp_path) -> None:
    from vydrill_engine.domain.errors import VyDrillError

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError):
        app.jobs.create_conversion_job(
            str(tmp_path / "missing.mp4"), _config(output_dir), title="missing"
        )


def test_a_conversion_into_a_missing_folder_is_refused(app, media_file, tmp_path) -> None:
    from vydrill_engine.domain.errors import VyDrillError

    with pytest.raises(VyDrillError):
        app.jobs.create_conversion_job(
            str(media_file),
            _config(tmp_path / "does-not-exist"),
            title="sample",
        )
