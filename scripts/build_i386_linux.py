#!/usr/bin/env python3
"""
Build 32-bit (i386) VyDrill installers on an amd64 Ubuntu/Debian host.

Instead of swapping the system Python interpreter (which is fragile and
requires root), this script:
  1. Downloads the i386 Python runtime .deb packages
  2. Extracts them into a private directory (python312-i386/)
  3. Removes the PEP 668 marker so pip works
  4. Installs PyInstaller + deps directly into the extracted Python
  5. Stages the i386 PyGObject bindings via a .pth file
  6. Runs the build with the extracted Python

This is completely self-contained and leaves the system Python untouched.

Usage:
    python3 scripts/build_i386_linux.py [--yes]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
I386_LIB_DIR = Path("/usr/lib/i386-linux-gnu")
PY_VER = "3.12"

# Packages needed at runtime for the i386 interpreter to start.
I386_PYTHON_DEBS = [
    "python3.12-minimal",
    "libpython3.12-stdlib",
    "libpython3.12t64",
    "libpython3.12-minimal",
]

# The GTK/WebKitGTK stack for i386.  It is installed as multiarch packages
# so it coexists with the amd64 one; the desktop window cannot open without
# it, and the bundle copies it in afterwards.
I386_GTK_PACKAGES = [
    "libwebkit2gtk-4.1-0:i386",
    "libjavascriptcoregtk-4.1-0:i386",
    "gir1.2-webkit2-4.1:i386",
    "gir1.2-javascriptcoregtk-4.1:i386",
    "gir1.2-soup-3.0:i386",
    "gir1.2-gtk-3.0:i386",
    "gir1.2-glib-2.0:i386",
    "gir1.2-girepository-2.0:i386",
    "libgirepository-1.0-1:i386",
    "libgirepository-1.0-1-with-libffi8:i386",
]

# Python packages needed to build the app.
BUILD_DEPS = [
    "pyinstaller",
    "yt-dlp",
    # The challenge solver that ships with yt-dlp.  It is a separate
    # distribution, so it has to be installed explicitly — without it the
    # bundle has no solver and YouTube answers with a ladder of still
    # images instead of the video.
    "yt-dlp-ejs",
    "pywebview",
    "cryptography",
    "requests",
    "websockets",
    "mutagen",
    "secretstorage",
    "curl_cffi",
    "urllib3",
]

#: Where the i386 PyGObject bindings are staged.  The ``python3-gi:i386``
#: package cannot be installed next to the amd64 one (they share the same
#: ``/usr/lib/python3/dist-packages/gi`` path), so it is unpacked into a
#: private directory and added to the interpreter with a ``.pth`` file instead.
PYGOBJECT_STAGE = REPO_ROOT / "build" / "runtime-cache" / "pygobject-i386"

#: Where the extracted i386 Python lives.  The prefix is outside the
#: repository, so it is configurable and defaults to a conventional location
#: under ``$HOME``.
I386_PYTHON_PREFIX = Path(
    os.environ.get("VYDRILL_I386_PYTHON_PREFIX", str(Path.home() / "python312-i386"))
).expanduser()
I386_PYTHON = I386_PYTHON_PREFIX / "usr" / "bin" / "python3.12"


def log(msg: str) -> None:
    print(f"==> {msg}", flush=True)


def _run(
    command: list[str],
    cwd: Path | None = None,
    check: bool = True,
    capture: bool = False,
) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        check=False,
        capture_output=capture,
        text=True,
    )
    if capture and result.stdout:
        print(result.stdout)
    if capture and result.stderr:
        print(result.stderr, file=sys.stderr)
    if check and result.returncode != 0:
        raise SystemExit(
            f"error: '{printable}' failed with code {result.returncode}"
        )
    return result


def install_i386_gtk_stack() -> None:
    """Install the i386 GTK/WebKitGTK multiarch packages.

    The desktop window needs WebKitGTK; the bundle copies the library
    closure in afterwards, but the build itself needs the typelibs and the
    introspection repository to be present.
    """
    log("Installing the i386 GTK/WebKitGTK stack (requires sudo)")
    sudo = os.environ.get("VYDRILL_SUDO_PASSWORD")
    stdin = (sudo + "\n") if sudo else None
    result = subprocess.run(
        ["sudo", "-S", "-k", "apt-get", "install", "-y", "--no-install-recommends", *I386_GTK_PACKAGES],
        input=stdin,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        for line in result.stderr.splitlines():
            if "password for" not in line:
                print(f"    {line}", file=sys.stderr)
        raise SystemExit(
            f"error: sudo apt-get install i386 GTK stack failed ({result.returncode})"
        )


def stage_pygobject_i386() -> Path:
    """Unpack the i386 PyGObject bindings into a private directory.

    ``python3-gi:i386`` cannot be installed while the amd64 ``python3-gi``
    is present — both own ``/usr/lib/python3/dist-packages/gi`` — so the
    package is unpacked instead and the interpreter is pointed at
    the unpacked copy through a ``.pth`` file.
    """
    log("Downloading and staging the i386 PyGObject bindings")
    work = Path("/tmp/vydrill-build")
    work.mkdir(parents=True, exist_ok=True)

    _run(["apt-get", "download", "python3-gi:i386"], cwd=work)
    debs = sorted(work.glob("python3-gi_*_i386.deb"))
    if not debs:
        raise SystemExit("error: could not download python3-gi:i386")

    if PYGOBJECT_STAGE.exists():
        shutil.rmtree(PYGOBJECT_STAGE)
    PYGOBJECT_STAGE.mkdir(parents=True, exist_ok=True)

    _run(["dpkg-deb", "-x", str(debs[-1]), str(PYGOBJECT_STAGE)])

    dist_packages = PYGOBJECT_STAGE / "usr" / "lib" / "python3" / "dist-packages"
    if not (dist_packages / "gi" / "_gi.cpython-312-i386-linux-gnu.so").is_file():
        raise SystemExit("error: the staged PyGObject bindings are incomplete")
    return dist_packages


def extract_i386_python() -> Path:
    """Download and extract i386 Python runtime packages into a clean prefix."""
    log("Downloading and extracting i386 Python runtime")
    work = Path("/tmp/vydrill-build")
    work.mkdir(parents=True, exist_ok=True)

    for pkg in I386_PYTHON_DEBS:
        _run(["apt-get", "download", f"{pkg}:i386"], cwd=work)

    # Extract all debs into the prefix
    if I386_PYTHON_PREFIX.exists():
        shutil.rmtree(I386_PYTHON_PREFIX)
    I386_PYTHON_PREFIX.mkdir(parents=True)

    for deb in work.glob("*_i386.deb"):
        _run(["dpkg-deb", "-x", str(deb), str(I386_PYTHON_PREFIX)])

    if not I386_PYTHON.is_file():
        raise SystemExit(f"error: extracted Python not found at {I386_PYTHON}")

    # Remove PEP 668 EXTERNALLY-MANAGED marker so pip works
    externally_managed = I386_PYTHON_PREFIX / "usr" / "lib" / "python3.12" / "EXTERNALLY-MANAGED"
    if externally_managed.is_file():
        externally_managed.unlink()
        log("Removed EXTERNALLY-MANAGED marker")

    # Verify it works
    arch = _run(
        [str(I386_PYTHON), "-c", "import sys; print('64' if sys.maxsize > 2**32 else '32')"],
        capture=True,
    ).stdout.strip()
    if arch != "32":
        raise SystemExit(f"error: extracted Python is {arch}-bit, expected 32-bit")
    log(f"i386 Python ready at {I386_PYTHON}")
    return I386_PYTHON


def install_pip(python: Path) -> None:
    """Install pip into the extracted Python."""
    log("Installing pip into extracted i386 Python")
    work = Path("/tmp/vydrill-build")
    work.mkdir(parents=True, exist_ok=True)
    get_pip = work / "get-pip.py"
    if not get_pip.is_file():
        log("Downloading get-pip.py")
        urllib.request.urlretrieve(
            "https://bootstrap.pypa.io/get-pip.py", get_pip
        )
    _run([str(python), str(get_pip), "--no-warn-script-location"])


def install_build_deps(python: Path, pygobject_dist_packages: Path) -> None:
    """Install PyInstaller and build deps into the extracted Python."""
    log("Installing Python build dependencies into i386 Python")

    # Point the interpreter at the staged i386 PyGObject bindings
    site_packages = Path(
        _run(
            [str(python), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
            capture=True,
        ).stdout.strip()
    )
    (site_packages / "pygobject-i386.pth").write_text(
        f"{pygobject_dist_packages}\n", encoding="utf-8"
    )
    log(f"Pointed i386 Python at {pygobject_dist_packages}")

    # Upgrade pip/setuptools/wheel
    _run([str(python), "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])

    # Install build deps
    _run([str(python), "-m", "pip", "install", *BUILD_DEPS])

    # Verify
    _run(
        [
            str(python),
            "-c",
            "import gi; gi.require_version('WebKit2','4.1'); from gi.repository import WebKit2; print('WebKit2 OK')",
        ]
    )
    _run(
        [
            str(python),
            "-c",
            "import PyInstaller, sys, struct; print('PyInstaller', PyInstaller.__version__, 'bits', struct.calcsize('P')*8)",
        ]
    )


def copy_i386_ffmpeg() -> None:
    """Copy the i386 static ffmpeg/ffprobe to the runtime cache."""
    ffmpeg_src = REPO_ROOT / "build" / "runtime-cache" / "linux-i386"
    if not ffmpeg_src.is_dir() or not (ffmpeg_src / "ffmpeg").is_file():
        log("i386 ffmpeg not in cache; will be downloaded by build script")
        return
    log("i386 ffmpeg already cached")


def build_installers(python: Path) -> int:
    """Run the main build script with the i386 Python."""
    log("Building i386 installers")

    # PyInstaller's binary cache is keyed by Python version only, so a stale
    # amd64 libpython can leak into a 32-bit build.
    cache = Path.home() / ".cache" / "pyinstaller"
    if cache.exists():
        shutil.rmtree(cache)

    result = subprocess.run(
        [
            str(python),
            str(REPO_ROOT / "build" / "scripts" / "build_installers.py"),
            "--arch",
            "i386",
            "--platform",
            "linux",
            "--skip-msi",
        ],
        cwd=str(REPO_ROOT),
    )
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="Do not prompt for sudo")
    args = parser.parse_args()

    if os.geteuid() != 0 and not args.yes:
        print("This script needs sudo to install i386 GTK packages.")
        print("Run with --yes if VYDRILL_SUDO_PASSWORD is set, or with sudo.")

    try:
        # 1. Install i386 GTK/WebKitGTK stack (needs sudo, multiarch packages)
        install_i386_gtk_stack()

        # 2. Stage i386 PyGObject bindings
        pygobject_dist_packages = stage_pygobject_i386()

        # 3. Extract i386 Python runtime into a clean prefix
        python = extract_i386_python()

        # 4. Install pip
        install_pip(python)

        # 5. Install build dependencies
        install_build_deps(python, pygobject_dist_packages)

        # 6. Copy i386 ffmpeg if available
        copy_i386_ffmpeg()

        # 7. Build
        return build_installers(python)

    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    except Exception as e:
        log(f"Unexpected error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())