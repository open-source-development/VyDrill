"""Opening the application in a native desktop window.

VyDrill uses the operating system's own web view, so the shell is a normal
desktop window on every platform:

* Windows — Microsoft Edge WebView2
* macOS — WKWebView
* Linux — WebKitGTK

The window is provided by the ``pywebview`` package, which is a pure-Python
distribution with per-platform wheels. When the platform has no usable web
view (a minimal Linux install without WebKitGTK, for example), VyDrill falls
back to opening the same interface in the user's default browser and says so
clearly, so the application always starts.
"""

from __future__ import annotations

import logging
import sys
import webbrowser
from dataclasses import dataclass

logger = logging.getLogger("vydrill.window")

#: Default window geometry.
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 820
WINDOW_MIN_WIDTH = 960
WINDOW_MIN_HEIGHT = 620


@dataclass(slots=True)
class WindowResult:
    """What happened when the application tried to open a window."""

    opened: bool
    mode: str  # "window" | "browser" | "headless"
    detail: str | None = None


def open_in_browser(url: str) -> WindowResult:
    """Open the interface in the user's default browser."""
    try:
        opened = webbrowser.open(url)
    except Exception as exc:  # pragma: no cover - platform dependent
        logger.exception("could not open a browser", extra={"component": "window"})
        return WindowResult(False, "browser", str(exc))
    if opened:
        return WindowResult(True, "browser")
    return WindowResult(False, "browser", "No default browser could be opened.")


def open_window(
    url: str,
    *,
    title: str = "VyDrill",
    width: int = WINDOW_WIDTH,
    height: int = WINDOW_HEIGHT,
) -> WindowResult:
    """Open the application in a native desktop window.

    Falls back to the browser when no native web view is available.
    """
    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        logger.info(
            "pywebview is not installed; falling back to the browser",
            extra={"component": "window"},
        )
        return open_in_browser(url)

    try:
        webview.create_window(
            title,
            url,
            width=width,
            height=height,
            min_size=(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT),
            resizable=True,
        )
    except Exception as exc:
        logger.warning(
            f"could not create a native window ({exc}); falling back to the browser",
            extra={"component": "window"},
        )
        return open_in_browser(url)

    try:
        # ``start`` blocks until the last window is closed.
        webview.start()
    except Exception as exc:
        logger.warning(
            f"the native web view could not start ({exc}); falling back to the browser",
            extra={"component": "window"},
        )
        return open_in_browser(url)

    return WindowResult(True, "window")


def window_backend_available() -> bool:
    """Whether a native web view can be used on this machine."""
    try:
        import webview  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False
    return sys.platform in {"win32", "darwin", "linux"}
