#-----------------------------------------------------------------------------
# Copyright (c) 2024, VyDrill Team
#
# Hook for WebKit2 GTK typelibs and shared libraries.
# Collects WebKit2-4.1 (and 4.0 fallback) typelibs + shared library closure.
#-----------------------------------------------------------------------------
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks.gi import GiModuleInfo, collect_gi_typelibs
from PyInstaller.utils.hooks import collect_system_data_files, collect_dynamic_libs
from PyInstaller import compat

# Try WebKit2 4.1 first, fallback to 4.0
webkit_versions = ["4.1", "4.0"]

# Collect typelibs
datas = []
binaries = []

for version in webkit_versions:
    try:
        info = GiModuleInfo("WebKit2", version)
        if info.available:
            datas += collect_gi_typelibs(info)
            # Also collect JavaScriptCore
            js_info = GiModuleInfo("JavaScriptCore", version)
            if js_info.available:
                datas += collect_gi_typelibs(js_info)
            break
    except Exception:
        pass

# Collect shared library closure for WebKitGTK
# We use collect_dynamic_libs to get the closure, then filter out core system libs
CORE_SYSTEM_LIBS = {
    "libc.so.6", "libm.so.6", "libstdc++.so.6", "libgcc_s.so.1",
    "libpthread.so.0", "libdl.so.2", "librt.so.1", "libresolv.so.2",
    "ld-linux-x86-64.so.2", "ld-linux.so.2",
    "libc.so", "libm.so", "libstdc++.so", "libgcc_s.so",
    "libpthread.so", "libdl.so", "librt.so", "libresolv.so",
}

# Collect from the actual libraries
for lib_name in ["libwebkit2gtk-4.1.so.0", "libjavascriptcoregtk-4.1.so.0",
                 "libwebkit2gtk-4.0.so.0", "libjavascriptcoregtk-4.0.so.0"]:
    try:
        libs = collect_dynamic_libs(lib_name)
        # Filter out core system libs and deduplicate by soname
        seen_sonames = set()
        filtered = []
        for src, dest in libs:
            soname = os.path.basename(dest)
            # Remove version suffix for comparison (libfoo.so.0.1.2 -> libfoo.so.0)
            base_soname = soname.split('.so.')[0] + '.so.' + soname.split('.so.')[-1].split('.')[0]
            if base_soname in CORE_SYSTEM_LIBS or soname in CORE_SYSTEM_LIBS:
                continue
            if soname not in seen_sonames:
                seen_sonames.add(soname)
                # Place in _internal/webview-runtime/
                filtered.append((src, os.path.join("webview-runtime", soname)))
        binaries.extend(filtered)
    except Exception:
        pass

# Deduplicate binaries by destination
unique_binaries = {}
for src, dest in binaries:
    if dest not in unique_binaries:
        unique_binaries[dest] = src
binaries = [(src, dest) for dest, src in unique_binaries.items()]