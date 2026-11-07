"""VyDrill desktop shell — one application for every operating system.

This package is the desktop host. It replaces the former Tauri/Rust host with
a pure-Python shell so the application can be installed and run on Windows,
macOS and Linux from a single, OS-neutral distribution:

* the engine (:mod:`vydrill_engine`) runs in-process — no sidecar binary,
* the React user interface is served over a loopback-only HTTP bridge,
* the bridge is wrapped in a native desktop window by the operating system's
  own web view (WebView2 on Windows, WKWebView on macOS, WebKitGTK on Linux).

No ``.exe``, ``.deb``, ``.pkg`` or ``.apk`` is produced, and no per-OS build
step exists. See ``docs/ARCHITECTURE.md`` §10 for the controlling design.
"""

from __future__ import annotations

__all__ = ["APP_NAME", "APP_TAGLINE", "__version__"]

__version__ = "1.0.0"
APP_NAME = "VyDrill"
APP_TAGLINE = "From Stream to Storage"
