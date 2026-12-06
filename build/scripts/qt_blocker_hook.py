#!/usr/bin/env python3
"""PyInstaller runtime hook: block Qt web-view backends.

PyInstaller's dependency analysis sees pywebview's optional Qt imports and
bundles PyQt5 / PySide even though we only ever use the GTK backend on
Linux.  This hook removes those modules so they are never loaded, keeping
the bundle small.
"""

import sys

_QT_MODULES = (
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "qtpy",
    "qtpy.QtCore",
    "qtpy.QtGui",
    "qtpy.QtWebEngine",
    "qtpy.QtWebEngineWidgets",
)

for _mod in _QT_MODULES:
    sys.modules[_mod] = None  # type: ignore[assignment]
