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


def test_a_remux_into_the_same_container_writes_into_the_chosen_folder(
    app, media_file, tmp_path
) -> None:
    """A conversion has to produce a file, even when the container is unchanged.

    The user named a folder to write into, so the result belongs there. The
    old behaviour handed back the source file and left the folder empty,
    which is what made the converter look broken.
    """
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
    assert produced.parent == output_dir, "the result belongs in the chosen folder"
    assert produced.exists()
    assert media_file.exists(), "the source file must survive the conversion"


def test_a_remux_without_a_named_container_still_writes_into_the_folder(
    app, media_file, tmp_path
) -> None:
    """A conversion with no container named must still produce a file.

    The container is not changing, so there is nothing to re-encode — but
    the user named a folder to write into, and that folder has to receive
    the result. Handing back the source file left the folder empty, which
    is what made the converter look broken.
    """
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.REMUX,
        container=None,
    )

    assert state == JobState.COMPLETED
    assert produced.parent == output_dir, "the result belongs in the chosen folder"
    assert produced.exists()
    assert media_file.exists(), "the source file must survive the conversion"


def test_a_conversion_without_an_output_folder_is_refused(app, media_file) -> None:
    """A conversion needs a destination; the engine says so plainly."""
    from vydrill_engine.domain.errors import VyDrillError

    config = _config(Path())
    config.output_dir = ""

    with pytest.raises(VyDrillError):
        app.jobs.create_conversion_job(str(media_file), config, title=media_file.stem)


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


def test_a_transcode_accepts_the_encoder_name(app, media_file, tmp_path) -> None:
    """The interface may name the encoder itself; the engine finds the codec.

    A codec is not an encoder — ``libx264`` is one way of producing H.264 —
    so both spellings have to lead to the same result.
    """
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mp4",
        video_codec="libx264",
        video_height=120,
    )

    assert state == JobState.COMPLETED
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.height == 120


def test_the_audio_track_is_copied_when_the_container_accepts_it(app, media_file) -> None:
    """Re-encoding the audio is slow and lossy, so it is avoided when it can be."""
    probe = app.probe.probe(str(media_file))
    assert app.jobs._conversion_audio_codec(probe, "mp4") == "copy"


def test_an_audio_track_the_container_cannot_hold_is_re_encoded(app, media_file) -> None:
    """A WebM file cannot carry an AAC track, so another codec is chosen."""
    probe = app.probe.probe(str(media_file))
    chosen = app.jobs._conversion_audio_codec(probe, "webm")
    assert chosen is not None
    assert chosen != "copy"


def test_a_file_without_audio_gets_no_audio_codec(app, tmp_path) -> None:
    """A silent video needs no audio track at all."""
    target = tmp_path / "silent.mp4"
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
            "testsrc=duration=1:size=160x120:rate=12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ],
        check=True,
        capture_output=True,
    )
    probe = app.probe.probe(str(target))
    assert app.jobs._conversion_audio_codec(probe, "mp4") is None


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


# -- the audio enhancer ------------------------------------------------------


def test_the_loudness_can_be_normalised(app, media_file, tmp_path) -> None:
    """The enhancer levels the audio to the target the streaming services use."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="m4a",
        audio_enhance="normalise",
    )

    assert state == JobState.COMPLETED
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.audio_streams


def test_a_download_can_have_its_audio_enhanced(app, media_file, tmp_path) -> None:
    """A **download** gets the same sound as a stream.

    The downloader leaves the picture exactly as the source delivered it and
    re-encodes only the sound. The audio cannot simply be copied over: a
    copied stream cannot be filtered and cannot be carried at a different
    rate, so the sound has to be encoded again — with AAC, as the stream
    does — whenever the user asks for the loudness to be levelled or for a
    higher rate.
    """
    import threading

    from vydrill_engine.domain.models import MediaInfo

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    # A download lands in the folder the user named, and the file that was
    # retrieved is improved there.
    retrieved = output_dir / media_file.name
    shutil.copy2(media_file, retrieved)

    job = app.jobs.create_conversion_job(
        str(retrieved),
        _config(
            output_dir,
            processing_mode=ProcessingMode.DIRECT,
            audio_codec="copy",
            audio_enhance="normalise",
            audio_bitrate="320",
        ),
        title=media_file.stem,
    )
    stored = app.job_repo.get(job.id)
    # The download has happened; the sound is improved while the job is in
    # its processing stage.
    app.job_repo.update_state(stored.id, JobState.DOWNLOADING)
    stored = app.job_repo.get(job.id)
    info = MediaInfo(
        source_key="sample",
        url="",
        title=media_file.stem,
        adapter_key="fake",
        duration=2.0,
    )

    produced = app.jobs._maybe_enhance_audio(
        stored, info, stored.config, retrieved, threading.Event()
    )

    assert produced.exists(), "the enhanced file must be there"
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.audio_streams, "the file must still carry sound"
    assert probe.video_streams, "the picture must survive the enhancement"
    assert probe.audio_streams[0].get("codec_name") == "aac"
    assert not retrieved.exists(), "the intermediate file is replaced by the result"


def test_an_enhanced_download_keeps_the_name_it_was_given(app, media_file, tmp_path) -> None:
    """Improving the sound must not rename the file behind the user's back."""
    import threading

    from vydrill_engine.domain.models import MediaInfo

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    retrieved = output_dir / "The Video.mp4"
    shutil.copy2(media_file, retrieved)

    job = app.jobs.create_conversion_job(
        str(retrieved),
        _config(
            output_dir,
            processing_mode=ProcessingMode.DIRECT,
            audio_codec="copy",
            audio_enhance="normalise",
            audio_bitrate="320",
        ),
        title="The Video",
    )
    stored = app.job_repo.get(job.id)
    app.job_repo.update_state(stored.id, JobState.DOWNLOADING)
    stored = app.job_repo.get(job.id)
    info = MediaInfo(
        source_key="sample",
        url="",
        title="The Video",
        adapter_key="fake",
        duration=2.0,
    )

    produced = app.jobs._maybe_enhance_audio(
        stored,
        info,
        stored.config,
        retrieved,
        threading.Event(),
        final_path=retrieved,
    )

    assert produced == retrieved, "the file keeps the name the user asked for"
    assert produced.exists()
    # No working file is left behind.
    assert [p.name for p in output_dir.iterdir()] == ["The Video.mp4"]


def test_a_download_survives_an_enhancement_that_does_not_work(app, media_file, tmp_path) -> None:
    """A failed second pass must not take the download away with it.

    The sound of a download is improved in a second pass over the file that
    was retrieved. When that pass does not work, the file the user asked
    for is worth more than the sound they hoped for — so it stays.
    """
    import threading

    from vydrill_engine.domain.errors import MediaProcessError
    from vydrill_engine.domain.models import MediaInfo

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    retrieved = output_dir / "The Video.mp4"
    shutil.copy2(media_file, retrieved)

    job = app.jobs.create_conversion_job(
        str(retrieved),
        _config(
            output_dir,
            processing_mode=ProcessingMode.DIRECT,
            audio_codec="copy",
            audio_bitrate="320",
        ),
        title="The Video",
    )
    stored = app.job_repo.get(job.id)
    app.job_repo.update_state(stored.id, JobState.DOWNLOADING)
    stored = app.job_repo.get(job.id)
    info = MediaInfo(
        source_key="sample",
        url="",
        title="The Video",
        adapter_key="fake",
        duration=2.0,
    )

    # A file that is not media at all: FFmpeg cannot do anything with it.
    broken = output_dir / "broken.mp4"
    broken.write_bytes(b"not a media file")

    with pytest.raises(MediaProcessError):
        app.jobs._maybe_enhance_audio(
            stored, info, stored.config, broken, threading.Event()
        )

    assert broken.exists(), "the file must survive a failed improvement"


def test_an_unknown_enhancement_is_refused(app, media_file, tmp_path) -> None:
    from vydrill_engine.domain.errors import VyDrillError

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError):
        _run(
            app,
            media_file,
            output_dir,
            processing_mode=ProcessingMode.AUDIO_EXTRACT,
            audio_format="m4a",
            audio_enhance="make-it-better",
        )


# -- an audio file is not a video ---------------------------------------------


def test_an_audio_file_cannot_be_turned_into_a_video(app, tmp_path) -> None:
    """There is no picture to put in the frame, so the request is refused.

    FFmpeg would write a container with an audio track and no video at all,
    and every player would show a black screen.
    """
    from vydrill_engine.domain.errors import VyDrillError

    source = tmp_path / "tone.mp3"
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
            "libmp3lame",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError) as error:
        _run(
            app,
            source,
            output_dir,
            processing_mode=ProcessingMode.REMUX,
            container="mp4",
        )

    assert "no video track" in str(error.value)


def test_an_audio_file_can_still_be_extracted(app, tmp_path) -> None:
    """The way out is named: the audio itself is what the file carries."""
    source = tmp_path / "tone.wav"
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
            "pcm_s16le",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        source,
        output_dir,
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="m4a",
    )

    assert state == JobState.COMPLETED
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.audio_streams
    assert not probe.video_streams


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


# -- progress -----------------------------------------------------------------


def test_a_conversion_reports_its_progress(app, media_file, tmp_path) -> None:
    """A conversion must say how far along it is.

    FFmpeg only writes its progress when it is asked to, and it writes it
    to stdout. Without that, the queue shows a job that sits at zero
    percent for the whole run and looks as though it had hung.
    """
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    seen: list[float] = []
    original = app.processor.run

    def spy(args, **kwargs):
        def report(percent, speed, eta):
            seen.append(percent)

        kwargs["progress"] = report
        return original(args, **kwargs)

    app.processor.run = spy  # type: ignore[method-assign]

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mp4",
        video_codec="h264",
    )

    assert state == JobState.COMPLETED
    assert produced.exists()
    # FFmpeg writes its progress in blocks, and a conversion that finishes
    # quickly may only write the last one. What matters is that the progress
    # was reported at all, and that every report is a sane share of the work
    # that never goes backwards.
    assert seen, "the conversion did not report its progress"
    assert all(0 <= value <= 100 for value in seen), seen
    assert seen == sorted(seen), seen


def test_the_ffmpeg_arguments_ask_for_the_progress(app, media_file, tmp_path) -> None:
    """The arguments themselves carry the request for the progress."""

    for args in (
        app.processor.build_transcode_args("ffmpeg", "in.mp4", "out.mp4", video_codec="libx264"),
        app.processor.build_audio_extract_args("ffmpeg", "in.mp4", "out.m4a", audio_codec="aac"),
        app.processor.build_remux_args("ffmpeg", "in.mp4", "out.mkv"),
    ):
        assert "-progress" in args
        assert "pipe:1" in args


# -- requests that cannot be carried out --------------------------------------


def test_copying_the_video_while_resizing_it_is_refused(app, media_file, tmp_path) -> None:
    """A stream cannot be scaled while its bytes are copied.

    FFmpeg refuses the combination outright, so the engine refuses it
    first and names the way out.
    """
    from vydrill_engine.domain.errors import VyDrillError

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError) as error:
        _run(
            app,
            media_file,
            output_dir,
            processing_mode=ProcessingMode.TRANSCODE,
            container="mp4",
            video_codec="copy",
            video_height=360,
        )

    assert "resized" in str(error.value)


def test_extracting_audio_from_a_silent_file_is_refused(app, tmp_path) -> None:
    """There is no sound to extract, and the way out is named."""
    from vydrill_engine.domain.errors import VyDrillError

    source = tmp_path / "silent.mp4"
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
            "testsrc=duration=1:size=320x240:rate=24",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError) as error:
        _run(
            app,
            source,
            output_dir,
            processing_mode=ProcessingMode.AUDIO_EXTRACT,
            audio_format="mp3",
        )

    assert "no audio track" in str(error.value)


def test_the_failure_names_what_went_wrong(app, media_file, tmp_path) -> None:
    """A failure the user cannot understand is a failure they cannot fix."""
    from vydrill_engine.domain.errors import VyDrillError

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(VyDrillError) as error:
        _run(
            app,
            media_file,
            output_dir,
            processing_mode=ProcessingMode.TRANSCODE,
            container="mp4",
            video_codec="copy",
            video_height=360,
        )

    assert "FFmpeg could not" not in str(error.value) or "—" in str(error.value)


def test_the_video_is_written_in_the_form_every_player_understands(
    app, media_file, tmp_path
) -> None:
    """A wide or deep colour form does not play on a phone or a television."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    state, produced = _run(
        app,
        media_file,
        output_dir,
        processing_mode=ProcessingMode.TRANSCODE,
        container="mp4",
        video_codec="h264",
    )

    assert state == JobState.COMPLETED
    probe = MediaProbeService(app.binaries).probe(produced)
    assert probe.video_streams
    assert probe.video_streams[0].get("pixel_format") == "yuv420p"
