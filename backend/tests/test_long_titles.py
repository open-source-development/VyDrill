"""Tests for very long source titles (architecture §12.5).

A YouTube title can be several hundred characters long, and it can be written
in a script whose characters take three or four bytes each. The filesystem
does not care how long the title is — it cares how many **bytes** the name
takes, and it caps one path component at 255.

Counting characters is what made long titles fail to download with "File name
too long". These tests pin the byte budget at the level that matters: the
job, the name it resolves, the files the toolchain writes while the transfer
is in flight, and the name the engine finally produces.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from vydrill_engine.domain.models import JobConfig, ProcessingMode
from vydrill_engine.download.filenames import (
    MAX_COMPONENT_BYTES,
    build_filename,
    stem_of,
)

VIDEO_URL = "https://example.test/watch/long-title"

#: A title that is far longer than any filesystem would accept as-is.
LONG_TITLE = (
    "This is an extremely long video title that goes on and on and on, "
    + "Lorem ipsum dolor sit amet consectetur adipiscing elit sed do " * 12
)

#: The same, but every character takes four bytes — the worst case.
LONG_UNICODE_TITLE = "🎬" * 500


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
def long_title_adapter(fake_adapter):
    """Make the fake adapter report a very long title."""
    original = fake_adapter.discover

    def discover(url, *, cancel_event=None):
        info = original(url, cancel_event=cancel_event)
        info.title = LONG_TITLE
        return info

    fake_adapter.discover = discover  # type: ignore[method-assign]
    return fake_adapter


def test_the_resolved_path_of_a_long_title_is_legal(
    app, long_title_adapter, patched_download, tmp_path
):
    """The name the job resolves must fit the filesystem.

    This is the point at which "File name too long" used to be raised: the
    path is built before the transfer starts, so an illegal name never even
    reaches yt-dlp.
    """
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.config is not None
    recorded = Path(str(stored.config.extra["output_path"]))

    assert len(recorded.name.encode("utf-8")) <= MAX_COMPONENT_BYTES
    assert recorded.exists()


def test_a_long_title_downloads_to_a_legal_name(
    app, long_title_adapter, patched_download, tmp_path
):
    """The produced file exists and its name is within the limit."""
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    produced = list(tmp_path.iterdir())
    assert produced, "the job produced no file"

    for path in produced:
        assert len(path.name.encode("utf-8")) <= MAX_COMPONENT_BYTES


def test_the_intermediate_names_fit_as_well(
    app, long_title_adapter, patched_download, tmp_path
):
    """The names written *during* the transfer have to fit too.

    yt-dlp writes ``<stem>.f137.mp4``, ``<stem>.mp4.part`` and ``<stem>.ytdl``
    while the transfer is running, and the engine writes
    ``<stem> (converted).mp4`` afterwards. The budget reserves room for all
    of them, so none of them can exceed the limit.
    """
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.config is not None
    stem = stem_of(Path(str(stored.config.extra["output_path"])).name)

    for suffix in (
        ".f137.mp4",
        ".mp4.part",
        ".ytdl",
        " (converted).mp4",
        " (transcoded).mp4",
        " (1).mp4",
    ):
        intermediate = f"{stem}{suffix}"
        assert len(intermediate.encode("utf-8")) <= MAX_COMPONENT_BYTES, (
            f"the intermediate name '{suffix}' does not fit"
        )


def test_a_long_unicode_title_downloads(
    app, fake_adapter, patched_download, tmp_path
):
    """A title whose characters take four bytes each still works.

    This is the case a character-based budget gets wrong: 500 emoji look
    like a moderate name but take 2000 bytes.
    """
    original = fake_adapter.discover

    def discover(url, *, cancel_event=None):
        info = original(url, cancel_event=cancel_event)
        info.title = LONG_UNICODE_TITLE
        return info

    fake_adapter.discover = discover  # type: ignore[method-assign]

    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.config is not None
    recorded = Path(str(stored.config.extra["output_path"]))

    assert len(recorded.name.encode("utf-8")) <= MAX_COMPONENT_BYTES
    assert recorded.exists()


def test_the_title_is_kept_on_the_job_even_when_the_name_is_cut(
    app, long_title_adapter, patched_download, tmp_path
):
    """Truncating the *name* must not truncate the *record*.

    The name on disk is shortened to fit; the title the user sees in the
    queue and in the library is the source's own, in full.
    """
    job = app.jobs.create_job(_config(tmp_path))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.title == LONG_TITLE


def test_a_template_with_no_title_still_fits(
    app, long_title_adapter, patched_download, tmp_path
):
    """A template that does not use the title cannot overflow either."""
    job = app.jobs.create_job(_config(tmp_path, filename_template="{id}.{ext}"))
    app.jobs.execute(job.id, threading.Event())

    stored = app.job_repo.get(job.id)
    assert stored.config is not None
    recorded = Path(str(stored.config.extra["output_path"]))

    assert len(recorded.name.encode("utf-8")) <= MAX_COMPONENT_BYTES


def test_the_name_budget_is_measured_in_bytes():
    """The builder itself counts bytes, not characters."""
    name = build_filename("{title}.{ext}", title=LONG_UNICODE_TITLE, ext="mp4")
    assert len(name.encode("utf-8")) <= MAX_COMPONENT_BYTES
