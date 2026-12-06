"""Tests for the native desktop window."""

from __future__ import annotations

import os
import platform
from pathlib import Path

from vydrill_desktop import window


def test_user_installed_typelibs_are_made_visible(monkeypatch, tmp_path: Path) -> None:
    """The WebKitGTK typelib is sometimes installed for the user only.

    The system search path does not always include the user's own data
    directory, so it is added explicitly — otherwise the window cannot be
    opened on a machine where everything else is already there.
    """
    typelibs = tmp_path / ".local" / "share" / "girepository-1.0"
    typelibs.mkdir(parents=True)
    (typelibs / "WebKit2-4.1.typelib").write_bytes(b"")

    monkeypatch.setattr(window, "_typelib_directories", lambda: [str(typelibs)])
    monkeypatch.delenv("GI_TYPELIB_PATH", raising=False)

    window._ensure_typelib_path()

    assert os.environ["GI_TYPELIB_PATH"] == str(typelibs)


def test_an_existing_typelib_path_is_kept(monkeypatch, tmp_path: Path) -> None:
    """The user's own setting must not be thrown away."""
    typelibs = tmp_path / "typelibs"
    typelibs.mkdir()
    monkeypatch.setattr(window, "_typelib_directories", lambda: [str(typelibs)])
    monkeypatch.setenv("GI_TYPELIB_PATH", "/usr/lib/girepository-1.0")

    window._ensure_typelib_path()

    assert "/usr/lib/girepository-1.0" in os.environ["GI_TYPELIB_PATH"]
    assert str(typelibs) in os.environ["GI_TYPELIB_PATH"]


def test_the_process_architecture_follows_the_pointer_width(monkeypatch) -> None:
    """The architecture of the process is the width of a pointer.

    ``platform.machine()`` cannot be used for this: on Windows it reports the
    architecture of the *host*, so a 32-bit interpreter under WOW64 on a
    64-bit Windows reports ``AMD64``.
    """
    monkeypatch.setattr(window.struct, "calcsize", lambda _fmt: 4)
    assert window._process_architecture() == "x86"

    monkeypatch.setattr(window.struct, "calcsize", lambda _fmt: 8)
    assert window._process_architecture() == "x64"


def test_a_32_bit_process_uses_the_x86_webview2_runtime(
    monkeypatch, tmp_path: Path
) -> None:
    """The bundled runtime must match the process, not the machine.

    A 32-bit VyDrill running under WOW64 on a 64-bit Windows must still load
    the x86 WebView2 runtime.  Handing it the x64 one makes WebView2 fail
    with ``Bad format. (0x8007000B)`` and the window never opens.
    """
    for arch in ("x86", "x64"):
        folder = tmp_path / "webview2" / arch
        folder.mkdir(parents=True)
        (folder / "msedgewebview2.exe").write_bytes(b"")

    monkeypatch.setattr(window, "_bundle_root", lambda: tmp_path)
    monkeypatch.setattr(window.sys, "platform", "win32")
    # A 32-bit process on a 64-bit Windows: the host is AMD64.
    monkeypatch.setattr(window.struct, "calcsize", lambda _fmt: 4)
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")

    selected = window._bundled_webview2_runtime()

    assert selected == tmp_path / "webview2" / "x86"


def test_a_64_bit_process_uses_the_x64_webview2_runtime(
    monkeypatch, tmp_path: Path
) -> None:
    """The other half of the same rule."""
    for arch in ("x86", "x64"):
        folder = tmp_path / "webview2" / arch
        folder.mkdir(parents=True)
        (folder / "msedgewebview2.exe").write_bytes(b"")

    monkeypatch.setattr(window, "_bundle_root", lambda: tmp_path)
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(window.struct, "calcsize", lambda _fmt: 8)

    selected = window._bundled_webview2_runtime()

    assert selected == tmp_path / "webview2" / "x64"
