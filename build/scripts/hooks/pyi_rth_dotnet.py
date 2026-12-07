#-----------------------------------------------------------------------------
# Copyright (c) 2024, VyDrill Team
#
# Runtime hook for the bundled .NET runtime on Windows.
#
# pywebview on Windows uses pythonnet to talk to WinForms/WebView2. pythonnet
# 3.x loads the .NET runtime via clr_loader, which looks for the runtime in
# DOTNET_ROOT (or via the ``dotnet`` muxer on PATH).  We bundle the Windows
# Desktop runtime into the bundle so the app works on a machine with no .NET
# installed at all.  This hook runs early (before webview imports clr) and
# points pythonnet at the bundled runtime directory.
#-----------------------------------------------------------------------------

import os
import sys
from pathlib import Path


def _pyi_rthook():
    # In PyInstaller 6.x onedir builds, sys._MEIPASS points to the _internal
    # folder.  The dotnet/ and webview2/ folders are placed at the bundle root
    # (next to the .exe), so we use the executable's directory.
    exe_dir = Path(sys.executable).parent
    dotnet_root = exe_dir / "dotnet"
    if not dotnet_root.is_dir():
        return

    os.environ["DOTNET_ROOT"] = str(dotnet_root)

    # Also ensure the dotnet host is on PATH for clr_loader
    if str(dotnet_root) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(dotnet_root) + os.pathsep + os.environ.get("PATH", "")

    # pythonnet defaults to the .NET Framework ("netfx") on Windows, which
    # requires a system-wide .NET Framework install and loads mscoree.dll.
    # We ship the .NET 8 Windows Desktop runtime instead, so ask pythonnet
    # for coreclr explicitly.  This must happen before webview imports clr.
    os.environ["PYTHONNET_RUNTIME"] = "coreclr"

    # Point pythonnet to our custom runtimeconfig.json that uses
    # Microsoft.WindowsDesktop.App so System.Windows.Forms/WPF are available.
    runtime_config = dotnet_root / "vydrill.runtimeconfig.json"
    if runtime_config.is_file():
        os.environ["PYTHONNET_CORECLR_RUNTIME_CONFIG"] = str(runtime_config)

    # Pre-load pythonnet and add reference to Microsoft.Win32.SystemEvents
    # so pywebview's winforms platform can import SystemEvents.
    # This must happen before pywebview imports clr.
    try:
        import clr
        clr.AddReference("Microsoft.Win32.SystemEvents")
    except Exception:
        pass


_pyi_rthook()
