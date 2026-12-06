"""Tests for the component updater (architecture §10.4).

The updater is the one part of VyDrill that installs software, so the
tests here are about two things: that the right package is installed, and
that **nothing outside VyDrill's own environment is touched**.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from vydrill_engine.domain.errors import VyDrillError
from vydrill_engine.platform.updater import (
    COMPONENT_FFMPEG,
    COMPONENT_YTDLP,
    ComponentUpdater,
    _is_newer,
    _version_from_version_line,
    _version_tuple,
)


class _StubBinaries:
    """A binary manager that reports a fixed FFmpeg."""

    def __init__(self, version: str | None = "ffmpeg version 6.1.1 Copyright (c) 2000-2023") -> None:
        self._version = version
        self.fetched = False

    def status(self, stem: str):
        from vydrill_engine.platform.binaries import BinaryStatus

        return BinaryStatus(
            name=stem,
            found=self._version is not None,
            path="/usr/bin/ffmpeg" if self._version else None,
            version=self._version,
            source="path",
        )

    def fetch(self) -> dict:
        self.fetched = True
        return {"ok": True, "executables": {"ffmpeg": "/x/ffmpeg", "ffprobe": "/x/ffprobe"}}

    def invalidate(self) -> None:
        pass


# -- versions -----------------------------------------------------------------


def test_the_versions_are_compared_by_their_numbers() -> None:
    """A version is a series of numbers, and the series is compared."""
    assert _version_tuple("2026.10.26") == (2026, 10, 26)
    assert _version_tuple("8.0") == (8, 0)
    assert _version_tuple("6.1.1-3ubuntu5") == (6, 1, 1)
    assert _version_tuple(None) == ()


def test_a_newer_version_is_recognised() -> None:
    assert _is_newer("2026.10.26", "2026.10.4")
    assert _is_newer("8.0", "6.1.1")
    assert not _is_newer("2026.10.26", "2026.10.26")
    assert not _is_newer("2026.10.4", "2026.10.26")
    # Nothing published means nothing to compare against.
    assert not _is_newer(None, "2026.10.26")


def test_the_version_is_taken_from_the_tools_own_line() -> None:
    """FFmpeg says ``ffmpeg version 6.1.1 Copyright ...``; the number is what matters."""
    assert _version_from_version_line("ffmpeg version 6.1.1 Copyright (c) 2000-2023") == "6.1.1"
    assert _version_from_version_line("ffmpeg version 8.0") == "8.0"
    assert _version_from_version_line(None) is None


# -- the report ---------------------------------------------------------------


def test_the_report_names_both_components() -> None:
    """The screen shows what can be updated."""
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    report = updater.status()
    keys = [component["key"] for component in report["components"]]
    assert keys == [COMPONENT_YTDLP, COMPONENT_FFMPEG]


def test_the_report_carries_the_environment_of_the_application() -> None:
    """The update must land in the environment VyDrill runs in."""
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    report = updater.status()
    assert report["python"] == sys.executable
    assert report["environment"] == str(Path(sys.executable).parent)


def test_the_installed_version_of_the_extractor_is_reported() -> None:
    """The screen says which version is installed."""
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    report = updater.status()
    extractor = next(c for c in report["components"] if c["key"] == COMPONENT_YTDLP)
    assert extractor["installed"]


# -- the update ---------------------------------------------------------------


def test_an_unknown_component_is_refused() -> None:
    """Only the two tools VyDrill depends on can be updated."""
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    with pytest.raises(VyDrillError):
        updater.update("definitely-not-a-component")


def test_a_check_does_not_install_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    """Looking at a component must never change it."""
    calls: list[list[str]] = []

    def _fail(*args, **kwargs):  # pragma: no cover - must never run
        calls.append(list(args[0]))
        raise AssertionError("the installer must not run for a check")

    monkeypatch.setattr(subprocess, "run", _fail)
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    result = updater.update(COMPONENT_YTDLP, check_only=True)
    assert result["ok"] is True
    assert result["checked_only"] is True
    assert result["updated"] is False
    assert calls == []


def test_the_extractor_is_installed_with_the_applications_own_interpreter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The update must not land in a different environment.

    A separate downloader of the user's own, installed somewhere else,
    would be broken by an update that went to the wrong place — which is
    exactly what happened to the user's own downloader before.
    """
    seen: list[list[str]] = []

    class _Result:
        returncode = 0
        stdout = "Successfully installed yt-dlp-2026.11.1"
        stderr = ""

    def _run(command, **kwargs):
        seen.append(list(command))
        return _Result()

    monkeypatch.setattr(subprocess, "run", _run)
    monkeypatch.setattr(ComponentUpdater, "_reload_ytdlp", staticmethod(lambda: "2026.11.1"))

    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    result = updater.update(COMPONENT_YTDLP)

    assert result["ok"] is True
    assert result["updated"] is True
    assert seen, "the installer must have been run"
    command = seen[0]
    assert command[0] == sys.executable
    assert command[1:4] == ["-m", "pip", "install"]
    assert "--upgrade" in command
    # The extractor and the challenge solver are released together, so
    # they are updated together.
    assert "yt-dlp" in command
    assert "yt-dlp-ejs" in command


def test_a_failed_installation_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure has to reach the user rather than pass for a success."""

    class _Result:
        returncode = 1
        stdout = ""
        stderr = "No matching distribution found"

    def _run(command, **kwargs):
        del command, kwargs
        return _Result()

    monkeypatch.setattr(subprocess, "run", _run)

    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    with pytest.raises(VyDrillError) as caught:
        updater.update(COMPONENT_YTDLP)
    assert "No matching distribution" in str(caught.value)


def test_ffmpeg_is_updated_through_its_own_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FFmpeg is delivered by a package, so the package is what is installed."""
    seen: list[list[str]] = []

    class _Result:
        returncode = 0
        stdout = "Successfully installed static-ffmpeg-3.0"
        stderr = ""

    def _run(command, **kwargs):
        del kwargs
        seen.append(list(command))
        return _Result()

    def _clear(self):
        del self
        return []

    monkeypatch.setattr(subprocess, "run", _run)
    monkeypatch.setattr(ComponentUpdater, "_clear_static_ffmpeg_cache", _clear)

    binaries = _StubBinaries()
    updater = ComponentUpdater(binaries=binaries)  # type: ignore[arg-type]
    result = updater.update(COMPONENT_FFMPEG)

    assert result["updated"] is True
    assert seen and "static-ffmpeg" in seen[0]
    # The build itself is cached on the disk, and it has to be fetched again
    # for the update to have any effect.
    assert binaries.fetched is True


def test_only_one_update_runs_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two installations at once would fight over the same environment."""
    updater = ComponentUpdater(binaries=_StubBinaries())  # type: ignore[arg-type]
    assert updater._lock.acquire(blocking=False)
    try:
        with pytest.raises(VyDrillError):
            updater.update(COMPONENT_YTDLP, check_only=True)
    finally:
        updater._lock.release()
