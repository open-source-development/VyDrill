#-----------------------------------------------------------------------------
# Copyright (c) 2024, VyDrill Team
#
# Hook for JavaScriptCore 4.1 (and 4.0 fallback).
# Collects typelib + direct shared libs. Transitive closure is added post-build.
#-----------------------------------------------------------------------------

from PyInstaller.utils.hooks.gi import GiModuleInfo


def hook(hook_api):
    # Try JavaScriptCore 4.1 first, fallback to 4.0
    for version in ("4.1", "4.0"):
        module_info = GiModuleInfo("JavaScriptCore", version)
        if module_info.available:
            binaries, datas, hiddenimports = module_info.collect_typelib_data()
            hook_api.add_datas(datas)
            hook_api.add_binaries(binaries)
            hook_api.add_imports(*hiddenimports)
            break