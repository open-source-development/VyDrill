#!/usr/bin/env python3
"""
Bundle the WebView2 runtime into a Windows PyInstaller bundle.

The WebView2 *fixed version* runtime is a self-contained copy of the
Chromium engine that Microsoft Edge uses.  Bundling it means the desktop
window opens on a machine that has no Edge installed at all — which is
exactly the situation that made the MSI install but never show a window.

The runtime is distributed as a Microsoft Cabinet archive.  For faster
builds (and to work inside Wine where cabextract/7z aren't available) the
archive is pre-extracted on the Linux host into
``build/runtime-cache/webview2/<arch>/`` with a flat layout
(``msedgewebview2.exe`` at the top level).  The collector copies this
pre-extracted directory into the bundle.

Usage:
    collect_webview2_runtime.py <bundle_dir> <arch> <source>

    <bundle_dir>  the PyInstaller onedir output (the folder with the .exe)
    <arch>        "amd64" or "i386"
    <source>      path to pre-extracted runtime directory (preferred) or
                  the downloaded .cab archive (fallback)
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


#: The executable that marks a folder as a WebView2 runtime.
RUNTIME_EXECUTABLE = "msedgewebview2.exe"

#: The folder names Microsoft uses for the two architectures.  WebView2
#: itself expects ``x64`` and ``x86``.
ARCH_FOLDERS = {
    "amd64": "x64",
    "i386": "x86",
    "x64": "x64",
    "x86": "x86",
}


def _run(command: list[str]) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    return result


def extract_cab(cab_file: Path, destination: Path) -> bool:
    """Unpack a Microsoft Cabinet archive into ``destination``."""
    destination.mkdir(parents=True, exist_ok=True)

    if shutil.which("cabextract"):
        result = _run(["cabextract", "-d", str(destination), str(cab_file)])
        if result.returncode == 0:
            return True

    if shutil.which("7z"):
        result = _run(["7z", "x", "-y", f"-o{destination}", str(cab_file)])
        if result.returncode == 0:
            return True

    print(
        "error: neither 'cabextract' nor '7z' is available to unpack "
        f"{cab_file.name}; install one of them (apt install cabextract p7zip-full)",
        file=sys.stderr,
    )
    return False


def find_runtime(staging: Path) -> Path | None:
    """Return the folder inside ``staging`` that holds the runtime."""
    for entry in sorted(staging.rglob(RUNTIME_EXECUTABLE)):
        return entry.parent
    return None


def copy_pre_extracted(source: Path, target: Path) -> bool:
    """Copy a pre-extracted runtime directory into the target."""
    if not source.is_dir():
        return False
    if not any(source.rglob(RUNTIME_EXECUTABLE)):
        print(
            f"error: pre-extracted source {source} does not contain {RUNTIME_EXECUTABLE}",
            file=sys.stderr,
        )
        return False

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, dirs_exist_ok=True)
    return True


def main(bundle_dir: Path, arch: str, source: Path) -> int:
    if not source.exists():
        print(f"error: source {source} does not exist", file=sys.stderr)
        return 1

    folder_name = ARCH_FOLDERS.get(arch, arch)
    target = bundle_dir / "webview2" / folder_name

    # First try: pre-extracted runtime directory
    if source.is_dir():
        if copy_pre_extracted(source, target):
            size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
            print(
                f"==> Bundled the WebView2 runtime for {arch} "
                f"({size / 1024 / 1024:.1f} MB) at {target}",
                flush=True,
            )
            return 0
        # Fall through to cab extraction if copy failed

    # Fallback: source is a .cab file, extract it
    if source.suffix.lower() == ".cab":
        staging = bundle_dir / "webview2" / "_staging"
        if staging.exists():
            shutil.rmtree(staging)
        if not extract_cab(source, staging):
            shutil.rmtree(staging, ignore_errors=True)
            return 1

        runtime = find_runtime(staging)
        if runtime is None:
            print(
                f"error: {source.name} does not contain {RUNTIME_EXECUTABLE}",
                file=sys.stderr,
            )
            shutil.rmtree(staging, ignore_errors=True)
            return 1

        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(runtime), str(target))
        shutil.rmtree(staging, ignore_errors=True)

        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        print(
            f"==> Bundled the WebView2 runtime for {arch} "
            f"({size / 1024 / 1024:.1f} MB) at {target}",
            flush=True,
        )
        return 0

    print(f"error: unknown source type: {source}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(
            f"Usage: {sys.argv[0]} <bundle_dir> <arch> <source>",
            file=sys.stderr,
        )
        sys.exit(1)
    sys.exit(
        main(
            Path(sys.argv[1]),
            sys.argv[2],
            Path(sys.argv[3]),
        )
    )
