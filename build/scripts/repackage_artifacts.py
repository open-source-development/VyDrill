#!/usr/bin/env python3
"""
Repackage all artifacts after patching paths.py in the staged bundles.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = REPO_ROOT / "build" / "installers"
DIST_DIR = REPO_ROOT / "dist"
INSTALLERS_DIR = REPO_ROOT / "apps" / "installers"

VERSION = "1.0.0"

# Make the repo root the working directory
os.chdir(REPO_ROOT)
sys.path.insert(0, str(REPO_ROOT / "build" / "scripts"))

# Import the packaging functions from build_installers.py
from build_installers import (
    _build_deb,
    _build_tar_xz,
    _run,
)


def _repatch_paths_py(bundle_dir: Path) -> None:
    """Copy the fixed paths.py into the bundle."""
    src = REPO_ROOT / "backend" / "vydrill_engine" / "platform" / "paths.py"
    dst = bundle_dir / "vydrill_engine" / "platform" / "paths.py"
    if dst.exists():
        shutil.copy2(src, dst)
        print(f"  Patched: {dst}")
    else:
        print(f"  Warning: paths.py not found at {dst}")


def _rebuild_linux():
    """Rebuild Linux .deb and .tar.xz for both arches."""
    print("=== Rebuilding Linux artifacts ===")
    for arch in ("amd64", "i386"):
        print(f"\n--- {arch} ---")
        
        # Source is the PyInstaller output dir (dist/installer-linux-<arch>/vydrill/)
        exe_path = DIST_DIR / f"installer-linux-{arch}" / "vydrill" / "vydrill"
        if not exe_path.exists():
            print(f"  ERROR: executable not found at {exe_path}")
            continue
        
        # Patch paths.py in the bundle's _internal
        bundle_internal = exe_path.parent / "_internal"
        if bundle_internal.exists():
            _repatch_paths_py(bundle_internal)
        
        # Rebuild .deb
        if not _run(["dpkg-deb", "--version"], check=False).returncode == 0:
            print("  ERROR: dpkg-deb not found, skipping .deb")
        else:
            print(f"  Building .deb...")
            _build_deb(VERSION, arch, exe_path)
        
        # Rebuild .tar.xz
        print(f"  Building .tar.xz...")
        _build_tar_xz(VERSION, arch, exe_path, "linux")


def _rebuild_windows_tar():
    """Rebuild Windows .tar.xz for both arches."""
    print("\n=== Rebuilding Windows .tar.xz artifacts ===")
    for arch in ("amd64", "i386"):
        print(f"\n--- {arch} ---")
        
        # Source is dist/installer-windows-<arch>/ (has vydrill.exe + _internal/)
        exe_path = DIST_DIR / f"installer-windows-{arch}" / "vydrill.exe"
        if not exe_path.exists():
            print(f"  ERROR: executable not found at {exe_path}")
            continue
        
        # Patch paths.py in the bundle's _internal
        bundle_internal = exe_path.parent / "_internal"
        if bundle_internal.exists():
            _repatch_paths_py(bundle_internal)
        
        # Rebuild .tar.xz
        print(f"  Building .tar.xz...")
        _build_tar_xz(VERSION, arch, exe_path, "windows")


def _rebuild_windows_msi():
    """Rebuild Windows .msi using wixl for both arches."""
    print("\n=== Rebuilding Windows .msi artifacts with wixl ===")
    
    wixl_script = REPO_ROOT / "build" / "scripts" / "wixl_msi.py"
    icon_src = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.ico"
    
    for arch in ("amd64", "i386"):
        print(f"\n--- {arch} ---")
        
        # Source bundle (same as tar.xz)
        src_bundle = DIST_DIR / f"installer-windows-{arch}"
        if not src_bundle.exists():
            print(f"  ERROR: source bundle not found at {src_bundle}")
            continue
        
        # Stage bundle for wixl (same logic as build_windows.py::_build_msis)
        staging = BUILD_DIR / f"msi-{arch}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        
        app_staging = staging / "VyDrill"
        app_staging.mkdir(parents=True)
        shutil.copytree(src_bundle, app_staging, dirs_exist_ok=True)
        
        # Remove GTK icon theme (bloats the MSI)
        for icons_dir in (app_staging / "_internal" / "share" / "icons",):
            if icons_dir.exists():
                shutil.rmtree(icons_dir)
        for pycache in app_staging.rglob("__pycache__"):
            if pycache.is_dir():
                shutil.rmtree(pycache, ignore_errors=True)
        
        # Patch paths.py in the staged bundle
        _repatch_paths_py(app_staging / "_internal")
        
        # Icon
        icon_dst = staging / "vydrill.ico"
        if icon_src.exists():
            shutil.copy2(icon_src, icon_dst)
        else:
            icon_dst.write_bytes(b"")
        
        # Call wixl_msi.py
        msi_out = INSTALLERS_DIR / f"vydrill-{VERSION}-windows-{arch}.msi"
        if msi_out.exists():
            msi_out.unlink()
        
        print(f"  Building .msi with wixl...")
        _run([
            sys.executable,
            str(wixl_script),
            "--staging", str(app_staging),
            "--out", str(msi_out),
            "--arch", arch,
            "--version", VERSION,
            "--icon", str(icon_dst),
        ])
        
        size = msi_out.stat().st_size / 1024 / 1024
        print(f"  Built: {msi_out} ({size:.1f} MB)")


def main():
    print(f"Repackaging VyDrill {VERSION} artifacts with fixed detect_arch()")
    print("=" * 60)
    
    _rebuild_linux()
    _rebuild_windows_tar()
    _rebuild_windows_msi()
    
    print("\n" + "=" * 60)
    print("All done! Installers in:", INSTALLERS_DIR)
    print("=" * 60)
    for f in sorted(INSTALLERS_DIR.iterdir()):
        if f.is_file():
            print(f"  {f.name} ({f.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    main()