"""Job service orchestration tests.

These cover the state machine contract from architecture §4.1 and the playlist
ownership rule: a playlist parent drives its children, so an item is never
downloaded twice.

The offline adapter and the stubbed download live in ``conftest.py``, so
they are shared with the deletion tests.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from _support import DownloadRecorder

from vydrill_engine.application.job_service import _find_produced_file
from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import (
    JobConfig,
    ProcessingMode,
)

VIDEO_URL = "https://example.test/watch/one"
PLAYLIST_URL = "https://example.test/playlist/two"


def _config(output_dir: Path, url: str = VIDEO_URL, **kwargs: Any) -> JobConfig:
    defaults: dict[str, Any] = {
        "container": "mp4",
        "processing_mode": ProcessingMode.MERGE,
        "video_format_id": "v1",
        "audio_format_id": "a1",
    }
    defaults.update(kwargs)
    return JobConfig(url=url, output_dir=str(output_dir), **defaults)


def _states(app, job_id: str) -> list[str]:
    """Return the ordered state sequence recorded for a job."""
    states: list[str] = []
    for event in app.job_repo.events(job_id):
        if event.get("event_type") == "job.state_changed":
            states.append(event["payload"]["state"])
    return states


# -- single item ------------------------------------------------------------


def test_single_job_reaches_completed(app, fake_adapter, patched_download, tmp_path):
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.COMPLETED
    assert patched_download == [job.id]
    assert app.output_repo.list_for_job(job.id)
    assert app.library_repo.search("Item")


def test_single_job_never_transitions_downloading_to_downloading(
    app, fake_adapter, patched_download, tmp_path
):
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    states = _states(app, job.id)
    assert states == ["DOWNLOADING", "VERIFYING", "COMPLETED"]
    # A repeated state would have been rejected by the state machine.
    assert len(states) == len(set(states))


def test_failed_download_moves_job_to_failed(app, fake_adapter, monkeypatch, tmp_path):
    def boom(adapter, info, config, output_path, job, cancel_event):
        raise RuntimeError("network is down")

    monkeypatch.setattr(app.jobs, "_download", boom)
    job = app.jobs.create_job(_config(tmp_path))

    with pytest.raises(Exception):
        app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.FAILED
    assert stored.error_code == "INTERNAL_ERROR"


# -- output verification expectations -----------------------------------------


def _verification(patched_download: DownloadRecorder) -> dict[str, Any]:
    """Return the expectations of the single verification that was made."""
    assert len(patched_download.verify_calls) == 1
    return patched_download.verify_calls[0]


def test_merged_selection_expects_video_and_audio(
    app, fake_adapter, patched_download, tmp_path
):
    """A video stream merged with an audio stream carries both."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is True
    assert call["expect_audio"] is True
    assert app.job_repo.get(job.id).state == JobState.COMPLETED


def test_audio_only_selection_is_not_rejected_for_missing_video(
    app, fake_adapter, patched_download, tmp_path
):
    """Picking an audio-only stream must not demand a video track."""
    config = _config(tmp_path, video_format_id=None, audio_format_id="a1")
    job = app.jobs.create_job(config)
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is False
    assert call["expect_audio"] is True
    assert app.job_repo.get(job.id).state == JobState.COMPLETED


def test_video_only_selection_is_not_rejected_for_missing_audio(
    app, fake_adapter, patched_download, tmp_path
):
    """Picking a video-only stream must not demand an audio track."""
    config = _config(tmp_path, video_format_id="v1", audio_format_id=None)
    job = app.jobs.create_job(config)
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is True
    assert call["expect_audio"] is False
    assert app.job_repo.get(job.id).state == JobState.COMPLETED


def test_custom_format_selector_leaves_the_streams_open(
    app, fake_adapter, patched_download, tmp_path
):
    """A raw selector may resolve to audio-only, video-only or a merge."""
    config = _config(
        tmp_path,
        video_format_id=None,
        audio_format_id=None,
        custom_format="bestaudio[ext=m4a]/bestaudio",
    )
    job = app.jobs.create_job(config)
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is False
    assert call["expect_audio"] is False
    assert app.job_repo.get(job.id).state == JobState.COMPLETED


def test_default_selection_expects_video_and_audio(
    app, fake_adapter, patched_download, tmp_path
):
    """Without an explicit selection the default merges both streams."""
    config = _config(tmp_path, video_format_id=None, audio_format_id=None)
    job = app.jobs.create_job(config)
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is True
    assert call["expect_audio"] is True


def test_audio_extract_mode_expects_audio_only(
    app, fake_adapter, patched_download, tmp_path
):
    """Extracting the audio always produces a file without a video track."""
    config = _config(
        tmp_path,
        processing_mode=ProcessingMode.AUDIO_EXTRACT,
        audio_format="m4a",
    )
    job = app.jobs.create_job(config)
    app.jobs.execute(job.id, threading.Event())

    call = _verification(patched_download)
    assert call["expect_video"] is False
    assert call["expect_audio"] is True
    assert app.job_repo.get(job.id).state == JobState.COMPLETED


def test_audio_only_playlist_children_complete(
    app, fake_adapter, patched_download, tmp_path
):
    """An audio-only playlist download must complete for parent and children."""
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    config = _config(
        tmp_path,
        PLAYLIST_URL,
        video_format_id=None,
        audio_format_id=None,
        custom_format="bestaudio[ext=m4a]/bestaudio",
    )
    parent, children = app.jobs.create_playlist_jobs(playlist, config, [])
    app.jobs.execute(parent.id, threading.Event())

    assert app.job_repo.get(parent.id).state == JobState.COMPLETED
    for child in children:
        assert app.job_repo.get(child.id).state == JobState.COMPLETED
    assert len(patched_download.verify_calls) == len(children)
    for call in patched_download.verify_calls:
        assert call["expect_video"] is False
        assert call["expect_audio"] is False


# -- locating the produced file ----------------------------------------------


def test_produced_file_is_found_when_the_title_contains_brackets(tmp_path) -> None:
    """A title with glob metacharacters must still resolve to its file.

    ``[`` and ``]`` are legal in a filename but are glob character classes,
    so the lookup must compare literal names instead of using a pattern.
    """
    planned = tmp_path / "Song [Official Music Video].m4a"
    planned.write_bytes(b"audio")

    assert _find_produced_file(planned) == planned


def test_produced_file_accepts_a_different_extension(tmp_path) -> None:
    planned = tmp_path / "Clip.mp4"
    produced = tmp_path / "Clip.webm"
    produced.write_bytes(b"video")

    assert _find_produced_file(planned) == produced


def test_produced_file_ignores_sidecar_files(tmp_path) -> None:
    planned = tmp_path / "Clip.mp4"
    (tmp_path / "Clip.part").write_bytes(b"partial")
    (tmp_path / "Clip.json").write_bytes(b"{}")

    assert _find_produced_file(planned) is None


def test_produced_file_is_none_when_nothing_was_written(tmp_path) -> None:
    assert _find_produced_file(tmp_path / "Missing.mp4") is None


def test_a_failed_job_is_not_failed_twice(
    app, fake_adapter, patched_download, monkeypatch, tmp_path
):
    """A failure reported twice must not mask the original error.

    The step that fails moves the job to FAILED, and the executor reports
    the same failure once more. The second report must not attempt an
    illegal ``FAILED -> FAILED`` transition, which used to replace the real
    error with ``InvalidTransitionError``.
    """
    from vydrill_engine.domain.errors import OutputVerificationError

    def boom(*args: Any, **kwargs: Any) -> None:
        raise OutputVerificationError("Output has no media stream: clip.m4a")

    monkeypatch.setattr(app.jobs.verifier, "verify", boom)
    job = app.jobs.create_job(_config(tmp_path))

    with pytest.raises(OutputVerificationError):
        app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.FAILED
    assert stored.error_code == "MEDIA_OUTPUT_VERIFICATION_FAILED"
    assert "no media stream" in (stored.error_message or "")


# -- playlists --------------------------------------------------------------


def test_playlist_parent_completes_via_verifying(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())

    stored = app.job_repo.get(parent.id)
    assert stored.state == JobState.COMPLETED

    states = _states(app, parent.id)
    assert states == ["DOWNLOADING", "VERIFYING", "COMPLETED"]

    for child in children:
        assert app.job_repo.get(child.id).state == JobState.COMPLETED


def test_playlist_downloads_each_item_exactly_once(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())

    child_ids = [child.id for child in children]
    assert sorted(patched_download) == sorted(child_ids)
    assert len(patched_download) == len(set(patched_download))


def test_playlist_retry_skips_items_that_already_completed(
    app, fake_adapter, patched_download, tmp_path
):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, children = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])
    app.jobs.execute(parent.id, threading.Event())
    first_round = list(patched_download)

    # Force a failure, then retry the parent.
    app.job_repo.update_state(parent.id, JobState.FAILED)
    parent = app.jobs.retry(parent.id)
    app.jobs.execute(parent.id, threading.Event())

    second_round = patched_download[len(first_round) :]
    # Every child already completed, so a retry must not download anything.
    assert second_round == []
    assert app.job_repo.get(parent.id).state == JobState.COMPLETED


def test_playlist_parent_failure_when_a_child_fails(app, fake_adapter, monkeypatch, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    parent, _ = app.jobs.create_playlist_jobs(playlist, _config(tmp_path, PLAYLIST_URL), [])

    def boom(adapter, info, config, output_path, job, cancel_event):
        raise RuntimeError("network is down")

    monkeypatch.setattr(app.jobs, "_download", boom)
    app.jobs.execute(parent.id, threading.Event())

    stored = app.job_repo.get(parent.id)
    assert stored.state == JobState.FAILED
    assert stored.error_code == "SOURCE_PARTIAL_FAILURE"


def test_playlist_uses_index_in_filename(app, fake_adapter, patched_download, tmp_path):
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    config = _config(tmp_path, PLAYLIST_URL, filename_template="{index:02d} - {title}.{ext}")
    parent, children = app.jobs.create_playlist_jobs(playlist, config, [])
    app.jobs.execute(parent.id, threading.Event())

    produced = sorted(p.name for p in tmp_path.glob("*.mp4"))
    assert produced == ["01 - Item 1.mp4", "02 - Item 2.mp4", "03 - Item 3.mp4"]


def test_playlist_selection_by_source_key(app, fake_adapter, tmp_path):
    """Only the selected items become child jobs."""
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    _, children = app.jobs.create_playlist_jobs(
        playlist, _config(tmp_path, PLAYLIST_URL), ["item-2"]
    )
    assert [child.source_key for child in children] == ["item-2"]


def test_playlist_selection_by_url(app, fake_adapter, tmp_path):
    """Items may also be named by their URL."""
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    _, children = app.jobs.create_playlist_jobs(
        playlist,
        _config(tmp_path, PLAYLIST_URL),
        ["https://example.test/watch/item-3"],
    )
    assert [child.source_key for child in children] == ["item-3"]


def test_playlist_selection_ignores_unknown_names(app, fake_adapter, tmp_path):
    """An unknown selection must not silently queue the whole playlist."""
    playlist = app.discovery.discover_playlist(PLAYLIST_URL)
    _, children = app.jobs.create_playlist_jobs(
        playlist, _config(tmp_path, PLAYLIST_URL), ["does-not-exist"]
    )
    assert children == []


# -- where the file is written ------------------------------------------------


def test_a_download_without_a_destination_uses_the_system_downloads_folder(
    app, fake_adapter, patched_download, tmp_path, monkeypatch
):
    """A job that names no destination still has to land somewhere sensible.

    An empty path would otherwise mean "the folder the application happens
    to be started in", which is never what the user meant.
    """
    import vydrill_engine.application.job_service as job_service

    downloads = tmp_path / "Downloads"
    monkeypatch.setattr(job_service, "default_download_dir", lambda: downloads)

    job = app.jobs.create_job(_config(""))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.state == JobState.COMPLETED
    outputs = app.output_repo.list_for_job(job.id)
    assert outputs
    assert Path(outputs[0].path).parent == downloads


def test_a_named_destination_is_never_overridden(app, fake_adapter, patched_download, tmp_path):
    """The folder the user chose is the one the file goes into."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    outputs = app.output_repo.list_for_job(job.id)
    assert outputs
    assert Path(outputs[0].path).parent == tmp_path
