"""VyDrill desktop shell — one application for every operating system.

This package is the desktop host. It replaces the former Tauri/Rust host with
a pure-Python shell, so the same application runs on Windows, macOS and
Linux:

* the engine (:mod:`vydrill_engine`) runs in-process — no sidecar binary,
* the React user interface is served over a loopback-only HTTP bridge,
* the bridge is wrapped in a native desktop window by the operating system's
  own web view (WebView2 on Windows, WKWebView on macOS, WebKitGTK on Linux).

The desktop installers are built per operating system and architecture from
this package; see ``BUILD_INSTALLERS.md`` at the repository root for the build
and the verification steps.
"""

from __future__ import annotations

__all__ = ["APP_NAME", "APP_TAGLINE", "__version__"]

__version__ = "1.0.0"
APP_NAME = "VyDrill"
APP_TAGLINE = "From Stream to Storage"
