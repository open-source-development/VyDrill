"""Tests for the native clipboard bridge."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from vydrill_engine.platform import clipboard, paths


def test_android_uses_the_native_control_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    copied: list[str] = []

    monkeypatch.setattr(paths, "detect_platform", lambda: "android")
    monkeypatch.setattr(
        "vydrill_engine.platform.android.write_clipboard_text",
        lambda text: copied.append(text) or True,
    )

    assert clipboard.write_text("https://example.test/video") is True
    assert copied == ["https://example.test/video"]


def test_macos_writes_with_pbcopy(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    monkeypatch.setattr(clipboard.shutil, "which", lambda _name: "/usr/bin/pbcopy")
    monkeypatch.setattr(
        clipboard.subprocess,
        "run",
        lambda command, **kwargs: calls.append({"command": command, **kwargs})
        or subprocess.CompletedProcess(command, 0),
    )

    assert clipboard._write_macos("hello") is True
    assert calls[0]["command"] == ["/usr/bin/pbcopy"]
    assert calls[0]["input"] == b"hello"


def test_linux_falls_back_to_the_command_line_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    monkeypatch.setattr(clipboard, "_write_linux_gtk", lambda _text: False)
    monkeypatch.setattr(
        clipboard.shutil,
        "which",
        lambda name: "/usr/bin/xclip" if name == "xclip" else None,
    )
    monkeypatch.setattr(
        clipboard.subprocess,
        "run",
        lambda command, **kwargs: calls.append({"command": command, **kwargs})
        or subprocess.CompletedProcess(command, 0),
    )

    assert clipboard._write_linux("hello") is True
    assert calls[0]["command"] == ["xclip", "-selection", "clipboard"]
    assert calls[0]["input"] == b"hello"


def test_linux_reports_a_writer_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clipboard, "_write_linux_gtk", lambda _text: False)
    monkeypatch.setattr(clipboard.shutil, "which", lambda _name: None)

    assert clipboard._write_linux("hello") is False
