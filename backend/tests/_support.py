"""Small helpers shared by the engine's tests.

This lives in its own module rather than in ``conftest.py`` because there is
more than one ``conftest.py`` in the repository — one for the engine and one
for the desktop shell — and the name ``conftest`` is therefore ambiguous.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest

#: The marker a test double carries, together with the version it reports.
DOUBLE_MARKER = "vydrill-test-double"

#: How much of a file is read while looking for the marker.
_MARKER_SEARCH_BYTES = 4096


class DownloadRecorder(list):
    """Records the calls made by the stubbed download and verifier.

    The recorder *is* the list of downloaded job ids, so the assertions that
    compare it with a list of ids keep working; ``verify_calls`` holds the
    keyword arguments every verification was made with.
    """

    def __init__(self) -> None:
        super().__init__()
        self.verify_calls: list[dict[str, Any]] = []


def fake_executable(path: Path, version: str) -> Path:
    """Write a stand-in for a command-line tool that reports ``version``.

    POSIX gets a shell script and Windows a batch wrapper, because a Windows
    runner cannot start a ``#!/bin/sh`` script.  Both carry the marker that
    :func:`recorded_version` reads back, so a double that cannot be started
    can still be recognised.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        path.write_text(
            f"@echo off\r\nrem {DOUBLE_MARKER}: {version}\r\necho {version}\r\n",
            encoding="utf-8",
        )
        return path
    path.write_text(
        f"#!/bin/sh\n# {DOUBLE_MARKER}: {version}\necho '{version}'\nexit 0\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return path


def fake_executable_on_path(directory: Path, name: str, version: str) -> Path:
    """Write a stand-in that the platform finds when it searches ``PATH``.

    Windows only finds an executable whose name carries an extension from
    ``PATHEXT``, so the double is called ``<name>.cmd`` there.
    """
    filename = f"{name}.cmd" if os.name == "nt" else name
    return fake_executable(directory / filename, version)


def recorded_version(executable: str) -> str | None:
    """Return the version a test double recorded, or ``None`` for anything else."""
    try:
        with Path(executable).open("rb") as handle:
            head = handle.read(_MARKER_SEARCH_BYTES)
    except OSError:
        return None
    if DOUBLE_MARKER.encode("ascii") not in head:
        return None
    for line in head.decode("utf-8", errors="replace").splitlines():
        if DOUBLE_MARKER in line:
            return line.split(":", 1)[1].strip()
    return None


def install_probe_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the engine's version probe read what a test double recorded.

    A Windows runner cannot start the ``#!/bin/sh`` script the doubles are
    written in, and the exact file names the product looks for — ``quickjs``,
    ``qjs`` — carry no extension, so Windows cannot start those either.  The
    probe therefore answers from the marker the double recorded.

    Anything that is not a double is still probed for real, so the genuine
    code path stays covered — :func:`test_the_probe_reads_a_real_executable`
    in the runtime tests exercises it on every platform.

    The stub is installed on Windows only: everywhere else the doubles run
    for real and the probe reads the output they print.
    """
    if os.name != "nt":
        return

    pathext = os.environ.get("PATHEXT", "")
    if ".CMD" not in pathext.upper():
        # PATHEXT is a semicolon-separated list on Windows.
        monkeypatch.setenv("PATHEXT", f"{pathext};.CMD")

    from vydrill_engine.platform import js_runtime

    original = js_runtime._probe_version

    def probe(executable: str) -> str | None:
        recorded = recorded_version(executable)
        if recorded is not None:
            return recorded
        return original(executable)

    monkeypatch.setattr(js_runtime, "_probe_version", probe)


__all__ = [
    "DOUBLE_MARKER",
    "DownloadRecorder",
    "fake_executable",
    "fake_executable_on_path",
    "install_probe_stub",
    "recorded_version",
]
