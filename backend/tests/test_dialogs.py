"""Tests for the native dialogs and the "reveal in folder" helper.

The folder that a download went into has to be openable from the interface:
that is how a person finds what they downloaded, and for a playlist it is
the only way to see all the files at once.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from vydrill_engine.platform import dialogs


class _Recorder:
    """A stand-in for ``subprocess.Popen`` that records what was launched."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command, *args, **kwargs):  # type: ignore[no-untyped-def]
        self.commands.append(list(command))
        return subprocess.CompletedProcess(command, 0)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Capture the file-manager command instead of launching it."""
    fake = _Recorder()
    monkeypatch.setattr(dialogs.subprocess, "Popen", fake)
    monkeypatch.setattr(dialogs.shutil, "which", lambda _name: "/usr/bin/xdg-open")
    return fake


def test_a_folder_is_opened_as_a_folder(tmp_path: Path, recorder: _Recorder) -> None:
    """Opening a folder means the folder itself, not the folder above it."""
    folder = tmp_path / "Downloads"
    folder.mkdir()

    assert dialogs.reveal_in_folder(str(folder)) is True

    assert recorder.commands
    command = recorder.commands[-1]
    assert str(folder) in " ".join(command)


def test_a_file_is_shown_inside_its_folder(tmp_path: Path, recorder: _Recorder) -> None:
    """A file is shown with itself selected, inside the folder that holds it."""
    folder = tmp_path / "Downloads"
    folder.mkdir()
    media = folder / "A video.mp4"
    media.write_bytes(b"x")

    assert dialogs.reveal_in_folder(str(media)) is True

    assert recorder.commands
    command = recorder.commands[-1]
    assert str(folder) in " ".join(command)


def test_a_path_that_is_not_there_is_not_opened(tmp_path: Path, recorder: _Recorder) -> None:
    """Nothing is launched for a folder that does not exist."""
    assert dialogs.reveal_in_folder(str(tmp_path / "nowhere")) is False
    assert recorder.commands == []
