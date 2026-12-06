#!/usr/bin/env python3
"""
Patch pywebview 6.2.1 for .NET Core (coreclr) compatibility.

Applied to the installed pywebview in a Wine prefix's site-packages.

Changes:
1. winforms.py: Add clr.AddReference('Microsoft.Win32.SystemEvents') for coreclr.
2. winforms.py: Replace eager OpenFolderDialog class body with lazy init + fallback (from upstream master).
3. lib/: Replace Microsoft.Web.WebView2.{Core,WinForms}.dll with netcoreapp3.0 versions from NuGet.
"""

from __future__ import annotations

import argparse
import ast
import logging
import re
import shutil
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)


def _uses_platform_module(text: str) -> bool:
    """Does the code use the ``platform`` module?

    Only real attribute access counts — the prose in a docstring that
    mentions ``platform.machine()`` does not.
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:  # pragma: no cover - defensive
        return True

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "platform"
        ):
            return True
    return False

# Upstream master's OpenFolderDialog replacement (lazy init + FolderBrowserDialog fallback)
# Note: Use raw string to preserve literal \n in the string literal
OPENFOLDERDIALOG_PATCH = r'''
class OpenFolderDialog:
    foldersFilter = 'Folders|\n'
    flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic
    windowsFormsAssembly = Assembly.LoadWithPartialName('System.Windows.Forms')
    _vista_dialog_ready = None

    @classmethod
    def _initialize_vista_dialog(cls):
        if cls._vista_dialog_ready is not None:
            return cls._vista_dialog_ready

        open_file_dialog_type = cls.windowsFormsAssembly.GetType(
            'System.Windows.Forms.OpenFileDialog'
        )
        file_dialog_type = cls.windowsFormsAssembly.GetType('System.Windows.Forms.FileDialog')
        i_file_dialog_type = cls.windowsFormsAssembly.GetType(
            'System.Windows.Forms.FileDialogNative+IFileDialog'
        )
        fos_type = cls.windowsFormsAssembly.GetType('System.Windows.Forms.FileDialogNative+FOS')
        vista_dialog_events_type = cls.windowsFormsAssembly.GetType(
            'System.Windows.Forms.FileDialog+VistaDialogEvents'
        )

        if (
            open_file_dialog_type is None
            or file_dialog_type is None
            or i_file_dialog_type is None
            or fos_type is None
            or vista_dialog_events_type is None
        ):
            cls._vista_dialog_ready = False
            return False

        cls.createVistaDialogMethodInfo = open_file_dialog_type.GetMethod(
            'CreateVistaDialog', cls.flags
        )
        cls.onBeforeVistaDialogMethodInfo = open_file_dialog_type.GetMethod(
            'OnBeforeVistaDialog', cls.flags
        )
        cls.getOptionsMethodInfo = file_dialog_type.GetMethod('GetOptions', cls.flags)
        cls.setOptionsMethodInfo = i_file_dialog_type.GetMethod('SetOptions', cls.flags)
        cls.fosPickFoldersBitFlag = fos_type.GetField('FOS_PICKFOLDERS').GetValue(None)
        cls.vistaDialogEventsConstructorInfo = vista_dialog_events_type.GetConstructor(
            cls.flags, None, [file_dialog_type], []
        )
        cls.adviseMethodInfo = i_file_dialog_type.GetMethod('Advise')
        cls.unadviseMethodInfo = i_file_dialog_type.GetMethod('Unadvise')
        cls.showMethodInfo = i_file_dialog_type.GetMethod('Show')
        cls._vista_dialog_ready = True
        return True

    @classmethod
    def _show_folder_browser_dialog(
        cls, parent=None, initialDirectory=None, allow_multiple=False, title=None
    ):
        dialog = WinForms.FolderBrowserDialog()
        dialog.InitialDirectory = initialDirectory
        if hasattr(dialog, 'Multiselect'):
            dialog.Multiselect = allow_multiple
        if title:
            dialog.Description = title
            dialog.UseDescriptionForTitle = True

        result = dialog.ShowDialog(parent)
        if result != WinForms.DialogResult.OK:
            return None

        if allow_multiple and hasattr(dialog, 'SelectedPaths'):
            return tuple(dialog.SelectedPaths)

        return (dialog.SelectedPath,)

    @classmethod
    def show(cls, parent=None, initialDirectory=None, allow_multiple=False, title=None):
        if not cls._initialize_vista_dialog():
            return cls._show_folder_browser_dialog(parent, initialDirectory, allow_multiple, title)

        openFileDialog = WinForms.OpenFileDialog()
        openFileDialog.InitialDirectory = initialDirectory
        openFileDialog.Title = title
        openFileDialog.Filter = OpenFolderDialog.foldersFilter
        openFileDialog.AddExtension = False
        openFileDialog.CheckFileExists = False
        openFileDialog.DereferenceLinks = True
        openFileDialog.Multiselect = allow_multiple
        openFileDialog.RestoreDirectory = True

        iFileDialog = OpenFolderDialog.createVistaDialogMethodInfo.Invoke(openFileDialog, [])
        OpenFolderDialog.onBeforeVistaDialogMethodInfo.Invoke(openFileDialog, [iFileDialog])
        options = OpenFolderDialog.getOptionsMethodInfo.Invoke(openFileDialog, [])
        options = options.op_BitwiseOr(OpenFolderDialog.fosPickFoldersBitFlag)
        OpenFolderDialog.setOptionsMethodInfo.Invoke(iFileDialog, [options])
        adviseParametersWithOutputConnectionToken = Array[Object](
            [
                OpenFolderDialog.vistaDialogEventsConstructorInfo.Invoke([openFileDialog]),
                UInt32(0),
            ]
        )
        OpenFolderDialog.adviseMethodInfo.Invoke(
            iFileDialog, adviseParametersWithOutputConnectionToken
        )
        dwCookie = adviseParametersWithOutputConnectionToken.GetValue(1)
        try:
            result = OpenFolderDialog.showMethodInfo.Invoke(
                iFileDialog, [parent.Handle if parent else None]
            )
            if result == 0:
                return tuple(openFileDialog.FileNames)

            return None

        finally:
            OpenFolderDialog.unadviseMethodInfo.Invoke(iFileDialog, [UInt32(dwCookie)])
'''


def patch_winforms(site_packages: Path, is_coreclr: bool = True) -> None:
    """Patch webview/platforms/winforms.py in the given site-packages."""
    winforms_path = site_packages / "webview" / "platforms" / "winforms.py"
    if not winforms_path.is_file():
        raise FileNotFoundError(f"{winforms_path} not found")

    text = winforms_path.read_text(encoding="utf-8")

    # 1. Add Microsoft.Win32.SystemEvents reference for coreclr
    if is_coreclr:
        # Find the clr.AddReference block and add SystemEvents after System.Reflection
        old_refs = """clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Collections')
clr.AddReference('System.Threading')
clr.AddReference('System.Reflection')

import System.Windows.Forms as WinForms  # noqa: E402
from Microsoft.Win32 import SystemEvents  # noqa: E402"""
        new_refs = """clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Collections')
clr.AddReference('System.Threading')
clr.AddReference('System.Reflection')
if os.environ.get('PYTHONNET_RUNTIME') == 'coreclr':
    clr.AddReference('Microsoft.Win32.SystemEvents')

import System.Windows.Forms as WinForms  # noqa: E402
import Microsoft.Win32 as Win32  # noqa: E402
SystemEvents = Win32.SystemEvents"""
        if old_refs in text:
            text = text.replace(old_refs, new_refs)
            log.info("Added Microsoft.Win32.SystemEvents reference for coreclr")
        else:
            log.warning("Could not find reference block to patch (may already be patched)")

    # 2. Replace the OpenFolderDialog class body (lines ~668-731 in 6.2.1)
    # Pattern: from "class OpenFolderDialog:" up to the next top-level definition
    # (either a function def starting at column 0, or another class, or module globals)
    pattern = r"(^class OpenFolderDialog:.*?)(?=^_\w|^def |^class |\Z)"
    # Use a function replacement so backslash escapes in the patch are not
    # interpreted by re.sub (the source contains a literal '\n').
    new_text, count = re.subn(pattern, lambda _m: OPENFOLDERDIALOG_PATCH, text, flags=re.MULTILINE | re.DOTALL)
    if count:
        text = new_text
        log.info("Replaced OpenFolderDialog with lazy-init version")
    else:
        log.warning("OpenFolderDialog class not found - already patched?")

    # 3. Fix UnboundLocalError in _is_chromium() when registry keys missing
    # Initialize net_key = None before try block, and skip .NET Framework check for coreclr
    old_is_chromium = """    try:
        net_key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full'
        )
        version, _ = winreg.QueryValueEx(net_key, 'Release')

        if version < 394802:  # .NET 4.6.2
            return False"""
    new_is_chromium = """    is_coreclr = os.environ.get('PYTHONNET_RUNTIME') == 'coreclr'
    net_key = None
    try:
        if not is_coreclr:
            net_key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full'
            )
            version, _ = winreg.QueryValueEx(net_key, 'Release')

            if version < 394802:  # .NET 4.6.2
                return False"""
    if old_is_chromium in text:
        text = text.replace(old_is_chromium, new_is_chromium)
        log.info("Fixed _is_chromium() UnboundLocalError and coreclr check")
    else:
        log.warning("_is_chromium() block not found - may already be patched")

    # Also fix the standalone import from Microsoft.Win32 import SystemEvents
    text = text.replace(
        "from Microsoft.Win32 import SystemEvents  # noqa: E402",
        "import Microsoft.Win32 as Win32  # noqa: E402\nSystemEvents = Win32.SystemEvents"
    )

    winforms_path.write_text(text, encoding="utf-8")
    log.info(f"Patched {winforms_path}")


def patch_edgechromium(site_packages: Path) -> None:
    """Put the matching architecture's WebView2Loader directory first on PATH.

    pywebview appends the loader directories in a fixed order:

        for platform in ('win-arm64', 'win-x64', 'win-x86'):
            os.environ['Path'] += ';' + interop_dll_path(platform)

    The CLR resolves ``WebView2Loader.dll`` (P/Invoked by
    ``Microsoft.Web.WebView2.Core.dll``) through ``Path``.  With the arm64
    directory first, an x64 process loads the ARM64 loader and WebView2 fails
    with ``Bad format. (0x8007000B)``.  Reordering so the *host* architecture
    comes first fixes it.

    The architecture must be the one of the **running process**, not the one
    of the machine.  ``platform.machine()`` reports the host on Windows:
    since Python 3.12 it asks WMI for the CPU architecture, so a 32-bit
    interpreter under WOW64 on a 64-bit Windows reports ``AMD64`` and would
    put the x64 loader first — which fails in exactly the same way.  The
    width of a pointer is the width of the process, so it is used instead.
    """
    edge_path = site_packages / "webview" / "platforms" / "edgechromium.py"
    if not edge_path.is_file():
        raise FileNotFoundError(f"{edge_path} not found")

    text = edge_path.read_text(encoding="utf-8")

    # The block as shipped by pywebview.
    upstream_block = """for platform in ('win-arm64', 'win-x64', 'win-x86'):
    os.environ['Path'] += ';' + interop_dll_path(platform)"""

    # The block this script installs.  It is matched as well so that an
    # already patched file is re-patched rather than left alone: the helper
    # has changed more than once, and a stale copy would keep the old
    # (host-architecture) behaviour.  The optional first group swallows the
    # newer helper as well, so applying the patch twice does not leave two
    # copies behind.
    #
    # A block is a definition plus its indented body, so it is matched as
    # "a line, followed by the indented lines that belong to it".
    _indented_body = r"(?:(?:[ \t]+[^\n]*)?\n)*"
    patched_pattern = re.compile(
        r"(?:def _webview2_loader_platform\(\):\n" + _indented_body + r")?"
        r"def _webview2_loader_platforms\(\):\n" + _indented_body
        + r"for platform in _webview2_loader_platforms\(\):\n" + _indented_body,
    )

    new_block = '''def _webview2_loader_platform():
    """Return the loader runtime folder that matches *this* process.

    The CLR resolves ``WebView2Loader.dll`` through ``Path``, and the first
    folder on that path that holds the file wins.  A loader of the wrong
    architecture makes WebView2 fail with ``Bad format. (0x8007000B)``.

    The architecture of the running process is what matters.  It cannot be
    read from ``platform.machine()``: on Windows that reports the *host*
    architecture, so a 32-bit interpreter running under WOW64 on a 64-bit
    Windows reports ``AMD64`` and would load the x64 loader.  The width of a
    pointer is the width of the process itself.
    """
    import struct

    if struct.calcsize("P") * 8 == 32:
        # A 32-bit process always needs the x86 loader, on every host.
        return 'win-x86'

    # A 64-bit process needs the ARM64 loader only when the interpreter
    # itself is an ARM64 build.  The host cannot answer that question: an
    # x64 interpreter running on ARM64 Windows reports ``ARM64`` as well.
    try:
        import sysconfig

        if 'arm64' in sysconfig.get_platform().lower():
            return 'win-arm64'
    except Exception:  # pragma: no cover - defensive
        pass

    return 'win-x64'


def _webview2_loader_platforms():
    """Return the loader runtime folders, the process architecture first."""
    host = _webview2_loader_platform()

    platforms = ['win-arm64', 'win-x64', 'win-x86']
    platforms.remove(host)
    platforms.insert(0, host)
    return platforms


for platform in _webview2_loader_platforms():
    try:
        os.environ['Path'] += ';' + interop_dll_path(platform)
    except FileNotFoundError:
        # A bundle only carries the loader of its own architecture, so the
        # folders of the other architectures are absent.  A loader of the
        # wrong architecture cannot be loaded anyway.
        pass

'''

    patched = patched_pattern.search(text)
    if patched:
        text = text[: patched.start()] + new_block + text[patched.end() :]
        log.info("Replaced the WebView2Loader PATH block (process architecture)")
    elif upstream_block in text:
        text = text.replace(upstream_block, new_block)
        log.info("Reordered WebView2Loader PATH entries (process architecture first)")
    else:
        raise RuntimeError(
            "Could not find the WebView2Loader PATH block in edgechromium.py"
        )

    # The helper reads the architecture from the process itself, so it does
    # not need the ``platform`` module.  An older version of this patch added
    # ``import platform``; it is removed again when nothing else uses it.
    if "\nimport platform\n" in text and not _uses_platform_module(text):
        text = text.replace("\nimport platform\n", "\n", 1)
        log.info("Removed the unused 'import platform' from edgechromium.py")

    edge_path.write_text(text, encoding="utf-8")

    # A patch that produces a file Python cannot parse is worse than no
    # patch at all, so the result is compiled before it is accepted.
    try:
        compile(text, str(edge_path), "exec")
    except SyntaxError as exc:
        raise RuntimeError(
            f"the patched {edge_path} does not parse: {exc}"
        ) from exc

    log.info(f"Patched {edge_path}")


def patch_webview2_dlls(site_packages: Path, nuget_dir: Path) -> None:
    """Replace Microsoft.Web.WebView2.*.dll with netcoreapp3.0 versions from NuGet package.

    Also refreshes the native WebView2Loader.dll for every architecture so the
    loader matches the bundled fixed-version runtime.  A loader that is older
    than the runtime makes CoreWebView2Environment fail with
    "Bad format. (0x8007000B)".
    """
    lib_dir = site_packages / "webview" / "lib"
    if not lib_dir.is_dir():
        raise FileNotFoundError(f"{lib_dir} not found")

    # The NuGet package has netcoreapp3.0 assemblies at lib_manual/netcoreapp3.0/
    netcore_dir = nuget_dir / "lib_manual" / "netcoreapp3.0"
    if not netcore_dir.is_dir():
        raise FileNotFoundError(f"netcoreapp3.0 DLLs not found at {netcore_dir}")

    core_dll = netcore_dir / "Microsoft.Web.WebView2.Core.dll"
    winforms_dll = netcore_dir / "Microsoft.Web.WebView2.WinForms.dll"

    if not core_dll.is_file() or not winforms_dll.is_file():
        raise FileNotFoundError("Required netcoreapp3.0 DLLs not found in NuGet package")

    # Backup originals
    orig_core = lib_dir / "Microsoft.Web.WebView2.Core.dll"
    orig_winforms = lib_dir / "Microsoft.Web.WebView2.WinForms.dll"
    if orig_core.is_file() and not orig_core.with_suffix(".dll.net462.bak").exists():
        shutil.copy2(orig_core, orig_core.with_suffix(".dll.net462.bak"))
    if orig_winforms.is_file() and not orig_winforms.with_suffix(".dll.net462.bak").exists():
        shutil.copy2(orig_winforms, orig_winforms.with_suffix(".dll.net462.bak"))

    # Replace
    shutil.copy2(core_dll, orig_core)
    shutil.copy2(winforms_dll, orig_winforms)

    log.info(f"Replaced WebView2 DLLs in {lib_dir} with netcoreapp3.0 versions")
    log.info(f"  Core: {core_dll.stat().st_size} bytes")
    log.info(f"  WinForms: {winforms_dll.stat().st_size} bytes")

    # Refresh the native loader for every architecture we ship.
    for rid in ("win-x64", "win-x86", "win-arm64"):
        src = nuget_dir / "runtimes" / rid / "native" / "WebView2Loader.dll"
        if not src.is_file():
            log.warning(f"WebView2Loader.dll not found for {rid} in NuGet package")
            continue
        dst = lib_dir / "runtimes" / rid / "native" / "WebView2Loader.dll"
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and not dst.with_suffix(".dll.bak").exists():
            shutil.copy2(dst, dst.with_suffix(".dll.bak"))
        shutil.copy2(src, dst)
        log.info(f"  Updated WebView2Loader.dll for {rid} ({dst.stat().st_size} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Patch pywebview for coreclr compatibility")
    parser.add_argument("--site-packages", required=True, help="Path to Wine prefix site-packages")
    parser.add_argument(
        "--nuget-dir",
        required=True,
        help="Path to extracted Microsoft.Web.WebView2 NuGet package (with lib_manual/netcoreapp3.0/)",
    )
    parser.add_argument("--coreclr", action="store_true", help="Apply coreclr-specific patches")
    args = parser.parse_args()

    site_packages = Path(args.site_packages)
    nuget_dir = Path(args.nuget_dir)

    if not site_packages.is_dir():
        log.error(f"site-packages not found: {site_packages}")
        return 1
    if not nuget_dir.is_dir():
        log.error(f"NuGet dir not found: {nuget_dir}")
        return 1

    try:
        patch_winforms(site_packages, is_coreclr=args.coreclr)
        patch_edgechromium(site_packages)
        patch_webview2_dlls(site_packages, nuget_dir)
        log.info("All patches applied successfully")
        return 0
    except Exception as e:
        log.error(f"Patch failed: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())