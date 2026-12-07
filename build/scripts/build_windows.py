#!/usr/bin/env python3
"""
Build the VyDrill Windows artifacts under Wine on a Linux host.

This script:
  1. Syncs the repository into the Wine prefix's Z: drive (or C:\vydrill).
  2. Runs the amd64 and i386 PyInstaller builds inside their respective
     Wine prefixes (with Windows Python 3.12 + PyInstaller installed).
  3. After each PyInstaller build, copies the onedir bundle back to the
     Linux filesystem for MSI creation with wixl.

The WebView2 runtime is pre-extracted on the Linux host and copied into
the bundle by ``collect_webview2_runtime.py`` (called as a post-build
step by ``build_installers.py``).

Usage:
    build/scripts/build_windows.py --arch both

Output (on the Linux filesystem):
    dist/installer-windows-amd64/   (Windows PyInstaller onedir)
    dist/installer-windows-i386/    (Windows PyInstaller onedir)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundle_audit
import js_runtime_bundle

REPO_ROOT = Path(__file__).resolve().parents[2]
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build" / "installers"

#: Where the downloaded runtimes are kept between builds.
RUNTIME_CACHE_DIR = REPO_ROOT / "build" / "runtime-cache"

# Wine prefix paths.  They live outside the repository, so they are named by
# environment variables and default to conventional locations under $HOME.
WINE64 = Path(
    os.environ.get("VYDRILL_WINE64_PREFIX", str(Path.home() / ".wine-py312"))
).expanduser()
WINE32 = Path(
    os.environ.get("VYDRILL_WINE32_PREFIX", str(Path.home() / ".wine-py312-i386"))
).expanduser()

# Windows Python paths inside the prefixes
PY64 = WINE64 / "drive_c" / "Python312" / "python.exe"
PY32 = WINE32 / "drive_c" / "Python312" / "python.exe"


def _run(
    command: list[str],
    env: dict | None = None,
    check: bool = True,
    cwd: Path | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(
        command,
        env=env,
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


def _sync_repo_to_wine(prefix: Path) -> None:
    """Rsync the repo to the Wine prefix's C:\\vydrill (faster than Z: drive)."""
    target = prefix / "drive_c" / "vydrill"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    # Exclude build artifacts and caches
    _run(
        [
            "rsync",
            "-a",
            "--delete",
            "--exclude",
            ".git",
            "--exclude",
            "__pycache__",
            "--exclude",
            "*.pyc",
            "--exclude",
            ".venv",
            "--exclude",
            "build-venv",
            "--exclude",
            "build-venv-i386",
            "--exclude",
            "build/installers",
            "--exclude",
            "dist",
            "--exclude",
            "*.log",
            "--exclude",
            "*.deb",
            "--exclude",
            "*.tar.xz",
            "--exclude",
            "*.msi",
            "--exclude",
            "*.egg-info",
            "--exclude",
            "apps/Mobile_apk",
            "--exclude",
            "tools/ffmpeg",
            "--exclude",
            ".mypy_cache",
            "--exclude",
            ".pytest_cache",
            "--exclude",
            ".ruff_cache",
            str(REPO_ROOT) + "/",
            str(target) + "/",
        ]
    )


def _ensure_challenge_solver(python: Path, prefix: Path) -> None:
    """Make sure the Wine build environment carries the challenge solver.

    ``yt-dlp-ejs`` ships the JavaScript that solves YouTube's challenge.
    Without it the site answers with a ladder of still images instead of the
    video, so an installer built without it would ship a feature that cannot
    work on the machine it is installed on.
    """
    env = {**os.environ, "WINEPREFIX": str(prefix)}
    check = _run(
        ["wine", str(python), "-c", "import yt_dlp_ejs"],
        env=env,
        check=False,
        capture=True,
    )
    if check.returncode == 0:
        print("==> The challenge solver is already installed")
        return

    print("==> Installing the challenge solver (yt-dlp-ejs) into the build environment")
    result = _run(
        ["wine", str(python), "-m", "pip", "install", "yt-dlp-ejs>=0.8.0"],
        env=env,
        check=False,
        capture=True,
    )
    if result.returncode != 0:
        raise SystemExit(
            "error: could not install yt-dlp-ejs into the Wine build environment\n"
            f"  python: {python}\n"
            "  the installers must ship the challenge solver"
        )


def _build_arch(prefix: Path, python: Path, arch: str) -> Path:
    """Run the Windows PyInstaller build for one architecture."""
    print(f"\n{'=' * 60}")
    print(f"Building Windows {arch} under Wine")
    print(f"{'=' * 60}")

    # The build environment needs the challenge solver before PyInstaller runs.
    _ensure_challenge_solver(python, prefix)

    # Sync the repo
    _sync_repo_to_wine(prefix)

    # The repo inside Wine is at C:\\vydrill
    repo = prefix / "drive_c" / "vydrill"

    # Run build_installers.py with Wine
    # We build PyInstaller only; MSI and tar.xz are built on Linux with wixl.
    # Use capture=True so stdout/stderr are pipes (Wine Python fails with "init_sys_streams"
    # when stdout is a regular file, e.g. when the parent script output is redirected).
    _run(
        [
            "wine",
            str(python),
            str(repo / "build" / "scripts" / "build_installers.py"),
            "--arch",
            arch,
            "--platform",
            "windows",
            "--skip-deb",
            "--skip-msi",
            "--skip-tar",
        ],
        env={"WINEPREFIX": str(prefix)},
        capture=True,
    )

    # The PyInstaller output on Windows is at C:\vydrill\dist\installer-windows-{arch}\vydrill\
    # but on some architectures it may be directly at C:\vydrill\dist\installer-windows-{arch}\
    wine_dist_vydrill = repo / "dist" / f"installer-windows-{arch}" / "vydrill"
    wine_dist_flat = repo / "dist" / f"installer-windows-{arch}"
    wine_dist = wine_dist_vydrill if wine_dist_vydrill.is_dir() else wine_dist_flat
    if not wine_dist.is_dir():
        raise SystemExit(
            f"error: PyInstaller did not produce {wine_dist_vydrill} or {wine_dist_flat}"
        )

    # Copy back to the Linux dist dir for wixl
    linux_dist = DIST_DIR / f"installer-windows-{arch}"
    if linux_dist.exists():
        shutil.rmtree(linux_dist)
    shutil.copytree(wine_dist, linux_dist, dirs_exist_ok=True)

    # Add WebView2 and .NET runtime on Linux side (avoids Wine CopyFile2 issue)
    _add_runtimes_to_bundle(linux_dist, arch)

    # Drop the files that do not belong in this bundle.
    _prune_bundle(linux_dist, arch)

    # Build gate: the bundle must not contain a binary that the target
    # platform or the target architecture cannot load.
    #
    # The one exception is Microsoft's own WebView2 layout: the x86 Fixed
    # Version Runtime ships ``dual_engine_adapter_x64.dll`` because the
    # 32-bit runtime drives a 64-bit browser process.  That file is part of
    # Microsoft's distribution and must not be pruned.
    bundle_audit.assert_platform_purity(
        linux_dist,
        "windows",
        arch=arch,
        allow=("webview2/x86/dual_engine_adapter_x64.dll",),
    )
    print(f"==> Platform purity check passed for the {arch} bundle")

    print(f"==> Copied {arch} bundle to {linux_dist}")
    exe_name = "vydrill.exe" if (linux_dist / "vydrill.exe").exists() else "vydrill"
    return linux_dist / exe_name


#: The runtime identifier of the WebView2 loader that matches each bundle.
WEBVIEW2_LOADER_RID = {"amd64": "win-x64", "i386": "win-x86"}


def _prune_bundle(bundle_dir: Path, arch: str) -> None:
    """Remove the files the bundle does not need.

    Two kinds of file are left behind by the build and do not belong in an
    installer:

    * the WebView2 loader of the **other** architectures.  A loader that does
      not match the process cannot be loaded — a 64-bit loader in a 32-bit
      process fails with ``Bad format. (0x8007000B)`` — so shipping them
      only invites the wrong one to be picked up.  The loader of the bundle's
      own architecture is kept, because that is the one the CLR has to find.
    * the ``*.bak`` copies that ``patch_pywebview.py`` keeps of the files it
      replaces.  They are build-time backups and are dead weight in the
      installer.
    * the ``clr_loader`` DLL for the other architecture.  ``load_netfx()``
      selects the DLL via ``sys.maxsize > 2**32`` (amd64 → ``amd64/``,
      i386 → ``x86/``), so the other one is never loaded by a process of
      this bundle's architecture.

    The loader lookup in pywebview tolerates a missing folder, so pruning
    does not change how the application behaves.
    """
    keep_rid = WEBVIEW2_LOADER_RID[arch]

    runtimes = bundle_dir / "_internal" / "webview" / "lib" / "runtimes"
    if runtimes.is_dir():
        for rid_dir in sorted(runtimes.iterdir()):
            if not rid_dir.is_dir() or rid_dir.name == keep_rid:
                continue
            shutil.rmtree(rid_dir)
            print(
                f"==> Removed the {rid_dir.name} WebView2 loader "
                f"(this bundle is {keep_rid})"
            )

    # clr_loader: keep the DLL that matches this process architecture,
    # remove the other one.
    clr_loader_dlls = bundle_dir / "_internal" / "clr_loader" / "ffi" / "dlls"
    if clr_loader_dlls.is_dir():
        keep_arch = "amd64" if arch == "amd64" else "x86"
        remove_arch = "x86" if arch == "amd64" else "amd64"
        remove_dir = clr_loader_dlls / remove_arch
        if remove_dir.is_dir():
            shutil.rmtree(remove_dir)
            print(
                f"==> Removed the clr_loader/{remove_arch} DLL "
                f"(this bundle is {keep_arch})"
            )

    removed = 0
    for path in bundle_dir.rglob("*.bak"):
        try:
            path.unlink()
            removed += 1
        except OSError:  # pragma: no cover - defensive
            pass
    if removed:
        print(f"==> Removed {removed} build backup files")


def _add_runtimes_to_bundle(bundle_dir: Path, arch: str) -> None:
    """Add WebView2 fixed-version runtime and .NET Windows Desktop runtime to the bundle.

    This runs on the Linux host after PyInstaller finishes inside Wine,
    avoiding Wine's unimplemented CopyFile2 for large directory copies.
    """
    cache_dir = REPO_ROOT / "build" / "runtime-cache" / "webview2"
    extracted = cache_dir / arch
    if extracted.is_dir() and any(extracted.rglob("msedgewebview2.exe")):
        folder_name = "x64" if arch == "amd64" else "x86"
        target = bundle_dir / "webview2" / folder_name
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"==> Copying WebView2 runtime for {arch} to {target}")
        shutil.copytree(extracted, target, dirs_exist_ok=True)
        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        print(f"==> Bundled WebView2 runtime for {arch} ({size / 1024 / 1024:.1f} MB)")
    else:
        print(f"==> Warning: no WebView2 runtime for {arch} at {extracted}")

    # 2. .NET Windows Desktop runtime
    dotnet_cache = REPO_ROOT / "build" / "runtime-cache" / "dotnet"
    dotnet_arch = "x64" if arch == "amd64" else "x86"
    dotnet_combined = dotnet_cache / f"combined-{dotnet_arch}"
    if dotnet_combined.is_dir() and (dotnet_combined / "dotnet.exe").is_file():
        target = bundle_dir / "dotnet"
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"==> Copying .NET runtime for {arch} to {target}")
        shutil.copytree(dotnet_combined, target, dirs_exist_ok=True)
        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        print(f"==> Bundled .NET runtime for {arch} ({size / 1024 / 1024:.1f} MB)")
    else:
        print(f"==> Warning: no .NET runtime for {arch} at {dotnet_combined}")

    # 3. The JavaScript runtime
    #
    # yt-dlp needs a JavaScript engine to solve the challenge pages that hide
    # YouTube's media.  The installer has to work on a machine that has no
    # JavaScript runtime installed, so VyDrill ships QuickJS-NG next to the
    # executable.
    js_runtime_bundle.stage(
        bundle_dir,
        "win32",
        arch,
        RUNTIME_CACHE_DIR / "js",
    )


def _verify_exe(exe: Path, arch: str) -> None:
    """Quick sanity check: the .exe must be the right architecture."""
    result = _run(["file", "-b", str(exe)], check=False, capture=True)
    out = result.stdout.strip()
    want = "PE32+ executable" if arch == "amd64" else "PE32 executable"
    if want not in out:
        raise SystemExit(
            f"error: {exe} architecture mismatch\n"
            f"  expected: {want}\n"
            f"  actual:   {out}"
        )
    print(f"==> Architecture check passed: {out}")


def _build_msis(version: str) -> list[Path]:
    """Build both MSIs from the staged bundles using wixl (via wixl_msi.py)."""
    results = []
    for arch in ("amd64", "i386"):
        exe = DIST_DIR / f"installer-windows-{arch}" / "vydrill.exe"
        if not exe.is_file():
            print(f"Warning: {exe} not found, skipping {arch} MSI")
            continue

        print(f"\n{'=' * 60}")
        print(f"Building MSI for {arch} with wixl")
        print(f"{'=' * 60}")

        staging = BUILD_DIR / f"msi-{arch}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)

        # Stage the bundle directly into the staging dir (files at root)
        app_staging = staging / "VyDrill"
        app_staging.mkdir(parents=True)
        shutil.copytree(exe.parent, app_staging, dirs_exist_ok=True)

        # Remove GTK icon theme (bloats the MSI)
        for icons_dir in (app_staging / "_internal" / "share" / "icons",):
            if icons_dir.exists():
                shutil.rmtree(icons_dir)
        for pycache in app_staging.rglob("__pycache__"):
            shutil.rmtree(pycache, ignore_errors=True)

        # Icon
        icon_src = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.ico"
        icon_dst = staging / "vydrill.ico"
        if icon_src.exists():
            shutil.copy2(icon_src, icon_dst)
        else:
            icon_dst.write_bytes(b"")

        # Call wixl_msi.py to generate WiX XML and build MSI
        msi_out = REPO_ROOT / "apps" / "installers" / f"vydrill-{version}-windows-{arch}.msi"
        _run(
            [
                sys.executable,
                str(REPO_ROOT / "build" / "scripts" / "wixl_msi.py"),
                "--staging",
                str(app_staging),
                "--out",
                str(msi_out),
                "--arch",
                arch,
                "--version",
                version,
                "--icon",
                str(icon_dst),
            ]
        )

        msi = REPO_ROOT / "apps" / "installers" / f"vydrill-{version}-windows-{arch}.msi"
        size = msi.stat().st_size / 1024 / 1024
        print(f"==> Built: {msi} ({size:.1f} MB)")
        results.append(msi)

    return results


def _build_tar_xz(version: str, arch: str) -> Path:
    """Package the Windows bundle into a portable .tar.xz."""
    exe = DIST_DIR / f"installer-windows-{arch}" / "vydrill.exe"
    if not exe.is_file():
        raise SystemExit(f"error: {exe} not found for tar.xz")

    staging = BUILD_DIR / f"tar-windows-{arch}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    tar_name = f"vydrill-{version}-windows-{arch}"
    shutil.copytree(exe.parent, staging / tar_name, dirs_exist_ok=True)

    installers_dir = REPO_ROOT / "apps" / "installers"
    installers_dir.mkdir(parents=True, exist_ok=True)
    tar_path = installers_dir / f"{tar_name}.tar.xz"
    if tar_path.exists():
        tar_path.unlink()

    _run(
        ["tar", "-cJf", str(tar_path), "-C", str(staging), tar_name],
        # Multi-threaded xz: the single-threaded compressor takes about ten
        # times as long for the 1.4 GB Windows bundle.
        env={**os.environ, "XZ_DEFAULTS": "-T0"},
    )

    # Verify the compressed stream before declaring success.  A build that is
    # interrupted leaves a truncated .xz that still has a plausible file size;
    # shipping it would hand users an archive that cannot be extracted.
    verify = subprocess.run(
        ["xz", "-t", str(tar_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if verify.returncode != 0:
        raise SystemExit(
            f"error: '{tar_path}' failed the xz integrity check; refusing to "
            f"publish a truncated archive\n{verify.stderr}"
        )

    print(f"==> Built: {tar_path} (xz integrity verified)")
    return tar_path


def _read_version() -> str:
    pyproject = REPO_ROOT / "pyproject.toml"
    for line in pyproject.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=["amd64", "i386", "both"], default="both")
    parser.add_argument("--skip-msi", action="store_true", help="Skip MSI creation")
    parser.add_argument("--skip-tar", action="store_true", help="Skip portable tar.xz")
    parser.add_argument(
        "--package-only",
        action="store_true",
        help=(
            "Only build the MSI/tar.xz packages from the bundles that are "
            "already staged in dist/.  The PyInstaller build is not repeated, "
            "which is what one wants after a code fix that does not change "
            "the runtime payload."
        ),
    )
    args = parser.parse_args(argv)

    version = _read_version()
    print(f"Building VyDrill {version} Windows artifacts under Wine")

    arches = ["amd64", "i386"] if args.arch == "both" else [args.arch]

    # Build PyInstaller bundles
    if not args.package_only:
        for arch in arches:
            prefix = WINE64 if arch == "amd64" else WINE32
            python = PY64 if arch == "amd64" else PY32
            exe = _build_arch(prefix, python, arch)
            _verify_exe(exe, arch)
    else:
        print("==> --package-only: reusing the bundles already in dist/")
        for arch in arches:
            exe = DIST_DIR / f"installer-windows-{arch}" / "vydrill.exe"
            if not exe.is_file():
                raise SystemExit(f"error: staged bundle not found at {exe}")
            _verify_exe(exe, arch)
            # The pruning is idempotent, so it is applied again here to make
            # sure a bundle that was staged before the pruning existed is
            # cleaned up as well.
            _prune_bundle(exe.parent, arch)

    # Build packages on Linux with wixl
    if not args.skip_msi:
        _build_msis(version)

    if not args.skip_tar:
        for arch in arches:
            _build_tar_xz(version, arch)

    print("\n" + "=" * 60)
    print("All done! Windows artifacts in:", REPO_ROOT / "apps" / "installers")
    print("=" * 60)
    for path in sorted((REPO_ROOT / "apps" / "installers").iterdir()):
        if path.is_file() and "windows" in path.name:
            print(f"  {path.name} ({path.stat().st_size / 1024 / 1024:.1f} MB)")

    return 0


if __name__ == "__main__":
    os.chdir(REPO_ROOT)
    sys.exit(main())