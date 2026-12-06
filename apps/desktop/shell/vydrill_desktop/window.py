"""Opening the application in a native desktop window.

VyDrill's desktop shell uses the operating system's own web view, so it is a
normal desktop window on every platform:

* Windows — Microsoft Edge WebView2
* macOS — WKWebView
* Linux — WebKitGTK

The window is provided by the ``pywebview`` package, which is a pure-Python
distribution with per-platform wheels. The native window and a normal local
browser use the same loopback bridge, production interface and engine; they
are two ways to view the same application, not separate implementations.
"""

from __future__ import annotations

import logging
import os
import shutil
import struct
import subprocess
import sys
import sysconfig
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("vydrill.window")

#: Default window geometry.
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 820
WINDOW_MIN_WIDTH = 800
WINDOW_MIN_HEIGHT = 600

#: The name of the application icon, looked up inside the package's assets.
ICON_NAME = "icon.png"

#: The folder (inside the bundle) that holds the WebView2 runtime, when one
#: was bundled with the application.
WEBVIEW2_RUNTIME_DIR = "webview2"


@dataclass(slots=True)
class WindowResult:
    """What happened when the application tried to open a window."""

    opened: bool
    mode: str  # "window" | "headless"
    detail: str | None = None


#: The window that is currently open.
#:
#: The application has to be able to close it when the operating system asks
#: the process to stop, and the signal arrives on a thread of the toolkit's
#: choosing — so the reference lives here rather than in a local.
_active_window: Any | None = None


def active_window() -> Any | None:
    """Return the window that is currently open, if there is one."""
    return _active_window


def close_window() -> bool:
    """Close the open window. Safe to call from any thread.

    pywebview's own ``destroy()`` schedules the close on the toolkit's event
    loop, so this does not touch the window from the wrong thread. It is how
    a ``SIGTERM`` reaches the window: the signal handler cannot interrupt a
    native event loop by raising an exception, because the loop is not
    running Python code at the moment the signal arrives.

    Returns:
        ``True`` when a window was closed, ``False`` when there was none.
    """
    global _active_window

    window = _active_window
    _active_window = None
    if window is None:
        return False

    try:
        window.destroy()
    except Exception:  # pragma: no cover - defensive
        logger.warning(
            "could not close the window cleanly",
            extra={"component": "window"},
        )
        return False
    return True


def _system_site_packages() -> list[str]:
    """Return the system interpreter's site-package directories.

    On Linux the GTK bindings (``python3-gi``) are installed into the *system*
    interpreter's package directory, which a virtual environment does not see
    by default. The directory is derived from the interpreter that owns the
    environment rather than hard-coded, so it stays correct when the Python
    version changes.
    """
    base = getattr(sys, "base_prefix", sys.prefix)
    if base == sys.prefix:
        # Not a virtual environment: the system packages are already visible.
        return []

    candidates: list[str] = []
    for scheme in ("posix_prefix", "nt_prefix"):
        try:
            paths = sysconfig.get_paths(scheme, vars={"base": base, "platbase": base})
        except (KeyError, ValueError):  # pragma: no cover - defensive
            continue
        for key in ("purelib", "platlib"):
            path = paths.get(key)
            if path:
                candidates.append(path)

    # Debian and Ubuntu use "dist-packages" rather than "site-packages".
    base_path = Path(base)
    candidates.extend(str(path) for path in sorted(base_path.glob("lib/python3*/dist-packages")))
    candidates.extend(str(path) for path in sorted(base_path.glob("lib64/python3*/site-packages")))

    # Keep the order but drop duplicates.
    seen: set[str] = set()
    ordered: list[str] = []
    for path in candidates:
        if path not in seen:
            seen.add(path)
            ordered.append(path)
    return ordered


def _typelib_directories() -> list[str]:
    """Return the directories that may hold user-installed typelibs.

    The WebKitGTK typelib is sometimes installed for the user only.  The
    system search path does not always include the user's own data
    directory, so it is added explicitly — otherwise the window cannot be
    opened on a machine where everything else is already there.
    """
    home = Path.home()
    candidates = (
        home / ".local" / "share" / "girepository-1.0",
        home / ".local" / "lib" / "girepository-1.0",
    )
    return [str(path) for path in candidates if path.is_dir()]


def _ensure_typelib_path() -> None:
    """Make user-installed typelibs visible to GObject introspection.

    The environment variable has to be set before the introspection
    repository reads its search path, so this runs before ``gi`` is
    imported for the first time.
    """
    directories = _typelib_directories()
    if not directories:
        return
    existing = os.environ.get("GI_TYPELIB_PATH", "")
    if existing:
        directories.append(existing)
    os.environ["GI_TYPELIB_PATH"] = os.pathsep.join(directories)


def _gtk_bindings_importable() -> bool:
    """Whether the GTK Python bindings can be imported right now."""
    try:
        import gi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False
    return True


def ensure_gtk_importable() -> None:
    """Make the system GTK bindings importable from this interpreter.

    A virtual environment created without ``--system-site-packages`` cannot
    see ``python3-gi``, so the window never opens — even though GTK is
    perfectly installed on the machine. Rather than making every user
    recreate their environment, the system package directories are added to
    the path when (and only when) the bindings are genuinely missing.

    The directories are **appended**, not prepended, so a package installed
    inside the environment always wins over the system copy of the same name.

    The GTK backend is also named outright, so that the web view library does
    not go looking for Qt on a KDE desktop and print a traceback about a
    backend that was never wanted.
    """
    if sys.platform != "linux":
        return

    # The typelib search path is set before anything imports ``gi``, because
    # the introspection repository reads it once, when it is created.
    _ensure_typelib_path()

    # The backend is named outright. On a KDE desktop the web view library
    # asks for Qt first — and prints a whole traceback when Qt is not
    # installed — even though the bindings VyDrill needs are the GTK ones,
    # which are right there. The traceback is noise about a backend that
    # was never wanted. A user who wants another backend can still name it
    # in the environment; this only fills in a blank.
    os.environ.setdefault("PYWEBVIEW_GUI", "gtk")

    if _gtk_bindings_importable():
        # Already importable: nothing to do.
        return

    for path in _system_site_packages():
        if path not in sys.path:
            sys.path.append(path)

    if not _gtk_bindings_importable():
        # Still missing. The caller reports this in the runtime hint.
        return

    logger.info(
        "made the system GTK bindings importable",
        extra={"component": "window"},
    )


def use_classic_scrollbars() -> None:
    """Keep the scrollbars of the window visible on the GTK desktop.

    WebKitGTK follows the desktop's overlay scrollbars, which slide out of
    sight until the pointer happens to move over them.  A page that can
    only be moved with the wheel then looks as if it were frozen: the user
    sees no way to reach the options below the fold.  The ordinary,
    always-present scrollbar can be dragged, which is what the interface
    was designed for.
    """
    if sys.platform != "linux":
        return
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # type: ignore[import-not-found]

        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-enable-overlay-scrollbars", False)
    except Exception as exc:  # pragma: no cover - depends on the desktop
        logger.info(
            f"could not switch the desktop to classic scrollbars ({exc})",
            extra={"component": "window"},
        )


def raise_window() -> bool:
    """Bring the open window to the front. Safe to call from any thread.

    Used when a second copy of the application is started: rather than
    opening a second window in exactly the same place — which hides the
    first one and leaves the user with two engines and one visible window —
    the existing window is raised and brought into focus.

    Returns:
        ``True`` when a window was raised, ``False`` when there was none.
    """
    window = _active_window
    if window is None:
        return False

    try:
        # ``restore`` deiconifies and presents the window, which is what
        # "bring to the front" means on every desktop.
        window.restore()
    except Exception:  # pragma: no cover - defensive
        logger.warning(
            "could not raise the window",
            extra={"component": "window"},
        )
        return False
    return True


def resolve_icon() -> Path | None:
    """Return the application icon, when it is available.

    The icon is a package resource, so it is found next to this module. A
    missing icon is not an error — the window still opens, it just carries the
    platform's default icon.
    """
    # On Windows with edgechromium backend, .ico format is required.
    # On other platforms, .png works fine.
    if sys.platform == "win32":
        candidate = Path(__file__).resolve().parent / "assets" / "icon.ico"
    else:
        candidate = Path(__file__).resolve().parent / "assets" / ICON_NAME
    return candidate if candidate.is_file() else None


def _bundle_root() -> Path:
    """Return the directory the frozen application lives in.

    Inside a PyInstaller bundle this is the folder that holds the
    executable (and, in onedir mode, the ``_internal`` folder next to it).
    Outside a bundle it is the folder the application was started from.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def _process_architecture() -> str:
    """Return the architecture of the *running process*: ``x86`` or ``x64``.

    ``platform.machine()`` cannot answer this question on Windows.  It
    reports the architecture of the **host**, not of the process: since
    Python 3.12 it asks WMI for the CPU architecture, so a 32-bit interpreter
    running under WOW64 on a 64-bit Windows reports ``AMD64``.

    Choosing the WebView2 runtime by that answer hands a 64-bit runtime to a
    32-bit process, which then fails to start with
    ``Bad format. (0x8007000B)``.  The width of a pointer is the width of the
    process itself, so it answers the question that is actually being asked.
    """
    return "x64" if struct.calcsize("P") * 8 == 64 else "x86"


def _bundled_webview2_runtime() -> Path | None:
    """Return the bundled WebView2 runtime folder, when there is one.

    The installer ships a fixed-version WebView2 runtime so the window
    opens on a machine that has no Edge installed at all.  The runtime is
    stored as ``<bundle>/webview2/<arch>``, and the folder that WebView2
    itself wants is the one that holds ``msedgewebview2.exe``.
    """
    root = _bundle_root() / WEBVIEW2_RUNTIME_DIR
    if not root.is_dir():
        return None

    # The architecture folder matches the running interpreter.
    candidates: list[Path] = []
    if sys.platform == "win32":
        candidates.extend([root / _process_architecture(), root])
    else:  # pragma: no cover - only Windows uses WebView2
        candidates.append(root)

    for candidate in candidates:
        if not candidate.is_dir():
            continue
        # WebView2 wants the folder that holds the browser executable.
        for entry in sorted(candidate.iterdir()):
            if entry.is_dir() and (entry / "msedgewebview2.exe").is_file():
                return entry
        if (candidate / "msedgewebview2.exe").is_file():
            return candidate
    return None


def _configure_webview2(webview_module: Any) -> str | None:
    """Point the web view at the bundled WebView2 runtime, when there is one.

    Without this, pywebview looks for Edge in the Windows registry and
    falls back to the Internet Explorer control when Edge is missing.  The
    Internet Explorer control cannot render the interface, so the window
    opens blank — or not at all.

    Returns:
        The runtime folder that was selected, or ``None`` when the system's
        own WebView2 should be used.
    """
    if sys.platform != "win32":
        return None

    runtime = _bundled_webview2_runtime()
    if runtime is None:
        return None

    try:
        webview_module.settings["WEBVIEW2_RUNTIME_PATH"] = str(runtime)
    except Exception:  # pragma: no cover - defensive
        logger.warning(
            "could not select the bundled WebView2 runtime",
            extra={"component": "window"},
        )
        return None

    logger.info(
        "using the bundled WebView2 runtime",
        extra={"component": "window", "runtime": str(runtime)},
    )
    return str(runtime)


def open_in_browser(url: str) -> bool:
    """Open the application in the machine's default browser.

    The native window and a browser show exactly the same interface — the
    same bridge, the same production build, the same engine — so a machine
    without a usable web view is still perfectly usable.  The window is a
    convenience, not the application.

    Returns:
        ``True`` when a browser was started, ``False`` when none could be.
    """
    try:
        opened = webbrowser.open(url)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(
            f"could not open a browser ({exc})",
            extra={"component": "window"},
        )
        return False

    if opened:
        logger.info(
            "opened the application in the default browser",
            extra={"component": "window"},
        )
    return bool(opened)


def open_window(
    url: str,
    *,
    title: str = "VyDrill",
    width: int = WINDOW_WIDTH,
    height: int = WINDOW_HEIGHT,
) -> WindowResult:
    """Open the application in a native desktop window.

    This is the native presentation of the same interface available at the
    bridge's plain local URL. When no native web view is available the caller
    is told why, so it can print an actionable message.
    """
    global _active_window

    # On Windows, force the edgechromium (WebView2) backend. The default
    # "winforms" backend uses the legacy IE-based WebBrowser control and
    # fails with .NET Core internals. edgechromium uses WebView2 directly.
    if sys.platform == "win32":
        os.environ.setdefault("PYWEBVIEW_GUI", "edgechromium")

    # The GTK bindings live in the system interpreter's package directory,
    # which a virtual environment does not see by default. Make them visible
    # before pywebview tries to load its GTK backend, so the window opens
    # instead of failing with "You must have either QT or GTK with Python
    # extensions installed".
    ensure_gtk_importable()

    # The desktop's overlay scrollbars hide themselves, which makes a long
    # page look as if it could not be scrolled.
    use_classic_scrollbars()

    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        logger.info(
            "pywebview is not installed; no native window can be opened",
            extra={"component": "window"},
        )
        return WindowResult(
            False,
            "window",
            "The desktop window component (pywebview) is not installed. "
            "Install it with: pip install pywebview",
        )

    # Use the WebView2 runtime that was bundled with the application, so the
    # window opens even on a machine without Edge installed.
    _configure_webview2(webview)

    # Debug: verify settings are visible
    logger.debug(f"WEBVIEW2_RUNTIME_PATH = {webview.settings.get('WEBVIEW2_RUNTIME_PATH')}")
    logger.debug(f"PYWEBVIEW_GUI = {os.environ.get('PYWEBVIEW_GUI')}")

    icon = resolve_icon()

    try:
        # The icon is a property of the **run**, not of the window: pywebview
        # takes it in ``start()``. Passing it to ``create_window()`` is not
        # part of its signature and raises a ``TypeError``, which would stop
        # the window from opening at all.
        window = webview.create_window(
            title,
            url,
            width=width,
            height=height,
            min_size=(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT),
            resizable=True,
        )
    except Exception as exc:
        logger.warning(
            f"could not create a native window ({exc})",
            extra={"component": "window"},
        )
        return WindowResult(False, "window", f"The desktop window could not be created: {exc}")

    # Remember the window so that a signal can close it.
    _active_window = window

    try:
        # ``start`` blocks until the last window is closed.
        webview.start(icon=str(icon) if icon is not None else None)
    except Exception as exc:
        logger.warning(
            f"the native web view could not start ({exc})",
            extra={"component": "window"},
        )
        return WindowResult(
            False,
            "window",
            f"The desktop web view could not start: {exc}.{_runtime_hint()}",
        )
    finally:
        _active_window = None

    return WindowResult(True, "window")


def _runtime_hint() -> str:
    """Explain what is missing from the machine's web-view runtime.

    Two different things are called "the WebKitGTK runtime", and the fix is
    different for each:

    * the **shared libraries and typelibs**, which apt installs as
      ``libwebkit2gtk-4.1-0`` and ``gir1.2-gtk-3.0``;
    * the **Python bindings** that reach them, which apt installs as
      ``python3-gi`` and ``python3-gi-cairo``.

    The second one is the trap: a virtual environment does not see the
    system interpreter's ``dist-packages`` by default, so a machine whose
    GTK is perfectly installed still cannot open a window. The message has
    to name the half that is actually absent, or the user installs
    something they already have.
    """
    if sys.platform != "linux":
        return ""

    try:
        import gi  # type: ignore[import-not-found]
    except ImportError:
        return (
            " The GTK Python bindings are not importable from this interpreter."
            " Install them with: sudo apt install python3-gi python3-gi-cairo"
            " gir1.2-gtk-3.0 libwebkit2gtk-4.1-0."
            " If you are using a virtual environment, it also has to see the"
            " system packages — recreate it with"
            " 'python3 -m venv --system-site-packages .venv', or add"
            " /usr/lib/python3/dist-packages to the interpreter's path."
        )

    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gtk, WebKit2  # type: ignore[import-not-found]  # noqa: F401
    except (ImportError, ValueError) as exc:
        return (
            f" The GTK or WebKit2 library is not available to this interpreter"
            f" ({exc}). Install it with:"
            " sudo apt install libwebkit2gtk-4.1-0 gir1.2-gtk-3.0"
        )

    return ""


def window_backend_available() -> bool:
    """Whether a native web view can be used on this machine."""
    try:
        import webview  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False
    return sys.platform in {"win32", "darwin", "linux"}
