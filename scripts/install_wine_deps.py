#!/usr/bin/env python3
"""
Install Python build dependencies into a Wine prefix without running pip
inside Wine.

Building ``cryptography`` (and friends) from source inside Wine takes
hours.  Instead we download the *Windows* wheels on the Linux host with
``pip download --platform win_amd64`` and unpack them straight into the
prefix's ``site-packages``.  The wheels are already compiled, so this
takes seconds instead of hours.

Usage:
    scripts/install_wine_deps.py --prefix <wine-prefix> --arch amd64
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

#: The packages the Windows build needs.  ``pywebview`` pulls in
#: ``pythonnet`` on win32, which PyInstaller must be able to bundle; it is
#: downloaded separately (see SOURCE_PACKAGES) because its dependency
#: ``proxy_tools`` is only published as a source distribution.
PACKAGES = [
    "pyinstaller",
    "yt-dlp",
    "cryptography",
    "requests",
    "websockets",
    "mutagen",
    "curl_cffi",
    "urllib3",
    "static-ffmpeg",
    "setuptools",
    "wheel",
]

#: Mapping from our architecture names to pip's platform tags.
PLATFORM_TAGS = {
    "amd64": "win_amd64",
    "i386": "win32",
}

#: Packages with no wheel on Windows; installed from source.
#: `proxy_tools` (dependency of pywebview) is pure Python.
SDIST_PACKAGES = ["proxy_tools"]

#: Packages that force their dependencies to be resolved from source too.
#: We download these with --no-binary to get their full dep tree.
SOURCE_PACKAGES = ["pywebview"]

#: Architecture-independent wheels that pip's resolver skips because the
#: dependency marker (``sys_platform == "win32"``) is evaluated against the
#: *host* platform when downloading with ``--platform``.  `pythonnet` is
#: pywebview's bridge to the .NET runtime on Windows, and `pefile` /
#: `pywin32-ctypes` are PyInstaller's own Windows-only dependencies.
#: These are downloaded with ``--no-deps`` so their platform-specific
#: dependencies (cffi, pycparser) are not replaced with Linux wheels.
PLATFORM_WHEEL_PACKAGES = [
    "pythonnet",
    "clr_loader",
    "pefile",
    "pywin32-ctypes",
]


def _run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, check=False, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if check and result.returncode != 0:
        raise SystemExit(
            f"error: '{printable}' failed with code {result.returncode}"
        )
    return result


def download_wheels(arch: str, workdir: Path) -> list[Path]:
    """Download every wheel (and sdist-free dependency) for the platform."""
    platform_tag = PLATFORM_TAGS[arch]
    workdir.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--only-binary=:all:",
        "--platform",
        platform_tag,
        "--python-version",
        "3.12",
        "--implementation",
        "cp",
        "--abi",
        "cp312",
        "--dest",
        str(workdir),
        *PACKAGES,
    ]
    _run(command)
    return sorted(workdir.glob("*.whl"))


def download_source_packages(workdir: Path) -> list[Path]:
    """Download source packages and their deps for packages with no wheels."""
    workdir.mkdir(parents=True, exist_ok=True)
    for package in SOURCE_PACKAGES:
        _run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-binary=:all:",
                "--dest",
                str(workdir),
                package,
            ]
        )
    return sorted(workdir.glob("*.tar.gz"))


def download_sdists(workdir: Path) -> list[Path]:
    """Download the pure-Python source-only packages."""
    workdir.mkdir(parents=True, exist_ok=True)
    for package in SDIST_PACKAGES:
        _run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-binary=:all:",
                "--no-deps",
                "--dest",
                str(workdir),
                package,
            ]
        )
    return sorted(workdir.glob("*.tar.gz"))


def unpack_sdists(sdists: list[Path], site_packages: Path) -> None:
    """Unpack pure-Python source distributions into site-packages."""
    import tarfile

    site_packages.mkdir(parents=True, exist_ok=True)
    for sdist in sdists:
        print(f"==> Unpacking sdist {sdist.name}", flush=True)
        with tarfile.open(sdist) as archive:
            # The sdist contains a single top-level directory; strip it.
            members = archive.getmembers()
            prefix = members[0].name.split("/")[0] + "/"
            for member in members:
                if not member.name.startswith(prefix):
                    continue
                member.name = member.name[len(prefix):]
                if member.name:
                    archive.extract(member, path=site_packages)


def download_platform_wheels(workdir: Path) -> list[Path]:
    """Download architecture-independent wheels that markers would skip."""
    workdir.mkdir(parents=True, exist_ok=True)
    for package in PLATFORM_WHEEL_PACKAGES:
        _run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--no-deps",
                "--dest",
                str(workdir),
                package,
            ]
        )
    return sorted(workdir.glob("*.whl"))


def build_wheels_from_sdists(sdists: list[Path], outdir: Path) -> list[Path]:
    """Turn source distributions into wheels.

    Unpacking an sdist by hand is not reliable: modern packages use a
    ``src/`` layout, so the module would end up in ``site-packages/src/``.
    Building a wheel first puts everything where it belongs.
    """
    if not sdists:
        return []

    outdir.mkdir(parents=True, exist_ok=True)
    _run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--wheel-dir",
            str(outdir),
            *[str(s) for s in sdists],
        ]
    )
    return sorted(outdir.glob("*.whl"))


def unpack_package_dir(package_dir: Path, site_packages: Path) -> None:
    """Unpack every wheel and sdist found in a download directory."""
    wheels = sorted(package_dir.glob("*.whl"))
    sdists = sorted(package_dir.glob("*.tar.gz"))

    site_packages.mkdir(parents=True, exist_ok=True)
    for wheel in wheels:
        print(f"==> Unpacking {wheel.name}", flush=True)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(site_packages)

    import tarfile

    for sdist in sdists:
        print(f"==> Unpacking sdist {sdist.name}", flush=True)
        with tarfile.open(sdist) as archive:
            members = archive.getmembers()
            prefix = members[0].name.split("/")[0] + "/"
            for member in members:
                if not member.name.startswith(prefix):
                    continue
                member.name = member.name[len(prefix):]
                if member.name:
                    archive.extract(member, path=site_packages)

    _compile_scripts(site_packages)


def unpack_wheels(wheels: list[Path], site_packages: Path) -> None:
    """Unpack wheels into the prefix's site-packages folder."""
    site_packages.mkdir(parents=True, exist_ok=True)
    for wheel in wheels:
        print(f"==> Unpacking {wheel.name}", flush=True)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(site_packages)

    # Every wheel ships a .dist-info; make pip aware of them.
    _compile_scripts(site_packages)


def _compile_scripts(site_packages: Path) -> None:
    """Generate console-script wrappers for the installed packages."""
    scripts = site_packages.parent.parent / "Scripts"
    scripts.mkdir(parents=True, exist_ok=True)

    for dist_info in site_packages.glob("*.dist-info"):
        entry_points = dist_info / "entry_points.txt"
        if not entry_points.is_file():
            continue
        section = None
        for line in entry_points.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            if not line.startswith((" ", "\t")):
                section = line
                continue
            if section != "[console_scripts]":
                continue
            if "=" not in line:
                continue
            name, target = line.split("=", 1)
            name = name.strip()
            target = target.strip()
            module, _, func = target.partition(":")
            wrapper = scripts / f"{name}.py"
            wrapper.write_text(
                "# -*- coding: utf-8 -*-\n"
                "import re\n"
                "import sys\n"
                f"from {module} import {func}\n"
                "if __name__ == '__main__':\n"
                f"    sys.argv[0] = re.sub(r'(-script\\.pyw|\\.exe)?$', '', sys.argv[0])\n"
                f"    sys.exit({func}())\n",
                encoding="utf-8",
            )
            print(f"==> Script: {wrapper.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", required=True, help="Wine prefix directory")
    parser.add_argument("--arch", choices=["amd64", "i386"], required=True)
    parser.add_argument(
        "--workdir",
        default="/tmp/vydrill-build/wine-wheels",
        help="Where to download the wheels",
    )
    args = parser.parse_args()

    prefix = Path(args.prefix)
    site_packages = prefix / "drive_c" / "Python312" / "Lib" / "site-packages"
    if not site_packages.parent.is_dir():
        raise SystemExit(
            f"error: {site_packages.parent} does not exist; is the prefix ready?"
        )

    workdir = Path(args.workdir) / args.arch
    if workdir.exists():
        shutil.rmtree(workdir)

    # Packages whose dependency tree cannot be resolved from wheels alone
    # (pywebview needs the source-only proxy_tools) are downloaded first
    # into their own folder, then unpacked.
    source_dir = workdir.parent / f"{args.arch}-source"
    if source_dir.exists():
        shutil.rmtree(source_dir)
    source_dir.mkdir(parents=True)
    source_sdists = download_source_packages(source_dir)

    # Platform-independent wheels (pythonnet) that markers hide
    plat_dir = workdir.parent / f"{args.arch}-plat"
    if plat_dir.exists():
        shutil.rmtree(plat_dir)
    plat_dir.mkdir(parents=True)
    download_platform_wheels(plat_dir)

    wheels = download_wheels(args.arch, workdir)
    print(f"==> Downloaded {len(wheels)} wheels")

    # Build proper wheels from the source-only packages
    built_dir = workdir.parent / f"{args.arch}-built"
    if built_dir.exists():
        shutil.rmtree(built_dir)
    built_wheels = build_wheels_from_sdists(source_sdists, built_dir)
    print(f"==> Built {len(built_wheels)} wheels from sdists")

    unpack_package_dir(workdir, site_packages)
    unpack_package_dir(built_dir, site_packages)
    unpack_package_dir(plat_dir, site_packages)

    print(f"==> Installed into {site_packages}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
