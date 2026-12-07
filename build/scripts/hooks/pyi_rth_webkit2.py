#-----------------------------------------------------------------------------
# Copyright (c) 2024, VyDrill Team
#
# Runtime hook for WebKitGTK: ensure bundled typelibs and libs are found.
# Runs after pyi_rth_gi (which overwrites GI_TYPELIB_PATH), so we append.
#-----------------------------------------------------------------------------

import os
import sys
from pathlib import Path


def _pyi_rthook():
    # The frozen application's _internal directory (where libs live)
    internal = getattr(sys, '_MEIPASS', None)
    if internal is None:
        return

    # Ensure GI_TYPELIB_PATH includes our bundled typelibs
    # pyi_rth_gi sets it to <internal>/gi_typelibs but OVERWRITES any existing.
    # We need to preserve any existing paths and add ours.
    gi_typelibs = str(Path(internal) / 'gi_typelibs')
    if Path(gi_typelibs).is_dir():
        existing = os.environ.get('GI_TYPELIB_PATH', '')
        if existing:
            os.environ['GI_TYPELIB_PATH'] = os.pathsep.join([gi_typelibs, existing])
        else:
            os.environ['GI_TYPELIB_PATH'] = gi_typelibs

    # Ensure LD_LIBRARY_PATH includes internal dir (belt & suspenders;
    # PyInstaller bootloader normally does this, but be safe)
    existing_ld = os.environ.get('LD_LIBRARY_PATH', '')
    if existing_ld:
        os.environ['LD_LIBRARY_PATH'] = os.pathsep.join([internal, existing_ld])
    else:
        os.environ['LD_LIBRARY_PATH'] = internal


_pyi_rthook()
del _pyi_rthook