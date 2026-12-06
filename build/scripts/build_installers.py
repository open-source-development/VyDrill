#!/usr/bin/env python3
"""
Build signed installers for VyDrill: .msi (Windows), .deb (Linux), .tar.xz (portable).

Produces:
  - vydrill-<version>-linux-amd64.deb
  - vydrill-<version>-linux-i386.deb
  - vydrill-<version>-windows-amd64.msi
  - vydrill-<version>-windows-i386.msi
  - vydrill-<version>-linux-amd64.tar.xz
  - vydrill-<version>-linux-i386.tar.xz
  - vydrill-<version>-windows-amd64.tar.xz
  - vydrill-<version>-windows-i386.tar.xz

All artifacts go to apps/installers/

Each installer is self-contained: bundles Python, all dependencies, FFmpeg,
and the native web-view runtime. No system Python or packages required.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundle_audit  # noqa: E402
import js_runtime_bundle  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLERS_DIR = REPO_ROOT / "apps" / "installers"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build" / "installers"

#: Where the JavaScript runtime and the other downloaded runtimes are kept.
RUNTIME_CACHE_DIR = REPO_ROOT / "build" / "runtime-cache"

# PyInstaller spec for the main application (onedir mode - creates a folder with all files)
PYINSTALLER_SPEC = '''# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['{entry_point}'],
    pathex={pathex},
    binaries={binaries},
    datas={datas},
    hiddenimports={hiddenimports},
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks={runtime_hooks},
    excludes={excludes},
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='{app_name}',
    debug=False,
    bootloader_ignore_signals=False,
    strip={strip},
    upx={upx},
    console={console},
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch={target_arch},
    codesign_identity={codesign_identity},
    entitlements_file={entitlements_file},
    icon={icon},
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip={strip},
    upx={upx},
    upx_exclude=[],
    name='{app_name}',
)
'''

# Debian control file template
DEBIAN_CONTROL = """Package: vydrill
Version: {version}
Section: multimedia
Priority: optional
Architecture: {arch}
Maintainer: VyDrill Team <team@vydrill.io>
Installed-Size: {installed_size}
Depends: {depends}
Description: VyDrill — From Stream to Storage
 VyDrill is a cross-platform desktop media acquisition and processing
 application. It downloads, converts, and manages media from online sources.
 .
 This package is self-contained and includes Python, all dependencies,
 FFmpeg, and the WebKitGTK runtime. No additional system packages are
 required.
"""

# Desktop entry template
DESKTOP_ENTRY = """[Desktop Entry]
Name=VyDrill
Comment=From Stream to Storage
Exec=/opt/vydrill/vydrill
Icon=vydrill
Terminal=false
Type=Application
Categories=AudioVideo;Network;Utility;
StartupNotify=true
MimeType=x-scheme-handler/vydrill;
"""

# AppImage desktop file (for portable tar.xz)
APPIMAGE_DESKTOP = """[Desktop Entry]
Name=VyDrill
Comment=From Stream to Storage
Exec=./vydrill
Icon=vydrill
Terminal=false
Type=Application
Categories=AudioVideo;Network;Utility;
"""

def _run(command: list[str], cwd: Path | None = None, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, cwd=str(cwd) if cwd else None, env=env, check=False, capture_output=True, text=True)
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if check and result.returncode != 0:
        raise SystemExit(f"error: '{printable}' failed with code {result.returncode}")
    return result


def _read_version() -> str:
    pyproject = REPO_ROOT / "pyproject.toml"
    for line in pyproject.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


def _get_pyinstaller_env(target_arch: str) -> dict:
    """Environment variables for cross-compilation."""
    env = os.environ.copy()
    if target_arch == "i386" and platform.machine() == "x86_64":
        env["CC"] = "gcc -m32"
        env["CXX"] = "g++ -m32"
        env["PKG_CONFIG_PATH"] = "/usr/lib/i386-linux-gnu/pkgconfig:/usr/share/pkgconfig"
        # Ensure PyInstaller's bindepend finds 32-bit libraries first
        env["LD_LIBRARY_PATH"] = "/usr/lib/i386-linux-gnu:/lib/i386-linux-gnu" + (
            ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
        )
    return env


def _collect_gi_typelines(target_arch: str = "") -> tuple[list, list]:
    """Collect the GObject-Introspection typelibs the web view needs.

    PyInstaller's analysis cannot "find" ``gi.repository.WebKit2`` — the
    ``gi.repository`` packages are created at run time by the introspection
    machinery, so there is no ``.py`` file for the analyser to locate and
    the matching hook is never triggered.  The typelibs therefore have to be
    collected explicitly, or the window never opens on a machine that does
    not already have WebKitGTK installed.

    Returns:
        ``(datas, binaries)`` in PyInstaller's ``(source, destination)``
        form.  Typelibs land in ``gi_typelibs/`` (the directory the GI
        runtime hook points ``GI_TYPELIB_PATH`` at) and the shared
        libraries in the bundle root (the directory already on
        ``LD_LIBRARY_PATH``).
    """
    datas: list[tuple[str, str]] = []
    binaries: list[tuple[str, str]] = []

    try:
        from PyInstaller.utils.hooks.gi import GiModuleInfo
    except ImportError:
        return datas, binaries

    # WebKit2 first, then the 4.0 fallback used on older distributions.
    for namespace, versions in (
        ("WebKit2", ("4.1", "4.0")),
        ("JavaScriptCore", ("4.1", "4.0")),
    ):
        for version in versions:
            try:
                info = GiModuleInfo(namespace, version)
            except Exception:
                continue
            if not info.available:
                continue
            try:
                info_binaries, info_datas, _ = info.collect_typelib_data()
            except Exception:
                continue
            for source, destination in info_datas:
                if (source, destination) not in datas:
                    datas.append((source, destination))
            for source, destination in info_binaries:
                # Filter out wrong-architecture binaries on multiarch systems.
                # For i386 target on amd64 host, skip x86_64 libraries.
                if target_arch == "i386" and _is_64bit_binary(source):
                    continue
                if (source, destination) not in binaries:
                    binaries.append((source, destination))
            print(
                f"==> Bundling GI namespace {namespace} {version}",
                flush=True,
            )
            break

    return datas, binaries


def _is_64bit_binary(path: str) -> bool:
    """Return True if the given file is a 64-bit ELF."""
    try:
        out = subprocess.run(["file", "-b", path], capture_output=True, text=True, check=False).stdout
        return "x86-64" in out
    except Exception:
        return False


def _purge_64bit_libs(internal_dir: Path) -> None:
    """Remove any 64-bit ELF shared libraries from the bundle's _internal dir.

    On a multiarch amd64 host building i386, PyInstaller may collect 64-bit
    system libraries.  This cleans them out so the WebKitGTK collector can
    replace them with the correct i386 versions.
    """
    removed = 0
    for lib in internal_dir.rglob("*.so*"):
        if lib.is_file() and _is_64bit_binary(str(lib)):
            try:
                lib.unlink()
                removed += 1
            except Exception:
                pass
    if removed:
        print(f"==> Purged {removed} 64-bit shared libraries from bundle")


def _prune_windows_only_webview_libs(internal_dir: Path) -> None:
    """Remove the Windows/Android-only pywebview payload from a Linux bundle.

    PyInstaller's ``hook-webview.py`` copies the whole ``webview/lib`` folder
    into the bundle: the two WebView2 managed assemblies, the WebView2 loader
    for all three Windows runtimes (arm64, x64, x86) and the Android jar.
    None of it is reachable on Linux — the GTK and Qt backends never ask for
    ``interop_dll_path()`` or ``android_jar_path()``, which are used only by
    the EdgeChromium and MSHTML backends (Windows) and by Android.

    Leaving the folder in place is not harmless.  The x64 and arm64 loaders
    are 64-bit PE files, so a 32-bit Linux artefact ends up carrying 64-bit
    Windows binaries: dead weight, and a failure of any architecture-purity
    audit of the installer.

    Only ``webview/lib`` is removed.  ``webview/js`` holds the polyfills the
    GTK and Qt backends load at runtime and has to stay.
    """
    lib_dir = internal_dir / "webview" / "lib"
    if not lib_dir.is_dir():
        return

    files = sum(1 for path in lib_dir.rglob("*") if path.is_file())
    shutil.rmtree(lib_dir, ignore_errors=True)
    if lib_dir.exists():  # pragma: no cover - defensive
        print(f"==> Warning: could not remove {lib_dir}")
    else:
        print(
            f"==> Removed the Windows/Android-only pywebview payload "
            f"({files} files) from the Linux bundle"
        )


def _ffmpeg_platform_key(target_arch: str) -> str:
    """Return the static_ffmpeg platform key for the given build target.

    This is the folder name ``static_ffmpeg`` uses *at runtime* — it is what
    ``static_ffmpeg.run.get_platform_dir()`` resolves to on the target
    machine, so the bundled binaries have to land in exactly this folder.
    """
    is_linux = sys.platform.startswith("linux")
    is_windows = sys.platform == "win32"
    is_darwin = sys.platform == "darwin"

    if is_linux:
        # 32-bit and 64-bit Linux share the "linux" key; the bundled
        # binaries differ, but the runtime lookup does not.
        return "linux"
    if is_windows:
        return "win32"
    if is_darwin:
        return "darwin_arm64" if target_arch == "arm64" else "darwin"
    return "linux"


def _ffmpeg_cache_key(platform_key: str, target_arch: str) -> str:
    """Return the runtime-cache folder name for the given target.

    The *runtime* folder name inside the bundle is always the
    ``static_ffmpeg`` platform key (``linux``, ``win32``, ...), but the
    *build-time* cache folder has to be architecture specific because the
    upstream projects publish separate binaries per architecture:

    * ``linux-i386`` — the i686 static build from johnvansickle.com
      (static-ffmpeg only publishes 64-bit Linux binaries).
    * ``win32-i386`` — the genuine 32-bit PE32 build from
      yt-dlp/FFmpeg-Builds (the ``win32`` archive published by
      zackees/ffmpeg_bins is actually x86-64).
    """
    if platform_key == "linux" and target_arch == "i386":
        return "linux-i386"
    if platform_key == "win32" and target_arch == "i386":
        return "win32-i386"
    return platform_key


def _assert_binary_arch(binary_path: Path, target_arch: str, platform_key: str = "") -> None:
    """Verify a binary matches the target architecture.

    Raises SystemExit on mismatch.  Uses ``file`` (libmagic) which
    distinguishes PE32 (32-bit) from PE32+ (64-bit) on Windows,
    and ELF 32-bit vs 64-bit on Linux.
    """
    if target_arch not in ("amd64", "i386"):
        return
    try:
        out = subprocess.run(["file", "-b", str(binary_path)], capture_output=True, text=True, check=False).stdout
    except Exception as e:
        print(f"==> Warning: could not check binary arch: {e}", file=sys.stderr)
        return

    if platform_key == "win32":
        # Windows: PE format
        if target_arch == "i386":
            if "PE32 executable" not in out or "PE32+" in out:
                raise SystemExit(
                    f"error: ffmpeg binary architecture mismatch for i386 target\n"
                    f"  expected: PE32 (32-bit)\n"
                    f"  actual:   {out.strip()}\n"
                    f"  fix: place a 32-bit build in build/runtime-cache/win32-i386/"
                )
        elif target_arch == "amd64":
            if "PE32+ executable" not in out:
                raise SystemExit(
                    f"error: ffmpeg binary architecture mismatch for amd64 target\n"
                    f"  expected: PE32+ (64-bit)\n"
                    f"  actual:   {out.strip()}\n"
                    f"  fix: place a 64-bit build in build/runtime-cache/win32/"
                )
    elif platform_key in ("linux", "linux-i386", "darwin", "darwin_arm64"):
        # Linux: ELF format; macOS: Mach-O format
        if target_arch == "i386":
            if "ELF 32-bit" not in out and " i386 " not in out:
                raise SystemExit(
                    f"error: ffmpeg binary architecture mismatch for i386 target\n"
                    f"  expected: ELF 32-bit (i386) or Mach-O i386\n"
                    f"  actual:   {out.strip()}\n"
                )
        elif target_arch == "amd64":
            if "ELF 64-bit" not in out and " x86_64 " not in out:
                raise SystemExit(
                    f"error: ffmpeg binary architecture mismatch for amd64 target\n"
                    f"  expected: ELF 64-bit or Mach-O x86_64\n"
                    f"  actual:   {out.strip()}\n"
                )
    # Unknown platform — skip check


def _get_ffmpeg_source_dir(platform_key: str, target_arch: str = "") -> Path | None:
    """Find the source directory containing ffmpeg/ffprobe for the platform.

    Priority:
    1. VYDRILL_FFMPEG_DIR environment variable
    2. build/runtime-cache/<cache-key>/
    3. static_ffmpeg wheel's get_platform_dir()
    """
    # 1. Environment variable
    env_dir = os.environ.get("VYDRILL_FFMPEG_DIR")
    if env_dir:
        p = Path(env_dir)
        if p.is_dir():
            return p

    # 2. Local cache
    cache_dir = REPO_ROOT / "build" / "runtime-cache" / _ffmpeg_cache_key(
        platform_key, target_arch
    )
    if cache_dir.is_dir():
        return cache_dir

    # 3. Fall back to wheel (may not have binaries for cross-compiled targets)
    try:
        from static_ffmpeg import run as static_run
        platform_dir = Path(static_run.get_platform_dir())
        if platform_dir.exists():
            return platform_dir
    except Exception:
        pass

    return None


#: Static 32-bit Linux ffmpeg builds.  The static-ffmpeg project only
#: publishes 64-bit Linux binaries.
I386_FFMPEG_URL = "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-i686-static.tar.xz"


def _prepare_ffmpeg_cache(platform_key: str, target_arch: str = "") -> Path | None:
    """Ensure the runtime cache has ffmpeg/ffprobe for the platform.

    If the cache doesn't exist, download from the static-ffmpeg GitHub releases.
    """
    cache_key = _ffmpeg_cache_key(platform_key, target_arch)
    cache_dir = REPO_ROOT / "build" / "runtime-cache" / cache_key
    exe_suffix = ".exe" if platform_key == "win32" else ""

    if cache_dir.is_dir() and (cache_dir / f"ffmpeg{exe_suffix}").is_file():
        return cache_dir

    cache_dir.mkdir(parents=True, exist_ok=True)

    # The 32-bit Linux build uses the johnvansickle static build.
    if platform_key == "linux" and target_arch == "i386":
        return _prepare_i386_ffmpeg_cache(cache_dir)

    # Determine the download URL
    from static_ffmpeg.run import PLATFORM_ZIP_FILES
    url = PLATFORM_ZIP_FILES.get(platform_key)
    if not url:
        print(f"==> No download URL for {platform_key}", file=sys.stderr)
        return None

    zip_path = cache_dir / f"{platform_key}.zip"
    if not zip_path.exists():
        print(f"==> Downloading {platform_key} ffmpeg from {url}")
        import urllib.request
        try:
            urllib.request.urlretrieve(url, zip_path)
        except Exception as e:
            print(f"==> Download failed: {e}", file=sys.stderr)
            return None

    # Extract
    import zipfile
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            zf.extractall(cache_dir)
    except Exception as e:
        print(f"==> Extract failed: {e}", file=sys.stderr)
        return None

    # The zip may have a nested platform dir (e.g., "win32/ffmpeg.exe")
    nested = cache_dir / platform_key
    if nested.is_dir():
        for f in nested.iterdir():
            if f.is_file():
                shutil.move(str(f), str(cache_dir / f.name))
        shutil.rmtree(nested, ignore_errors=True)

    # Verify
    ffmpeg = cache_dir / f"ffmpeg{exe_suffix}"
    ffprobe = cache_dir / f"ffprobe{exe_suffix}"
    if ffmpeg.is_file() and ffprobe.is_file():
        return cache_dir

    print(f"==> Cache incomplete for {platform_key}", file=sys.stderr)
    return None


def _prepare_i386_ffmpeg_cache(cache_dir: Path) -> Path | None:
    """Download and unpack the 32-bit static Linux ffmpeg build."""
    archive = cache_dir / "ffmpeg-release-i686-static.tar.xz"
    if not archive.is_file():
        print(f"==> Downloading i386 ffmpeg from {I386_FFMPEG_URL}")
        import urllib.request
        try:
            urllib.request.urlretrieve(I386_FFMPEG_URL, archive)
        except Exception as e:
            print(f"==> Download failed: {e}", file=sys.stderr)
            return None

    import tarfile
    try:
        with tarfile.open(archive, "r:xz") as tf:
            for member in tf.getmembers():
                name = Path(member.name).name
                if name in {"ffmpeg", "ffprobe"} and member.isfile():
                    member.name = name
                    tf.extract(member, path=cache_dir)
    except Exception as e:
        print(f"==> Extract failed: {e}", file=sys.stderr)
        return None

    ffmpeg = cache_dir / "ffmpeg"
    ffprobe = cache_dir / "ffprobe"
    if ffmpeg.is_file() and ffprobe.is_file():
        for path in (ffmpeg, ffprobe):
            path.chmod(0o755)
        return cache_dir

    print("==> Cache incomplete for linux-i386", file=sys.stderr)
    return None


def _collect_datas_and_binaries(target_arch: str = "") -> tuple[list, list]:
    """Collect all data files and binaries needed for the bundle."""
    datas = []
    binaries = []

    # Static assets (UI)
    static_dir = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"
    if static_dir.exists():
        datas.append((str(static_dir), "vydrill_desktop/static"))

    # Assets (icons)
    assets_dir = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets"
    if assets_dir.exists():
        datas.append((str(assets_dir), "vydrill_desktop/assets"))

    # Engine package
    engine_dir = REPO_ROOT / "backend" / "vydrill_engine"
    if engine_dir.exists():
        datas.append((str(engine_dir), "vydrill_engine"))

    # The WebKitGTK typelibs and libraries.  Without these the window cannot
    # open on a machine that has no WebKitGTK installed.
    gi_datas, gi_binaries = _collect_gi_typelines(target_arch)
    datas.extend(gi_datas)
    binaries.extend(gi_binaries)

    # Bundle FFmpeg/FFprobe via static_ffmpeg's bin directory so BinaryManager
    # finds them at runtime (it looks for static_ffmpeg/bin/<platform_key>/).
    platform_key = _ffmpeg_platform_key(target_arch)
    source_dir = _get_ffmpeg_source_dir(platform_key, target_arch)
    if source_dir is None:
        source_dir = _prepare_ffmpeg_cache(platform_key, target_arch)

    if source_dir and source_dir.is_dir():
        ffmpeg_name = "ffmpeg.exe" if platform_key == "win32" else "ffmpeg"
        ffprobe_name = "ffprobe.exe" if platform_key == "win32" else "ffprobe"
        if (source_dir / ffmpeg_name).is_file() and (source_dir / ffprobe_name).is_file():
            # Guard against shipping the wrong architecture.  The upstream
            # "win32" archive published by zackees/ffmpeg_bins is actually
            # x86-64, which produced a 32-bit installer that could not run
            # its own ffmpeg ("Bad EXE format", WinError 193).
            _assert_binary_arch(source_dir / ffmpeg_name, target_arch, platform_key)
            _assert_binary_arch(source_dir / ffprobe_name, target_arch, platform_key)
            # Copy only the two binaries into a staging folder: the source
            # directory may also hold the downloaded archive, licence text
            # and man pages, which have no business in the installer.
            staging = BUILD_DIR / f"ffmpeg-{platform_key}-{target_arch or 'host'}"
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            for name in (ffmpeg_name, ffprobe_name):
                shutil.copy2(source_dir / name, staging / name)
                (staging / name).chmod(0o755)
            datas.append((str(staging), f"static_ffmpeg/bin/{platform_key}"))
            print(f"==> Bundling ffmpeg/ffprobe for {platform_key} from {source_dir}")
        else:
            print(f"==> Warning: ffmpeg/ffprobe not found in {source_dir}", file=sys.stderr)
    else:
        print(f"==> Warning: could not locate ffmpeg binaries for {platform_key}", file=sys.stderr)

    return datas, binaries


def _collect_webkitgtk_runtime(bundle_dir: Path, target_arch: str) -> None:
    """Bundle the WebKitGTK runtime into a Linux PyInstaller bundle.

    The PyInstaller GI hook only collects the libraries that GObject
    introspection names directly.  WebKitGTK pulls in a large transitive
    closure (GStreamer, Secret, Manette, ICU, ...) that the hook never
    sees, so the window fails to open on a machine without WebKitGTK
    installed.  This walks the closure and copies what is missing.

    The libraries go into ``_internal/`` — the directory the bootloader
    already puts on ``LD_LIBRARY_PATH`` — because the dynamic loader only
    reads that variable when the process starts, and a runtime hook runs
    far too late to change it.
    """
    collector = REPO_ROOT / "build" / "scripts" / "collect_webview_runtime.py"
    if not collector.exists():
        print("==> WebKitGTK collector missing; skipping", file=sys.stderr)
        return

    result = subprocess.run(
        [sys.executable, str(collector), str(bundle_dir), target_arch],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if result.returncode != 0:
        raise SystemExit(
            "error: could not bundle the WebKitGTK runtime "
            f"(exit code {result.returncode})"
        )


def _collect_webview2_runtime(bundle_dir: Path, target_arch: str) -> None:
    """Bundle the WebView2 fixed-version runtime into a Windows bundle.

    Without Edge or WebView2 installed, pywebview falls back to the
    Internet Explorer control, which cannot render the interface — the
    window opens blank or never opens at all.  Shipping the fixed-version
    runtime with the application removes that dependency entirely.

    The runtime is a large Microsoft Cabinet archive; it is kept in
    ``build/runtime-cache/webview2/`` so it is only downloaded once.  The
    archive is pre-extracted on the Linux host (extracting it inside Wine
    is painfully slow), so the collector normally copies a directory.
    """
    cache_dir = REPO_ROOT / "build" / "runtime-cache" / "webview2"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # Prefer the pre-extracted directory; fall back to the raw archive.
    extracted = cache_dir / target_arch
    cab_file = cache_dir / f"{target_arch}.cab"

    if extracted.is_dir() and any(extracted.rglob("msedgewebview2.exe")):
        source = extracted
    elif cab_file.is_file():
        source = cab_file
    else:
        print(
            f"==> Warning: no WebView2 runtime for {target_arch} in "
            f"{cache_dir}; the window will need Edge or WebView2 installed",
            file=sys.stderr,
        )
        return

    collector = REPO_ROOT / "build" / "scripts" / "collect_webview2_runtime.py"
    if not collector.exists():
        print("==> WebView2 collector missing; skipping", file=sys.stderr)
        return

    result = subprocess.run(
        [sys.executable, str(collector), str(bundle_dir), target_arch, str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if result.returncode != 0:
        raise SystemExit(
            "error: could not bundle the WebView2 runtime "
            f"(exit code {result.returncode})"
        )


def _collect_js_runtime(bundle_dir: Path, target_arch: str) -> None:
    """Bundle the JavaScript runtime into the application bundle.

    yt-dlp needs a JavaScript engine to solve the challenge pages that hide
    YouTube's media.  The installers have to work on a machine that has no
    JavaScript runtime installed, so VyDrill ships QuickJS-NG next to the
    executable, where the engine finds it without any configuration.
    """
    platform_key = _ffmpeg_platform_key(target_arch)
    js_runtime_bundle.stage(
        bundle_dir,
        platform_key,
        target_arch,
        RUNTIME_CACHE_DIR / "js",
    )


def _collect_hiddenimports() -> list[str]:
    """All hidden imports needed for PyInstaller."""
    return [
        # Core
        "yt_dlp",
        "yt_dlp.extractor",
        "yt_dlp.postprocessor",
        "yt_dlp_ejs",
        "pywebview",
        "webview",
        "webview.platforms",
        # static-ffmpeg: the bundled ffmpeg/ffprobe live next to this package
        "static_ffmpeg",
        "static_ffmpeg.run",
        "static_ffmpeg._add_paths",
        # GTK/GLib
        "gi",
        "gi.repository.Gtk",
        "gi.repository.Gdk",
        "gi.repository.GLib",
        "gi.repository.GObject",
        "gi.repository.WebKit2",
        "gi.repository.JavaScriptCore",
        "gi.repository.Soup",
        # Engine modules
        "vydrill_engine",
        "vydrill_engine.application",
        "vydrill_engine.application.bootstrap",
        "vydrill_engine.application.job_service",
        "vydrill_engine.diagnostics",
        "vydrill_engine.domain",
        "vydrill_engine.download",
        "vydrill_engine.ipc",
        "vydrill_engine.ipc.server",
        "vydrill_engine.media",
        "vydrill_engine.media.process",
        "vydrill_engine.persistence",
        "vydrill_engine.platform",
        "vydrill_engine.platform.paths",
        "vydrill_engine.source_adapters",
        "vydrill_engine.source_adapters.base",
        "vydrill_engine.source_adapters.youtube",
        "vydrill_engine.source_adapters.ytdlp",
        "vydrill_engine.streaming",
        # Desktop shell
        "vydrill_desktop",
        "vydrill_desktop.app",
        "vydrill_desktop.assets",
        "vydrill_desktop.bridge",
        "vydrill_desktop.single_instance",
        "vydrill_desktop.window",
        # Stdlib
        "asyncio",
        "json",
        "logging",
        "pathlib",
        "sqlite3",
        "ssl",
        "threading",
        "urllib.request",
        "urllib.error",
        "urllib.parse",
        "http.server",
        "http.client",
        "email",
        "mimetypes",
        # Additional hidden imports that PyInstaller might miss
        "websockets",
        "requests",
        "urllib3",
        "mutagen",
        "certifi",
        "secretstorage",
        "curl_cffi",
    ]


def _collect_excludes() -> list[str]:
    """Modules to leave out of the bundle.

    The Qt and Electron web-view backends are never used on Linux, and
    they drag in hundreds of megabytes of shared libraries.  Tk is not
    used at all.  Excluding them keeps the installer small.
    """
    excludes = [
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "PyQt5.QtCore",
        "PyQt5.QtGui",
        "PyQt5.QtWebEngine",
        "PyQt5.QtWebEngineWidgets",
        "PyQt6.QtCore",
        "PyQt6.QtGui",
        "PyQt6.QtWebEngine",
        "PyQt6.QtWebEngineWidgets",
        "PySide2.QtCore",
        "PySide2.QtGui",
        "PySide2.QtWebEngine",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWebEngine",
        "tkinter",
        "test",
        "unittest",
        "pydoc_data",
        "lib2to3",
        "pip",
    ]

    # Python 3.12 removed distutils from the stdlib; setuptools provides a
    # vendored copy.  PyInstaller's "hook-distutils" aliases
    # "setuptools._distutils" to "distutils", but it refuses to do so when
    # "distutils" is already listed as excluded.  Only exclude them when
    # setuptools is not installed in the build environment (e.g. the Linux
    # build venv), otherwise the build aborts with
    #   ValueError: Target module "distutils" already imported as ExcludedModule
    if importlib.util.find_spec("setuptools") is None:
        excludes.extend(["distutils", "setuptools"])

    return excludes


def _build_pyinstaller(version: str, target_arch: str, onefile: bool = False) -> Path:
    """Build the PyInstaller executable."""
    machine = platform.machine()
    is_linux = sys.platform.startswith("linux")
    is_windows = sys.platform == "win32"
    is_darwin = sys.platform == "darwin"

    app_name = "vydrill"
    entry_point = REPO_ROOT / "build" / "scripts" / "entry_point.py"
    icon = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.ico"

    datas, binaries = _collect_datas_and_binaries(target_arch)
    hiddenimports = _collect_hiddenimports()
    excludes = _collect_excludes()

    # The challenge solver has to be in the build environment.  The installers
    # ship it, and without it YouTube answers with a ladder of still images
    # instead of the video.
    js_runtime_bundle.assert_challenge_solver()

    # Hooks directory for WebKitGTK / JavaScriptCore typelibs
    # On Windows (including Wine), use the Windows path so PyInstaller can find it
    is_windows = sys.platform == "win32"
    if is_windows:
        # Inside Wine the repo is at C:\vydrill (synced by build_windows.py)
        hooks_dir = Path(r"C:\vydrill\build\scripts\hooks")
    else:
        hooks_dir = REPO_ROOT / "build" / "scripts" / "hooks"

    # Runtime hook to block Qt imports
    runtime_hooks = [
        str(REPO_ROOT / "build" / "scripts" / "qt_blocker_hook.py"),
    ]

    # Add WebKitGTK runtime hook on Linux
    if is_linux:
        runtime_hooks.append(str(REPO_ROOT / "build" / "scripts" / "hooks" / "pyi_rth_webkit2.py"))

    # Add .NET runtime hook on Windows (points pythonnet at the bundled
    # Windows Desktop runtime so the app works without a system-wide .NET)
    if is_windows:
        runtime_hooks.append(str(REPO_ROOT / "build" / "scripts" / "hooks" / "pyi_rth_dotnet.py"))
        # Add pywebview platform collector (platforms/ dir is dynamically imported)
        runtime_hooks.append(str(REPO_ROOT / "build" / "scripts" / "hooks" / "pyi_rth_pywebview.py"))

    # Pathex for PyInstaller
    pathex = [str(REPO_ROOT), str(REPO_ROOT / "backend"), str(REPO_ROOT / "apps" / "desktop" / "shell")]

    # Build directory
    #
    # The output directory is scoped by platform as well as architecture.
    # Linux and Windows builds used to share ``dist/installer-<arch>``, which
    # meant that building the Windows bundle destroyed the Linux one (and the
    # other way round).  The two platforms are now kept apart.
    platform_tag = "windows" if is_windows else "linux"
    build_dir = BUILD_DIR / f"pyinstaller-{platform_tag}-{target_arch}"
    dist_dir = DIST_DIR / f"installer-{platform_tag}-{target_arch}"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    build_dir.mkdir(parents=True)
    dist_dir.mkdir(parents=True)

    # Generate spec file
    spec_content = PYINSTALLER_SPEC.format(
        entry_point=entry_point.as_posix(),
        pathex=pathex,
        binaries=binaries,
        datas=datas,
        hiddenimports=hiddenimports,
        excludes=excludes,
        app_name=app_name,
        strip="True" if not is_windows else "False",
        upx="True" if not is_windows else "False",
        console="False",
        target_arch=f"'{target_arch}'" if target_arch else "None",
        codesign_identity="None",
        entitlements_file="None",
        icon=f"'{icon.as_posix()}'" if icon.exists() else "None",
        runtime_hooks=runtime_hooks,
    )
    # Insert hookspath into the spec
    spec_content = spec_content.replace("hookspath=[]", f"hookspath=[{hooks_dir.as_posix()!r}]")
    spec_file = build_dir / f"{app_name}.spec"
    spec_file.write_text(spec_content, encoding="utf-8")

    # Run PyInstaller
    env = _get_pyinstaller_env(target_arch)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--clean",
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir),
        str(spec_file),
    ]
    _run(cmd, env=env)

    # Find the built executable
    if is_windows:
        exe = dist_dir / app_name / f"{app_name}.exe"
    else:
        exe = dist_dir / app_name / app_name

    if not exe.exists():
        raise SystemExit(f"PyInstaller did not produce expected executable: {exe}")

    # Sanity check: the executable architecture must match the requested target.
    if is_linux and target_arch:
        file_out = _run(["file", "-b", str(exe)], check=False).stdout.strip()
        want = "ELF 32-bit" if target_arch == "i386" else "ELF 64-bit"
        if want not in file_out:
            raise SystemExit(
                f"error: built executable architecture mismatch\n"
                f"  expected: {want}\n"
                f"  actual:   {file_out}\n"
                f"  hint: run this build with a {target_arch} Python interpreter"
            )
        print(f"==> Architecture check passed: {file_out}")

    # Remove any wrong-architecture shared libraries from the bundle before
    # the WebKitGTK collector runs, so it can replace them with the correct
    # architecture's libraries.
    if is_linux and target_arch == "i386":
        _purge_64bit_libs(exe.parent / "_internal")

    # Remove the Windows/Android-only pywebview payload from a Linux bundle.
    # It is dead weight there, and the 64-bit WebView2 loaders it contains
    # would otherwise leak into a 32-bit Linux artefact.
    if is_linux:
        _prune_windows_only_webview_libs(exe.parent / "_internal")

    # Post-build: Collect WebKitGTK runtime closure on Linux
    if is_linux:
        _collect_webkitgtk_runtime(exe.parent, target_arch)

    # Post-build: Bundle the WebView2 runtime on Windows.
    # NOTE: When running inside Wine (via build_windows.py), this is skipped
    # because shutil.copytree triggers CopyFile2 which Wine 9.0 doesn't
    # implement.  The WebView2 + .NET runtime are instead added to the bundle
    # on the Linux side by build_windows.py after PyInstaller finishes.
    # Detect Wine by checking WINEPREFIX env var (set by build_windows.py).
    if is_windows and not os.environ.get("WINEPREFIX"):
        _collect_webview2_runtime(exe.parent, target_arch)

    # Post-build: Bundle the JavaScript runtime.
    #
    # Under Wine the download and the copy happen on the Linux side instead
    # (build_windows.py), because Wine's network stack is not dependable and
    # its CopyFile2 implementation is missing.
    if not os.environ.get("WINEPREFIX"):
        _collect_js_runtime(exe.parent, target_arch)

    # Remove the bundled GTK icon theme (~176 MB). Target systems already
    # ship their own icon theme (Adwaita, etc.) and GTK falls back to it.
    # Keeping it bloats the installer for no benefit.
    icons = exe.parent / "_internal" / "share" / "icons"
    if icons.exists():
        shutil.rmtree(icons)

    # Remove __pycache__ directories from the bundle.
    for pycache in list((exe.parent / "_internal").rglob("__pycache__")):
        if pycache.is_dir():
            shutil.rmtree(pycache, ignore_errors=True)

    # Fix: PyInstaller caches libpython by version only (not architecture),
    # so on multiarch systems the cached libpython may be the wrong arch.
    # Replace with the correct architecture-specific libpython.
    # We derive the path from sys.executable since we run with the target
    # architecture's Python interpreter.
    if is_linux and target_arch == "i386":
        # sys.executable is the i386 Python (e.g. <python-prefix>/usr/bin/python3.12)
        # libpython is at <prefix>/lib/i386-linux-gnu/libpython3.12.so.1.0
        exe_path = Path(sys.executable)
        libpython_src = exe_path.parent.parent / "lib" / "i386-linux-gnu" / "libpython3.12.so.1.0"
        if libpython_src.exists():
            bundled_libpython = exe.parent / "_internal" / "libpython3.12.so.1.0"
            shutil.copy2(libpython_src, bundled_libpython)
            print(f"==> Installed correct i386 libpython from {libpython_src}")
        else:
            print(f"==> Warning: i386 libpython not found at {libpython_src}")

    # Build gate: the bundle must not contain a binary that the target
    # platform or the target architecture cannot load.  A bundle that fails
    # this check is rejected here rather than packaged and signed.
    if is_linux:
        bundle_audit.assert_platform_purity(
            exe.parent, "linux", arch=target_arch or ""
        )
        print(f"==> Platform purity check passed for the {target_arch} bundle")

    return exe


def _build_deb(version: str, arch: str, exe_path: Path) -> Path:
    """Build a .deb package for Linux."""
    deb_name = f"vydrill-{version}-linux-{arch}"
    deb_dir = BUILD_DIR / f"deb-{arch}"
    if deb_dir.exists():
        shutil.rmtree(deb_dir)

    # Directory structure
    opt_dir = deb_dir / "opt" / "vydrill"
    opt_dir.mkdir(parents=True)
    usr_bin = deb_dir / "usr" / "bin"
    usr_bin.mkdir(parents=True)
    usr_share_applications = deb_dir / "usr" / "share" / "applications"
    usr_share_applications.mkdir(parents=True)
    usr_share_icons = deb_dir / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps"
    usr_share_icons.mkdir(parents=True)

    # The PyInstaller onedir output is a directory containing the executable and _internal folder
    pyi_output_dir = exe_path.parent  # e.g., dist/installer-amd64/vydrill/
    if pyi_output_dir.is_dir():
        # Copy the entire PyInstaller output directory
        shutil.copytree(pyi_output_dir, opt_dir, dirs_exist_ok=True)
    else:
        # onefile mode
        shutil.copy2(exe_path, opt_dir / "vydrill")
        (opt_dir / "vydrill").chmod(0o755)

    # Copy icon
    icon_src = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.png"
    if icon_src.exists():
        shutil.copy2(icon_src, usr_share_icons / "vydrill.png")

    # Wrapper script in /usr/bin
    wrapper = usr_bin / "vydrill"
    wrapper.write_text("""#!/bin/sh
exec /opt/vydrill/vydrill "$@"
""", encoding="utf-8")
    wrapper.chmod(0o755)

    # Desktop entry
    desktop_file = usr_share_applications / "vydrill.desktop"
    desktop_file.write_text(DESKTOP_ENTRY, encoding="utf-8")

    # DEBIAN control
    debian_dir = deb_dir / "DEBIAN"
    debian_dir.mkdir(parents=True)

    # Calculate installed size in KB
    installed_size = sum(f.stat().st_size for f in deb_dir.rglob("*") if f.is_file()) // 1024

    depends = "libc6 (>= 2.31), libglib2.0-0 (>= 2.64), libgtk-3-0 (>= 3.24), libwebkit2gtk-4.1-0 (>= 2.38), libjavascriptcoregtk-4.1-0 (>= 2.38), libsoup-3.0-0 (>= 3.0), libgdk-pixbuf-2.0-0 (>= 2.40), libatk1.0-0 (>= 2.36), libcairo2 (>= 1.16), libpango-1.0-0 (>= 1.44)"
    if arch == "i386":
        depends = depends.replace("libc6", "libc6-i386")

    control = DEBIAN_CONTROL.format(
        version=version,
        arch=arch,
        installed_size=installed_size,
        depends=depends,
    )
    (debian_dir / "control").write_text(control, encoding="utf-8")

    # Post-install script
    postinst = debian_dir / "postinst"
    postinst.write_text("""#!/bin/sh
set -e
update-desktop-database /usr/share/applications
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true
exit 0
""", encoding="utf-8")
    postinst.chmod(0o755)

    # Post-remove script
    postrm = debian_dir / "postrm"
    postrm.write_text("""#!/bin/sh
set -e
update-desktop-database /usr/share/applications
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true
exit 0
""", encoding="utf-8")
    postrm.chmod(0o755)

    # Build the .deb.
    #
    # NOTE: dpkg 1.21+ defaults to zstd compression, but dpkg-sig (the
    # standard .deb signing tool) only understands control.tar{,.gz,.xz} and
    # cannot sign a zstd package.  Force xz so the resulting .deb can carry a
    # dpkg-sig signature in DEBIAN/_gpgorigin.
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)
    deb_path = INSTALLERS_DIR / f"{deb_name}.deb"
    if deb_path.exists():
        deb_path.unlink()

    _run(["fakeroot", "dpkg-deb", "-Zxz", "--build", str(deb_dir), str(deb_path)])

    print(f"==> Built: {deb_path}")
    return deb_path


def _build_tar_xz(version: str, arch: str, exe_path: Path, platform_name: str) -> Path:
    """Build a portable .tar.xz archive."""
    tar_name = f"vydrill-{version}-{platform_name}-{arch}"
    tar_dir = BUILD_DIR / f"tar-{platform_name}-{arch}"
    if tar_dir.exists():
        shutil.rmtree(tar_dir)

    app_dir = tar_dir / tar_name
    app_dir.mkdir(parents=True)

    # The PyInstaller onedir output is a directory containing the executable and _internal folder
    pyi_output_dir = exe_path.parent
    if pyi_output_dir.is_dir():
        # Copy the entire PyInstaller output directory
        shutil.copytree(pyi_output_dir, app_dir, dirs_exist_ok=True)
    else:
        # onefile mode
        shutil.copy2(exe_path, app_dir / ("vydrill.exe" if platform_name == "windows" else "vydrill"))
        if platform_name != "windows":
            (app_dir / "vydrill").chmod(0o755)

    # Copy icon
    icon_src = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.png"
    if icon_src.exists():
        shutil.copy2(icon_src, app_dir / "vydrill.png")

    # Desktop entry for Linux
    if platform_name == "linux":
        desktop = app_dir / "vydrill.desktop"
        desktop.write_text(APPIMAGE_DESKTOP, encoding="utf-8")

    # README
    readme = app_dir / "README.txt"
    readme.write_text(f"""VyDrill {version} — portable edition
===================================

This folder runs VyDrill without installing anything.

    ./vydrill              # Linux
    vydrill.exe            # Windows
    python vydrill.pyz     # any platform with Python on the PATH

The launcher scripts find their own folder, so they can be started from
anywhere. The interface lives in the `vydrill-ui` folder next to them.

Requirements
------------

This is a self-contained build. No system Python or packages are required.
It includes:
  - Python 3.11+
  - All Python dependencies (yt-dlp, pywebview, etc.)
  - FFmpeg and FFprobe
  - WebKitGTK runtime (Linux) / WebView2 (Windows)
  - A JavaScript engine (QuickJS-NG) and the YouTube challenge solver,
    so the sites that hide their media behind a challenge work even on a
    machine that has no JavaScript runtime installed

On Linux, if the native web view cannot start, the application opens in
your default browser instead.
""", encoding="utf-8")

    # Create tar.xz (use multi-threaded xz for speed on large bundles)
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)
    tar_path = INSTALLERS_DIR / f"{tar_name}.tar.xz"
    if tar_path.exists():
        tar_path.unlink()

    # Use multi-threaded xz compression via environment variable
    tar_env = os.environ.copy()
    tar_env["XZ_DEFAULTS"] = "-T0"
    _run(["tar", "-cJf", str(tar_path), "-C", str(tar_dir), tar_name], env=tar_env)

    # Verify the compressed stream before declaring success.  A build that is
    # interrupted (SIGTERM, power loss) leaves a truncated .xz that still has
    # a plausible file size; shipping it would hand users an archive that
    # cannot be extracted.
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


def _build_msi(version: str, arch: str, exe_path: Path) -> Path:
    """Build a .msi installer for Windows (requires WiX toolset)."""
    if sys.platform != "win32":
        print("Warning: .msi can only be built on Windows. Skipping.")
        return None

    try:
        import uuid
        desktop_guid = str(uuid.uuid4()).upper()
        startmenu_guid = str(uuid.uuid4()).upper()
    except ImportError:
        desktop_guid = "{12345678-1234-1234-1234-123456789012}"
        startmenu_guid = "{12345678-1234-1234-1234-123456789013}"

    msi_name = f"vydrill-{version}-windows-{arch}"
    msi_dir = BUILD_DIR / f"msi-{arch}"
    if msi_dir.exists():
        shutil.rmtree(msi_dir)

    # Copy all files to a staging directory
    app_staging = msi_dir / "VyDrill"
    app_staging.mkdir(parents=True)
    if exe_path.is_dir():
        shutil.copytree(exe_path, app_staging, dirs_exist_ok=True)
    else:
        shutil.copy2(exe_path, app_staging / "vydrill.exe")

    # Remove the bundled GTK icon theme (~176 MB / ~55k files). Target systems
    # already ship their own icon theme (Adwaita, etc.) and GTK falls back to
    # it.  Keeping it would also blow past WiX's practical component limits.
    for icons_dir in (app_staging / "_internal" / "share" / "icons",):
        if icons_dir.exists():
            shutil.rmtree(icons_dir)

    # Remove __pycache__ directories from the staged bundle.
    for pycache in list(app_staging.rglob("__pycache__")):
        if pycache.is_dir():
            shutil.rmtree(pycache, ignore_errors=True)

    # Copy icon
    icon_src = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets" / "icon.ico"
    icon_dst = msi_dir / "vydrill.ico"
    if icon_src.exists():
        shutil.copy2(icon_src, icon_dst)
    else:
        # Create a dummy icon file if missing
        icon_dst.write_bytes(b"")

    # Generate WiX directory tree and components.
    # The PyInstaller onedir bundle has a nested directory structure
    # (vydrill.exe + _internal/...), so each directory needs its own WiX
    # <Directory> element and each file needs an explicit Name attribute.
    # Without this, WiX flattens everything into INSTALLFOLDER and the
    # bundle breaks at runtime.
    directories: dict[str, str] = {}  # rel dir path -> WiX Directory Id
    components: list[str] = []

    # Build the directory tree (parents first).
    dir_paths = sorted(
        {d.relative_to(app_staging).as_posix()
         for d in app_staging.rglob("*") if d.is_dir()},
        key=lambda p: (p.count("/"), p),
    )
    for rel_dir in dir_paths:
        dir_id = "dir_" + rel_dir.replace("/", "_").replace(".", "_").replace("-", "_")
        directories[rel_dir] = dir_id

    # Now the files.
    for file_path in sorted(app_staging.rglob("*")):
        if not file_path.is_file():
            continue
        rel_path = file_path.relative_to(app_staging)
        rel_dir = rel_path.parent.as_posix()
        if rel_dir == ".":
            dir_id = "INSTALLFOLDER"
        else:
            dir_id = directories[rel_dir]
        comp_id = "File_" + rel_path.as_posix().replace("/", "_").replace(".", "_").replace("-", "_")
        components.append(f'''      <Component Id="{comp_id}" Directory="{dir_id}" Guid="{uuid.uuid4()}">
        <File Id="F_{comp_id}" Source="{file_path.as_posix()}" Name="{file_path.name}" KeyPath="yes" />
      </Component>''')

    # Icon component
    components.append(f'''      <Component Id="IconFile" Directory="INSTALLFOLDER" Guid="{uuid.uuid4()}">
        <File Id="F_IconFile" Source="{icon_dst.as_posix()}" Name="vydrill.ico" KeyPath="yes" />
      </Component>''')

    # Render the directory tree as nested WiX <Directory> elements.
    children: dict[str, list[str]] = {}
    for rel_dir in dir_paths:
        parent_rel = "/".join(rel_dir.split("/")[:-1])
        children.setdefault(parent_rel, []).append(rel_dir)

    def render_directory(rel_dir: str, indent: str) -> list[str]:
        """Render one directory and all of its descendants."""
        name = rel_dir.split("/")[-1]
        dir_id = directories[rel_dir]
        lines = [f'{indent}<Directory Id="{dir_id}" Name="{name}">']
        for child in sorted(children.get(rel_dir, [])):
            lines.extend(render_directory(child, indent + "  "))
        lines.append(f"{indent}</Directory>")
        return lines

    dir_fragment_lines: list[str] = []
    for top in sorted(children.get("", [])):
        dir_fragment_lines.extend(render_directory(top, "        "))
    dir_fragment = "\n".join(dir_fragment_lines)

    # Generate WiX XML with directory tree + component group
    wix_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
  <Product Id="*" Name="VyDrill" Language="1033" Version="{version}" Manufacturer="VyDrill Team" UpgradeCode="7f8e9d3a-2b4c-4d5e-8f9a-1b2c3d4e5f6a">
    <Package InstallerVersion="500" Compressed="yes" InstallScope="perMachine" Platform="{'x64' if arch == 'amd64' else 'x86'}" />
    
    <MajorUpgrade DowngradeErrorMessage="A newer version of VyDrill is already installed." />
    <MediaTemplate EmbedCab="yes" />

    <Feature Id="MainApplication" Title="VyDrill" Level="1">
      <ComponentGroupRef Id="ApplicationFiles" />
      <ComponentRef Id="DesktopShortcut" />
      <ComponentRef Id="StartMenuShortcut" />
    </Feature>

    <UIRef Id="WixUI_Minimal" />
    <Property Id="WIXUI_INSTALLDIR" Value="INSTALLFOLDER" />
  </Product>

  <Fragment>
    <Directory Id="TARGETDIR" Name="SourceDir">
      <Directory Id="ProgramFilesFolder">
        <Directory Id="INSTALLFOLDER" Name="VyDrill">
{dir_fragment}
        </Directory>
      </Directory>
      <Directory Id="ProgramMenuFolder">
        <Directory Id="ApplicationProgramsFolder" Name="VyDrill" />
      </Directory>
      <Directory Id="DesktopFolder" Name="Desktop" />
    </Directory>
  </Fragment>

  <Fragment>
    <ComponentGroup Id="ApplicationFiles" Directory="INSTALLFOLDER">
{chr(10).join(components)}
    </ComponentGroup>

    <Component Id="DesktopShortcut" Directory="DesktopFolder" Guid="{desktop_guid}">
      <Shortcut Id="DesktopShortcut" Name="VyDrill" Description="VyDrill — From Stream to Storage" Target="[INSTALLFOLDER]vydrill.exe" WorkingDirectory="INSTALLFOLDER" Icon="vydrill.ico" />
      <RemoveFolder Id="DesktopFolder" On="uninstall" />
      <RegistryValue Root="HKCU" Key="Software\\VyDrill" Name="installed" Type="integer" Value="1" KeyPath="yes" />
    </Component>

    <Component Id="StartMenuShortcut" Directory="ApplicationProgramsFolder" Guid="{startmenu_guid}">
      <Shortcut Id="StartMenuShortcut" Name="VyDrill" Description="VyDrill — From Stream to Storage" Target="[INSTALLFOLDER]vydrill.exe" WorkingDirectory="INSTALLFOLDER" Icon="vydrill.ico" />
      <RemoveFolder Id="ApplicationProgramsFolder" On="uninstall" />
      <RegistryValue Root="HKCU" Key="Software\\VyDrill" Name="installed" Type="integer" Value="1" KeyPath="yes" />
    </Component>
  </Fragment>

  <Icon Id="vydrill.ico" SourceFile="{icon_dst.as_posix()}" />
  <Property Id="ARPPRODUCTICON" Value="vydrill.ico" />
</Wix>
"""

    wix_file = msi_dir / "vydrill.wxs"
    wix_file.write_text(wix_content, encoding="utf-8")

    # Build with candle and light
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)
    msi_path = INSTALLERS_DIR / f"{msi_name}.msi"
    if msi_path.exists():
        msi_path.unlink()

    _run(["candle", "-nologo", "-arch", "x64" if arch == "amd64" else "x86", "-out", str(msi_dir), str(wix_file)])
    _run(["light", "-nologo", "-out", str(msi_path), "-ext", "WixUIExtension", str(msi_dir / "vydrill.wixobj")])

    print(f"==> Built: {msi_path}")
    return msi_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Skip PyInstaller build, use existing output")
    parser.add_argument("--skip-deb", action="store_true", help="Skip .deb build")
    parser.add_argument("--skip-msi", action="store_true", help="Skip .msi build")
    parser.add_argument("--skip-tar", action="store_true", help="Skip .tar.xz build")
    parser.add_argument("--arch", choices=["amd64", "i386", "both"], default="both", help="Target architecture")
    parser.add_argument("--platform", choices=["linux", "windows", "both"], default="both", help="Target platform")
    parser.add_argument("--onefile", action="store_true", help="Build as single executable (PyInstaller --onefile)")
    args = parser.parse_args(argv)

    version = _read_version()
    print(f"Building VyDrill {version} installers")

    # Determine what to build
    arches = ["amd64", "i386"] if args.arch == "both" else [args.arch]
    platforms = ["linux", "windows"] if args.platform == "both" else [args.platform]

    # Skip unsupported combinations
    if sys.platform.startswith("linux") and "windows" in platforms:
        print("Windows builds (MSI) require Windows host. Will prepare files but cannot build .msi on Linux.")
    if sys.platform == "win32" and "linux" in platforms:
        print("Linux builds (.deb) require Linux host. Will prepare files but cannot build .deb on Windows.")

    # Build PyInstaller executables for each architecture
    executables = {}
    for arch in arches:
        print(f"\n{'='*60}")
        print(f"Building for {arch}")
        print(f"{'='*60}")

        if not args.skip_pyinstaller:
            exe = _build_pyinstaller(version, arch, onefile=args.onefile)
        else:
            # Find the existing output.  The directory is scoped by platform
            # so the Linux and Windows bundles never overwrite each other.
            platform_tag = "windows" if sys.platform == "win32" else "linux"
            dist_dir = DIST_DIR / f"installer-{platform_tag}-{arch}"
            if sys.platform == "win32":
                # The Windows bundle may be flat or nested in ``vydrill/``.
                nested = dist_dir / "vydrill" / "vydrill.exe"
                exe = nested if nested.is_file() else dist_dir / "vydrill.exe"
            else:
                exe = dist_dir / "vydrill" / "vydrill"
        executables[arch] = exe

    # Build packages
    for arch in arches:
        exe = executables.get(arch)
        if not exe or not exe.exists():
            print(f"Warning: executable for {arch} not found at {exe}, skipping packages")
            continue

        if "linux" in platforms and not args.skip_deb and sys.platform.startswith("linux"):
            _build_deb(version, arch, exe)
        if "linux" in platforms and not args.skip_tar:
            _build_tar_xz(version, arch, exe, "linux")
        if "windows" in platforms and not args.skip_tar:
            _build_tar_xz(version, arch, exe, "windows")
        if "windows" in platforms and not args.skip_msi and sys.platform == "win32":
            _build_msi(version, arch, exe)

    print("\n" + "="*60)
    print("All done! Installers in:", INSTALLERS_DIR)
    print("="*60)
    for f in sorted(INSTALLERS_DIR.iterdir()):
        if f.is_file():
            print(f"  {f.name} ({f.stat().st_size / 1024 / 1024:.1f} MB)")

    return 0


if __name__ == "__main__":
    os.chdir(REPO_ROOT)
    sys.exit(main())