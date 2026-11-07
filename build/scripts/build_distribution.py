#!/usr/bin/env python3
"""Build the OS-neutral VyDrill distribution.

VyDrill ships **one** artefact for every operating system. There is no
``.deb``, no ``.exe`` installer, no ``.pkg`` and no ``.apk``; the same files
run on Windows, macOS and Linux.

This script produces three things, all operating-system neutral:

``vydrill-<version>-py3-none-any.whl``
    The primary delivery. ``pip install`` it and run ``vydrill``.

``vydrill-<version>.tar.gz``
    The source distribution, for packagers and for auditing.

``vydrill-<version>-portable.zip``
    A folder that runs without installation: the application as a zipapp plus
    the compiled interface, started with ``python vydrill.pyz``.

Usage::

    python build/scripts/build_distribution.py [--skip-ui] [--no-isolation]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DIST_DIR = REPO_ROOT / "dist"
STAGING_DIR = REPO_ROOT / "build" / "zipapp"
STATIC_DIR = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"
FRONTEND_DIST = REPO_ROOT / "apps" / "desktop" / "frontend" / "dist"

ZIPAPP_MAIN = '''"""Entry point of the VyDrill zipapp."""

from vydrill_desktop.app import run

if __name__ == "__main__":
    run()
'''

LAUNCHER_POSIX = """#!/bin/sh
# Start VyDrill from this folder.
VYDRILL_HOME=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "{python}" "$VYDRILL_HOME/vydrill.pyz" "$@"
"""

LAUNCHER_WINDOWS = """@echo off
rem Start VyDrill from this folder.
set "VYDRILL_HOME=%~dp0"
"{python}" "%VYDRILL_HOME%vydrill.pyz" %*
"""

README = """VyDrill {version} — portable edition
===================================

This folder runs VyDrill without installing anything.

    ./vydrill                      # Linux and macOS
    vydrill.bat                    # Windows
    python vydrill.pyz             # any platform with Python on the PATH

The launcher scripts find their own folder, so they can be started from
anywhere. The interface lives in the `vydrill-ui` folder next to them.

Requirements
------------

* Python 3.11 or newer on the PATH.
* The packages `yt-dlp` and `pywebview` (`pip install yt-dlp pywebview`).
* On Linux, the GTK 3 and WebKitGTK 4.1 runtime libraries that the
  operating system's web view needs (Debian/Ubuntu: `libwebkit2gtk-4.1-0`;
  Fedora: `webkit2gtk4.1`).

If no native web view is available VyDrill opens the same interface in the
default browser instead.

FFmpeg is not required to be installed: VyDrill provisions a matching build
for your operating system on first use, or you can point it at your own
installation in Settings.
"""


def _run(command: list[str], cwd: Path | None = None) -> None:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, cwd=str(cwd) if cwd else None, check=False)
    if result.returncode != 0:
        raise SystemExit(f"error: '{printable}' failed with code {result.returncode}")


def _read_version() -> str:
    pyproject = REPO_ROOT / "pyproject.toml"
    for line in pyproject.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


def build_ui() -> None:
    """Compile the interface and install it into the package."""
    _run([sys.executable, str(REPO_ROOT / "build" / "scripts" / "build_ui.py")])


def build_wheel(no_isolation: bool) -> None:
    """Build the wheel and the source distribution.

    The build runs from a scratch directory: the repository has its own
    top-level ``build/`` folder, which would otherwise shadow the ``build``
    package that ``python -m build`` imports.
    """
    command = [
        sys.executable,
        "-m",
        "build",
        "--outdir",
        str(DIST_DIR),
        str(REPO_ROOT),
    ]
    if no_isolation:
        command.append("--no-isolation")
    with tempfile.TemporaryDirectory(prefix="vydrill-build-") as scratch:
        _run(command, Path(scratch))


def _copy_tree(source: Path, target: Path, *, skip_static: bool = False) -> None:
    """Copy a Python package into the zipapp staging directory."""
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    if skip_static:
        static = target / "static"
        if static.exists():
            shutil.rmtree(static)


def build_zipapp() -> Path:
    """Build the zipapp and return its path."""
    if STAGING_DIR.exists():
        shutil.rmtree(STAGING_DIR)
    STAGING_DIR.mkdir(parents=True)

    (STAGING_DIR / "__main__.py").write_text(ZIPAPP_MAIN, encoding="utf-8")
    _copy_tree(REPO_ROOT / "backend" / "vydrill_engine", STAGING_DIR / "vydrill_engine")
    _copy_tree(
        REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop",
        STAGING_DIR / "vydrill_desktop",
        skip_static=True,
    )

    target = DIST_DIR / "vydrill.pyz"
    if target.exists():
        target.unlink()
    _run(
        [
            sys.executable,
            "-m",
            "zipapp",
            str(STAGING_DIR),
            "--output",
            str(target),
            "--python",
            "/usr/bin/env python3",
        ]
    )
    shutil.rmtree(STAGING_DIR)
    return target


def build_portable(version: str) -> Path:
    """Assemble the portable folder and archive it."""
    pyz = build_zipapp()

    ui_source = STATIC_DIR if (STATIC_DIR / "index.html").is_file() else FRONTEND_DIST
    if not (ui_source / "index.html").is_file():
        raise SystemExit(
            "error: the interface has not been built — run build/scripts/build_ui.py first."
        )

    folder = DIST_DIR / f"vydrill-{version}-portable"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    shutil.copy2(pyz, folder / "vydrill.pyz")
    shutil.copytree(ui_source, folder / "vydrill-ui")

    (folder / "README.txt").write_text(README.format(version=version), encoding="utf-8")

    launcher = folder / "vydrill"
    launcher.write_text(LAUNCHER_POSIX.format(python=sys.executable), encoding="utf-8")
    launcher.chmod(0o755)

    (folder / "vydrill.bat").write_text(
        LAUNCHER_WINDOWS.format(python=sys.executable),
        encoding="utf-8",
    )

    archive = DIST_DIR / f"vydrill-{version}-portable.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                bundle.write(path, Path(folder.name) / path.relative_to(folder))
    print(f"==> Portable bundle: {archive}")
    return archive


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-ui",
        action="store_true",
        help="Do not rebuild the interface (use the assets already installed).",
    )
    parser.add_argument(
        "--no-isolation",
        action="store_true",
        help="Build the wheel without creating an isolated environment.",
    )
    parser.add_argument(
        "--skip-portable",
        action="store_true",
        help="Do not build the portable zipapp bundle.",
    )
    args = parser.parse_args(argv)

    version = _read_version()
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    if not args.skip_ui:
        build_ui()
    build_wheel(args.no_isolation)
    if not args.skip_portable:
        build_portable(version)

    print("==> Built:")
    for path in sorted(DIST_DIR.iterdir()):
        if path.is_file():
            print(f"    {path.name}")
    return 0


if __name__ == "__main__":
    os.chdir(REPO_ROOT)
    sys.exit(main())
