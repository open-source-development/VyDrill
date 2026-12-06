"""Tests for deleting a job and the leftovers it left behind.

Deleting a job means removing it **from VyDrill**. The downloaded video
belongs to the user and stays on the disk; only VyDrill's own records go
away.

The one thing that is always cleaned up is the data of a transfer that never
finished: yt-dlp keeps the bytes it already fetched in a ``.part`` file so
that the next attempt can resume them, and those bytes belong to no finished
file.

The hard part is knowing *which* files belong to the job. The name is built
from the source's own title, while the job may carry a title the user
supplied, and the naming template may not use the title at all — so the
resolved path is recorded when the transfer starts and used when deleting.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from vydrill_engine.domain.jobs import JobState
from vydrill_engine.domain.models import JobConfig, ProcessingMode

VIDEO_URL = "https://example.test/watch/one"


def _config(output_dir: Path, **kwargs) -> JobConfig:
    defaults = {
        "container": "mp4",
        "processing_mode": ProcessingMode.MERGE,
        "video_format_id": "v1",
        "audio_format_id": "a1",
    }
    defaults.update(kwargs)
    return JobConfig(url=VIDEO_URL, output_dir=str(output_dir), **defaults)


@pytest.fixture()
def failing_download(app, monkeypatch):
    """A transfer that leaves a ``.part`` file behind and then fails.

    This is what a network failure looks like on disk: the bytes that were
    fetched are kept so that a retry can resume them.
    """

    def boom(adapter, info, config, output_path, job, cancel_event):
        partial = Path(output_path).parent / f"{Path(output_path).stem}.f401.mp4.part"
        partial.write_bytes(b"partial bytes")
        raise RuntimeError("network is down")

    monkeypatch.setattr(app.jobs, "_download", boom)
    return boom


def test_the_resolved_path_is_recorded_when_the_transfer_starts(
    app, fake_adapter, patched_download, tmp_path
):
    """The path has to be known before the failure, not after it."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.config is not None
    recorded = stored.config.extra.get("output_path")
    assert recorded
    assert Path(recorded).parent == tmp_path
    assert Path(recorded).name == "Item one.mp4"


def test_deleting_a_failed_job_removes_its_partial_file(
    app, fake_adapter, failing_download, tmp_path
):
    """The user's complaint: a failed download must be deletable."""
    job = app.jobs.create_job(_config(tmp_path))

    with pytest.raises(Exception):
        app.jobs.execute(job.id, threading.Event())

    partials = list(tmp_path.glob("*.part"))
    assert partials, "the failed transfer should have left a .part file"

    result = app.jobs.delete(job.id)

    assert result["ok"] is True
    assert result["failed_files"] == []
    assert result["deleted_files"], "the partial file was not deleted"
    assert not list(tmp_path.glob("*.part")), "the partial file is still there"
    assert app.job_repo.get(job.id) is None


def test_the_partial_data_goes_even_when_the_media_is_kept(
    app, fake_adapter, failing_download, tmp_path
):
    """The partial bytes belong to no finished file, so they always go.

    A ``.part`` file is what a retry would resume from. Once the job is
    deleted the retry cannot happen, so the bytes are dead weight in the
    user's download folder.
    """
    job = app.jobs.create_job(_config(tmp_path))

    with pytest.raises(Exception):
        app.jobs.execute(job.id, threading.Event())

    result = app.jobs.delete(job.id, delete_media=False)

    assert result["ok"] is True
    assert result["deleted_files"], "the partial file was not deleted"
    assert not list(tmp_path.glob("*.part")), "the partial file is still there"


def test_the_partial_file_is_found_even_when_the_job_has_another_title(
    app, fake_adapter, failing_download, tmp_path
):
    """The file is named after the source, not after the job's own title.

    A user may give a job a title of their own; the name on disk still comes
    from the source. The delete has to find the file anyway.
    """
    job = app.jobs.create_job(_config(tmp_path), title="A title I typed myself")

    with pytest.raises(Exception):
        app.jobs.execute(job.id, threading.Event())

    partials = list(tmp_path.glob("*.part"))
    assert partials
    assert "typed" not in partials[0].name, "the file should be named after the source"

    result = app.jobs.delete(job.id)

    assert result["deleted_files"], "the partial file was not found"
    assert not list(tmp_path.glob("*.part"))


def test_deleting_a_completed_job_keeps_the_media(
    app, fake_adapter, patched_download, tmp_path
):
    """The downloaded video belongs to the user: deleting the job keeps it."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    produced = list(tmp_path.glob("*.mp4"))
    assert produced

    result = app.jobs.delete(job.id)

    assert result["ok"] is True
    assert result["deleted_files"] == []
    assert result["files_kept"], "the media was not reported as kept"
    assert list(tmp_path.glob("*.mp4")), "the downloaded file was deleted"
    assert app.job_repo.get(job.id) is None
    assert app.output_repo.list_for_job(job.id) == []
    assert app.library_repo.search("Item one") == []


def test_deleting_a_completed_job_removes_the_media_when_asked(
    app, fake_adapter, patched_download, tmp_path
):
    """``delete_media`` is the explicit opt-in for removing the file too."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    produced = list(tmp_path.glob("*.mp4"))
    assert produced

    result = app.jobs.delete(job.id, delete_media=True)

    assert result["deleted_files"]
    assert not list(tmp_path.glob("*.mp4"))
    assert app.output_repo.list_for_job(job.id) == []
    assert app.library_repo.search("Item one") == []


def test_deleting_a_running_job_stops_it_first(
    app, fake_adapter, patched_download, tmp_path
):
    """A running job is cancelled before its files are removed."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    # Put the job back into a running state to prove the guard works.
    app.job_repo.update_state(job.id, JobState.DOWNLOADING)

    result = app.jobs.delete(job.id, delete_media=True)

    assert result["ok"] is True
    assert app.job_repo.get(job.id) is None


def test_deleting_an_unknown_job_is_refused(app) -> None:
    from vydrill_engine.domain.errors import VyDrillError

    with pytest.raises(VyDrillError):
        app.jobs.delete("no-such-job")
