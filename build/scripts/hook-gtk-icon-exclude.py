#!/usr/bin/env python3
"""PyInstaller hook: exclude GTK icon theme from the bundle.

The Adwaita icon theme is ~176MB and is always present on target systems.
Excluding it keeps the bundle small. GTK will fall back to the system theme.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

# Override the default GTK hook data collection to skip /usr/share/icons
# This hook is used via --additional-hooks-dir

# We don't actually use collect_data_files here — instead we ensure the
# hook-gi.repository.Gtk doesn't pull in /usr/share/icons by returning
# an empty list for that path.
# PyInstaller hook API: returning a list of (src, dest) tuples from
# `get_data_files()` or `datas` variable.

# The actual exclusion is done by not having the share/icons path in the
# collected data. Since we can't easily modify the upstream hook, we use
# a runtime hook to delete the icons folder after collection.

import sys

# The hook returns an empty datas list for the icons — but PyInstaller
# still processes the upstream hook. The cleanest way is to use a
# runtime hook to remove the folder, but that's wasteful.
# Instead, we monkey-patch the hook's collection.

# Actually, the best approach: use --exclude-module for the gi hook?
# No. The simplest: add a hook that returns no data for icons.

# For now, we'll use a spec-level exclusion by filtering the datas list.
# But PyInstaller doesn't have that in the hook API easily.
# 
# Workaround: post-process in the build script to remove the icons folder.
# This is done in _build_pyinstaller after the build.

# This file is kept as a marker; the actual exclusion happens in build_installers.py

datas = []  # empty: we don't add any data files