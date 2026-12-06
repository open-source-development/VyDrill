"""Reading and writing text on the system clipboard.

Every desktop application offers a right-click menu with *Paste* in it. The
web view VyDrill runs in does not: the native toolkits' context menus are
either disabled or empty, so the mouse cannot paste at all and the keyboard
shortcut is the only way in. That is a poor answer for a field whose whole
purpose is to receive a URL somebody copied elsewhere.

VyDrill therefore talks to the clipboard itself and offers a **Paste** button
and a right-click menu of its own, so the mouse works as well as the
keyboard. The same native path is used for **Copy**, which is important in
Android's WebView because the browser's own clipboard API is unavailable on
the older releases that VyDrill still supports.

The clipboard is reached with whatever the machine actually provides:

* **Windows** — the ``user32`` clipboard API, through :mod:`ctypes`. No
  subprocess, no extra package.
* **macOS** — ``pbpaste`` and ``pbcopy``, which are part of the operating
  system.
* **Linux** — the GTK clipboard, through the ``Gdk`` bindings the desktop
  shell already needs. The shell makes those bindings importable before the
  window opens, so they are available here too. When they are not, the
  command-line tools (``wl-paste``/``wl-copy``, ``xclip``, ``xsel``) are
  tried.
* **Android** — the app's token-protected native control endpoint.
"""

from __future__ import annotations

import contextlib
import shutil
import subprocess
import sys
import threading

from ..diagnostics.logging import get_logger

logger = get_logger("clipboard")

#: How long the GTK clipboard read waits for the main loop to answer.
GTK_TIMEOUT_SECONDS = 2.0

#: The command-line clipboard readers, in the order they are tried.
_LINUX_READERS: tuple[tuple[str, ...], ...] = (
    ("wl-paste", "--no-newline"),
    ("xclip", "-selection", "clipboard", "-o"),
    ("xsel", "--clipboard", "--output"),
)

#: The command-line clipboard writers, in the order they are tried.
_LINUX_WRITERS: tuple[tuple[str, ...], ...] = (
    ("wl-copy",),
    ("xclip", "-selection", "clipboard"),
    ("xsel", "--clipboard", "--input"),
)


def read_text() -> str | None:
    """Return the text on the clipboard, or ``None`` when it cannot be read.

    An **empty** clipboard yields an empty string, which is not the same as
    *the clipboard could not be read*: the first means "there is nothing to
    paste", the second means "the machine would not say".
    """
    try:
        from .paths import detect_platform

        if detect_platform() == "android":
            from .android import read_clipboard_text

            return read_clipboard_text()
        if sys.platform == "win32":
            return _read_windows()
        if sys.platform == "darwin":
            return _read_macos()
        return _read_linux()
    except Exception:  # pragma: no cover - defensive
        logger.warning("could not read the clipboard", extra={"component": "clipboard"})
        return None


def write_text(text: str) -> bool:
    """Put text on the system clipboard and report whether it worked.

    The operation is explicit: it is only reached when the user chooses
    **Copy** in VyDrill's own text menu.
    """
    try:
        from .paths import detect_platform

        if detect_platform() == "android":
            from .android import write_clipboard_text

            return write_clipboard_text(text)
        if sys.platform == "win32":
            return _write_windows(text)
        if sys.platform == "darwin":
            return _write_macos(text)
        return _write_linux(text)
    except Exception:  # pragma: no cover - defensive
        logger.warning("could not write the clipboard", extra={"component": "clipboard"})
        return False


# -- Windows -----------------------------------------------------------------


def _write_windows(text: str) -> bool:
    """Write text through the Windows Unicode clipboard API.

    The memory allocated for the clipboard text is handed to Windows by
    ``SetClipboardData``.  From that point on Windows owns it and must free
    it; until then this function owns the handle and releases it on every
    failure path.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.cdll.LoadLibrary("user32")
    kernel32 = ctypes.cdll.LoadLibrary("kernel32")

    cf_unicodetext = 13
    gmem_moveable = 0x0002

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    opened = False
    handle: int | None = None
    try:
        if not user32.OpenClipboard(None):
            return False
        opened = True

        if not user32.EmptyClipboard():
            return False

        buffer = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buffer)
        handle = kernel32.GlobalAlloc(gmem_moveable, size)
        if not handle:
            return False

        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return False
        try:
            ctypes.memmove(pointer, buffer, size)
        finally:
            with contextlib.suppress(Exception):
                kernel32.GlobalUnlock(handle)

        if not user32.SetClipboardData(cf_unicodetext, handle):
            return False

        # Windows now owns the memory and will release it with the clipboard.
        handle = None
        return True
    except Exception:  # pragma: no cover - defensive
        return False
    finally:
        if handle is not None:
            with contextlib.suppress(Exception):
                kernel32.GlobalFree(handle)
        if opened:
            with contextlib.suppress(Exception):
                user32.CloseClipboard()


def _read_windows() -> str | None:
    """Read the clipboard through the ``user32`` API."""
    import ctypes
    from ctypes import wintypes

    # ``WinDLL`` only exists on Windows, so the libraries are loaded through
    # ``cdll``, which is there on every platform: the module has to import
    # everywhere, even though this function only ever runs on Windows.
    user32 = ctypes.cdll.LoadLibrary("user32")
    kernel32 = ctypes.cdll.LoadLibrary("kernel32")

    cf_unicodetext = 13

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    if not user32.OpenClipboard(None):
        return None
    try:
        if not user32.IsClipboardFormatAvailable(cf_unicodetext):
            return ""
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.c_wchar_p(pointer).value or ""
        finally:
            kernel32.GlobalUnlock(handle)
            with contextlib.suppress(Exception):
                kernel32.GlobalFree(handle)
    finally:
        user32.CloseClipboard()


# -- macOS ------------------------------------------------------------------


def _read_macos() -> str | None:
    """Read the clipboard with ``pbpaste``."""
    pbpaste = shutil.which("pbpaste") or "/usr/bin/pbpaste"
    try:
        completed = subprocess.run(
            [pbpaste],
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.decode("utf-8", errors="replace")


def _write_macos(text: str) -> bool:
    """Put text on the macOS clipboard with ``pbcopy``."""
    pbcopy = shutil.which("pbcopy") or "/usr/bin/pbcopy"
    try:
        completed = subprocess.run(
            [pbcopy],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


# -- Linux ------------------------------------------------------------------


def _read_linux() -> str | None:
    """Read the clipboard on Linux.

    The GTK clipboard is tried first, because it is the one that works on
    every desktop — Wayland included — and the shell has already made the
    bindings importable. The command-line tools are the fallback for a
    machine whose web view runs without them.
    """
    text = _read_linux_gtk()
    if text is not None:
        return text
    return _read_linux_tools()


def _read_linux_gtk() -> str | None:
    """Read the clipboard through the GTK bindings.

    GTK's own read waits for the application that owns the clipboard to hand
    the data over, so it is given a thread of its own and a deadline: a
    clipboard owner that has gone away must not be able to hang the
    interface.
    """
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk  # type: ignore[import-not-found]
    except (ImportError, ValueError):
        return None

    try:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    except Exception:
        return None
    if clipboard is None:
        return None

    answer: dict[str, str | None] = {}

    def _worker() -> None:
        try:
            answer["text"] = clipboard.wait_for_text()
        except Exception:
            answer["text"] = None

    reader = threading.Thread(target=_worker, name="vydrill-clipboard", daemon=True)
    reader.start()
    reader.join(GTK_TIMEOUT_SECONDS)
    if reader.is_alive():
        return None
    return answer.get("text")


def _read_linux_tools() -> str | None:
    """Read the clipboard with the command-line tools, when they exist."""
    for command in _LINUX_READERS:
        if shutil.which(command[0]) is None:
            continue
        try:
            completed = subprocess.run(
                list(command),
                capture_output=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if completed.returncode == 0:
            return completed.stdout.decode("utf-8", errors="replace")
    return None


def _write_linux(text: str) -> bool:
    """Put text on the Linux clipboard.

    GTK is tried first because it works on every desktop, Wayland included.
    The command-line tools are the fallback for a machine whose web view runs
    without the desktop bindings.
    """
    if _write_linux_gtk(text):
        return True
    return _write_linux_tools(text)


def _write_linux_gtk(text: str) -> bool:
    """Put text on the Linux clipboard through the GTK bindings."""
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk  # type: ignore[import-not-found]
    except (ImportError, ValueError):
        return False

    try:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        if clipboard is None:
            return False
        clipboard.set_text(text, -1)
        # Keep the value after the application closes. Without this call GTK
        # may hand the selection back to the old owner as soon as the process
        # exits.
        clipboard.store()
        return True
    except Exception:
        return False


def _write_linux_tools(text: str) -> bool:
    """Put text on the Linux clipboard with the command-line tools."""
    payload = text.encode("utf-8")
    for command in _LINUX_WRITERS:
        if shutil.which(command[0]) is None:
            continue
        try:
            completed = subprocess.run(
                list(command),
                input=payload,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if completed.returncode == 0:
            return True
    return False


__all__ = ["read_text", "write_text"]
