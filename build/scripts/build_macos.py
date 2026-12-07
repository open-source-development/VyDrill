#!/usr/bin/env python3
"""
Build the VyDrill macOS artifacts: a signed ``.app`` bundle and a ``.dmg``.

The result is a self-contained application bundle: PyInstaller packs the
Python interpreter, every Python dependency, the frontend, and FFmpeg/
FFprobe into ``VyDrill.app/Contents``.  The native web view is provided by
the system's WKWebView (part of macOS itself), so there is no extra runtime
to ship — but the Python runtime and FFmpeg *are* bundled, because the
application must run on a machine with no Homebrew, no Python and no
FFmpeg installed.

Artifacts are written to ``apps/installers/``:

    vydrill-<version>-macos-<arch>.app.tar.xz   (portable archive)
    vydrill-<version>-macos-<arch>.dmg          (disk image)

Signatures
----------

The ``.app`` is signed with ``codesign``.  Signing needs a Developer ID
Application certificate; pass it with ``--sign-identity``.  The ``.dmg`` is
also signed (as a disk image), and both are submitted for notarization
with ``notarytool`` when Apple credentials are supplied.

Usage
-----

    # unsigned build (for local testing)
    build/scripts/build_macos.py --arch arm64

    # signed and notarized build
    build/scripts/build_macos.py \\
        --arch both \\
        --sign-identity "Developer ID Application: VyDrill Team (TEAMID)" \\
        --notary-profile vydrill-notary

    # notarization with an explicit keychain profile created elsewhere:
    xcrun notarytool store-credentials vydrill-notary \\
        --apple-id you@example.com --team-id TEAMID --password APP-SPECIFIC-PASSWORD

The script only runs on macOS — ``hdiutil``, ``codesign`` and ``xcrun``
are macOS tools.  On other hosts it refuses to run and prints what the
macOS host should execute instead.
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundle_audit
import js_runtime_bundle

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLERS_DIR = REPO_ROOT / "apps" / "installers"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build" / "installers"

APP_NAME = "VyDrill"
BUNDLE_IDENTIFIER = "io.vydrill.desktop"

#: The Mach-O magic numbers of a *thin* binary, mapped to the byte order
#: its header is written in.
#:
#: A universal ("fat") binary is a container that carries several thin
#: binaries.  ``codesign`` signs every slice of such a container, so it is
#: signed like any other Mach-O — it does not have to be thinned with
#: ``lipo`` first.  Leaving one unsigned is a reason for the notary service
#: to reject the bundle.
_MACHO_MAGICS = {
    b"\xcf\xfa\xed\xfe": "<",  # MH_MAGIC_64 (little endian, 64-bit)
    b"\xce\xfa\xed\xfe": "<",  # MH_MAGIC (little endian, 32-bit)
    b"\xfe\xed\xfa\xcf": ">",  # MH_MAGIC_64 (big endian, 64-bit)
    b"\xfe\xed\xfa\xce": ">",  # MH_MAGIC (big endian, 32-bit)
}

#: The magic numbers of a *universal* binary, mapped to the byte order of
#: the header and the size of one ``fat_arch`` entry.
_MACHO_FAT_MAGICS = {
    b"\xca\xfe\xba\xbe": (">", 20),  # FAT_MAGIC
    b"\xbe\xba\xfe\xca": ("<", 20),  # FAT_CIGAM
    b"\xca\xfe\xba\xbf": (">", 32),  # FAT_MAGIC_64
    b"\xbf\xba\xfe\xca": ("<", 32),  # FAT_CIGAM_64
}

#: The CPU types the build cares about.
_MACHO_CPU_TYPES = {
    0x01000007: "x86_64",
    0x0100000C: "arm64",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _run(
    command: list[str],
    check: bool = True,
    env: dict | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess:
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=env,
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


def _read_version() -> str:
    pyproject = REPO_ROOT / "pyproject.toml"
    for line in pyproject.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise SystemExit(
            "error: the macOS artifacts can only be built on a macOS host.\n"
            "       Run this script on macOS with:\n"
            "           build/scripts/build_macos.py --arch both\n"
            "       and copy the results back into apps/installers/."
        )


def _host_python_arch() -> str:
    """Return the host Python architecture in the build's naming (amd64/arm64)."""
    import platform

    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64", "x64"):
        return "amd64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    raise SystemExit(
        f"error: unknown host CPU architecture {machine!r}; "
        "the macOS build only supports x86_64 and arm64"
    )


def _target_arch_machine(target_arch: str) -> str:
    """Map the build's arch name to the platform.machine() spelling."""
    return "x86_64" if target_arch == "amd64" else "arm64"


# ---------------------------------------------------------------------------
# PyInstaller spec
# ---------------------------------------------------------------------------

#: The macOS ``.app`` is a BUNDLE with an Info.plist, so the spec differs
#: from the Windows/Linux one: the executable is wrapped in a ``BUNDLE``
#: and the collected files land in ``Contents/Resources``/``Contents/MacOS``.
MACOS_SPEC = '''# -*- mode: python ; coding: utf-8 -*-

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
    strip=False,
    upx=False,
    console=False,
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
    strip=False,
    upx=False,
    upx_exclude=[],
    name='{app_name}',
)

app = BUNDLE(
    coll,
    name='{bundle_name}.app',
    icon={icon},
    bundle_identifier='{bundle_identifier}',
    info_plist={{
        'CFBundleName': '{bundle_name}',
        'CFBundleDisplayName': '{bundle_name}',
        'CFBundleExecutable': '{app_name}',
        'CFBundleIconFile': 'icon.icns',
        'CFBundleShortVersionString': '{version}',
        'CFBundleVersion': '{version}',
        'CFBundlePackageType': 'APPL',
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '11.0',
        'NSHighResolutionCapable': True,
        'LSApplicationCategoryType': 'public.app-category.utilities',
        'NSRequiresAquaSystemAppearance': False,
        'NSAppTransportSecurity': {{
            'NSAllowsArbitraryLoads': False,
            'NSAllowsLocalNetworking': True,
        }},
    }},
)
'''


#: Entitlements for the hardened runtime.  The application opens a
#: loopback HTTP server and spawns FFmpeg, both of which the hardened
#: runtime permits; JIT and unsigned executable memory are enabled because
#: Python's own runtime and the bundled native libraries need them.
ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.allow-jit</key>
  <true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key>
  <true/>
  <key>com.apple.security.cs.disable-library-validation</key>
  <true/>
  <key>com.apple.security.network.client</key>
  <true/>
  <key>com.apple.security.network.server</key>
  <true/>
  <key>com.apple.security.files.user-selected.read-write</key>
  <true/>
</dict>
</plist>
"""


# ---------------------------------------------------------------------------
# Asset preparation
# ---------------------------------------------------------------------------


def _prepare_icon() -> Path | None:
    """Produce an ``.icns`` file from the PNG application icon."""
    assets = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets"
    png = assets / "icon.png"
    if not png.is_file():
        print("==> Warning: no icon.png found; the bundle will have no icon")
        return None

    iconset = BUILD_DIR / "vydrill.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)

    sizes = [
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ]
    for size, name in sizes:
        _run(
            [
                "sips",
                "-z",
                str(size),
                str(size),
                str(png),
                "--out",
                str(iconset / name),
            ]
        )

    icns = BUILD_DIR / "icon.icns"
    if icns.exists():
        icns.unlink()
    _run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)])
    shutil.rmtree(iconset, ignore_errors=True)
    return icns


def _prune_windows_only_webview_libs(app: Path) -> None:
    """Remove the Windows/Android-only pywebview payload from a macOS bundle.

    PyInstaller's ``hook-webview.py`` copies the whole ``webview/lib`` folder
    into the bundle: the two WebView2 managed assemblies, the WebView2 loader
    for all three Windows runtimes (arm64, x64, x86) and the Android jar.
    None of it is reachable on macOS — the Cocoa backend never asks for
    ``interop_dll_path()`` or ``android_jar_path()``, which are used only by
    the EdgeChromium and MSHTML backends (Windows) and by Android.

    Leaving the folder in place is not harmless.  Every one of those files is
    a 64-bit or 32-bit Windows PE file, so a macOS bundle ends up carrying
    foreign binaries: dead weight, and a failure of the platform-purity
    audit that guards the build.

    Only ``webview/lib`` is removed.  ``webview/js`` holds the polyfills the
    Cocoa backend loads at runtime and has to stay.
    """
    candidates = [
        app / "Contents" / "Resources" / "webview" / "lib",
        app / "Contents" / "Frameworks" / "webview" / "lib",
    ]

    removed = 0
    for lib_dir in candidates:
        # PyInstaller cross-links the collected folders between
        # ``Contents/Resources`` and ``Contents/Frameworks``: one side holds
        # the real files, the other side a symlink to them.  Both have to
        # go — removing only the real folder would leave a dangling symlink
        # behind, and the payload would still be half in the bundle.
        if lib_dir.is_symlink():
            lib_dir.unlink()
            continue
        if not lib_dir.is_dir():
            continue
        files = sum(1 for path in lib_dir.rglob("*") if path.is_file())
        shutil.rmtree(lib_dir, ignore_errors=True)
        if not lib_dir.exists():
            removed += files

    if removed:
        print(
            f"==> Removed the Windows/Android-only pywebview payload "
            f"({removed} files) from the macOS bundle"
        )


def _ffmpeg_platform_key(target_arch: str) -> str:
    """The ``static_ffmpeg`` runtime folder for this architecture."""
    return "darwin_arm64" if target_arch == "arm64" else "darwin"


def _js_platform_key(_target_arch: str) -> str:
    """The ``js_runtime_bundle`` platform key for this architecture.

    The JavaScript runtime is keyed by platform and architecture, and both
    macOS architectures live under the ``darwin`` platform.  (The FFmpeg
    key is different: ``static_ffmpeg`` itself uses ``darwin_arm64`` for
    Apple Silicon, but that key has nothing to do with the runtime cache
    of the JavaScript engine.)  The architecture is therefore accepted and
    ignored — the caller passes it so that the mapping stays symmetrical
    with :func:`_ffmpeg_platform_key`.
    """
    return "darwin"


def _pyinstaller_target_arch(target_arch: str) -> str:
    """The architecture spelling PyInstaller expects on macOS.

    PyInstaller accepts only ``x86_64``, ``arm64`` and ``universal2``; it
    rejects everything else with ``Unsupported target arch``.  The rest of
    the build calls the Intel architecture ``amd64``, so the two spellings
    are translated here — once, in one place.
    """
    return {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64"}.get(
        target_arch, target_arch
    )


def _ffmpeg_cache_key(platform_key: str) -> str:
    return platform_key


def _macho_architectures(path: Path) -> set[str]:
    """Return every CPU architecture a Mach-O file carries.

    A thin binary carries exactly one; a universal binary carries several
    and runs on every one of them, so it is never a defect.

    The header is read directly instead of shelling out to ``file``, because
    the build has to know the architecture of the FFmpeg binaries it is
    about to bundle — and ``file`` is not installed everywhere.
    """
    try:
        with path.open("rb") as handle:
            magic = handle.read(4)
            if len(magic) < 4:
                return set()

            endian = _MACHO_MAGICS.get(magic)
            if endian is not None:
                raw = handle.read(4)
                if len(raw) < 4:
                    return set()
                cpu = struct.unpack(f"{endian}I", raw)[0]
                arch = _MACHO_CPU_TYPES.get(cpu)
                return {arch} if arch else set()

            fat = _MACHO_FAT_MAGICS.get(magic)
            if fat is None:
                return set()
            fat_endian, entry_size = fat

            raw = handle.read(4)
            if len(raw) < 4:
                return set()
            count = struct.unpack(f"{fat_endian}I", raw)[0]

            found: set[str] = set()
            for _ in range(count):
                entry = handle.read(entry_size)
                if len(entry) < 4:
                    break
                cpu = struct.unpack_from(f"{fat_endian}i", entry, 0)[0]
                arch = _MACHO_CPU_TYPES.get(cpu)
                if arch:
                    found.add(arch)
            return found
    except OSError:
        return set()


def _macho_cpu_type(path: Path) -> str | None:
    """Return the CPU type of a Mach-O binary (``x86_64``/``arm64``).

    A universal binary has no single CPU type and returns ``None`` — use
    :func:`_macho_architectures` to ask about those.
    """
    found = _macho_architectures(path)
    if len(found) == 1:
        return next(iter(found))
    return None


def _ffmpeg_matches_target(directory: Path, target_arch: str) -> bool:
    """True when the FFmpeg in *directory* can run on the target CPU."""
    wanted = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64"}.get(
        target_arch, target_arch
    )
    for name in ("ffmpeg", "ffprobe"):
        binary = directory / name
        if not binary.is_file():
            continue
        # A universal FFmpeg carries both slices and runs everywhere, so it
        # is accepted for every target.
        if wanted not in _macho_architectures(binary):
            return False
    return True


def _get_ffmpeg_source_dir(platform_key: str, target_arch: str) -> Path | None:
    """Find the folder holding ffmpeg/ffprobe for the platform.

    Every candidate is checked against the target architecture.  That
    matters for the fallback: ``static_ffmpeg`` resolves its folder from
    the *host* CPU, so an Intel Mac building the Apple Silicon bundle
    would otherwise hand over x86_64 binaries that cannot run there.
    """
    env_dir = os.environ.get("VYDRILL_FFMPEG_DIR")
    if env_dir:
        path = Path(env_dir)
        if path.is_dir() and _ffmpeg_matches_target(path, target_arch):
            return path
        if path.is_dir():
            print(
                f"==> Warning: {path} does not hold {target_arch} FFmpeg; ignoring it",
                file=sys.stderr,
            )

    cache_dir = REPO_ROOT / "build" / "runtime-cache" / _ffmpeg_cache_key(platform_key)
    if cache_dir.is_dir() and _ffmpeg_matches_target(cache_dir, target_arch):
        return cache_dir

    try:
        from static_ffmpeg import run as static_run

        platform_dir = Path(static_run.get_platform_dir())
        if platform_dir.exists() and _ffmpeg_matches_target(
            platform_dir, target_arch
        ):
            return platform_dir
    except Exception:
        pass

    return None


def _prepare_ffmpeg_cache(platform_key: str) -> Path | None:
    """Download ffmpeg/ffprobe for the platform when they are not cached."""
    cache_dir = REPO_ROOT / "build" / "runtime-cache" / _ffmpeg_cache_key(platform_key)
    if cache_dir.is_dir() and (cache_dir / "ffmpeg").is_file():
        return cache_dir

    cache_dir.mkdir(parents=True, exist_ok=True)

    try:
        from static_ffmpeg.run import PLATFORM_ZIP_FILES
    except ImportError:
        print("==> Warning: static-ffmpeg is not installed; skipping FFmpeg")
        return None

    url = PLATFORM_ZIP_FILES.get(platform_key)
    if not url:
        print(f"==> Warning: no FFmpeg download URL for {platform_key}")
        return None

    import urllib.request
    import zipfile

    zip_path = cache_dir / f"{platform_key}.zip"
    if not zip_path.exists():
        print(f"==> Downloading {platform_key} ffmpeg from {url}")
        try:
            urllib.request.urlretrieve(url, zip_path)
        except Exception as exc:
            print(f"==> Download failed: {exc}", file=sys.stderr)
            return None

    with zipfile.ZipFile(zip_path, "r") as archive:
        archive.extractall(cache_dir)

    nested = cache_dir / platform_key
    if nested.is_dir():
        for item in nested.iterdir():
            if item.is_file():
                shutil.move(str(item), str(cache_dir / item.name))
        shutil.rmtree(nested, ignore_errors=True)

    if (cache_dir / "ffmpeg").is_file() and (cache_dir / "ffprobe").is_file():
        return cache_dir

    print(f"==> Warning: FFmpeg cache incomplete for {platform_key}", file=sys.stderr)
    return None


def _collect_datas_and_binaries(target_arch: str) -> tuple[list, list]:
    """Collect the data files and binaries that go into the bundle."""
    datas: list[tuple[str, str]] = []
    binaries: list[tuple[str, str]] = []

    static_dir = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"
    if static_dir.is_dir():
        datas.append((str(static_dir), "vydrill_desktop/static"))

    assets_dir = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets"
    if assets_dir.is_dir():
        datas.append((str(assets_dir), "vydrill_desktop/assets"))

    engine_dir = REPO_ROOT / "backend" / "vydrill_engine"
    if engine_dir.is_dir():
        datas.append((str(engine_dir), "vydrill_engine"))

    # FFmpeg/FFprobe live next to the static_ffmpeg package so that
    # BinaryManager finds them through static_ffmpeg's own lookup.
    platform_key = _ffmpeg_platform_key(target_arch)
    source_dir = _get_ffmpeg_source_dir(platform_key, target_arch) or (
        _prepare_ffmpeg_cache(platform_key)
    )
    if source_dir and (source_dir / "ffmpeg").is_file():
        staging = BUILD_DIR / f"ffmpeg-{platform_key}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for name in ("ffmpeg", "ffprobe"):
            if (source_dir / name).is_file():
                shutil.copy2(source_dir / name, staging / name)
                (staging / name).chmod(0o755)
        datas.append((str(staging), f"static_ffmpeg/bin/{platform_key}"))
        print(f"==> Bundling ffmpeg/ffprobe for {platform_key} from {source_dir}")
    else:
        print(
            f"==> Warning: could not locate ffmpeg binaries for {platform_key}",
            file=sys.stderr,
        )

    return datas, binaries


def _collect_hiddenimports() -> list[str]:
    """Hidden imports — the same set the other platforms use."""
    return [
        "yt_dlp",
        "yt_dlp.extractor",
        "yt_dlp.postprocessor",
        "yt_dlp_ejs",
        "pywebview",
        "webview",
        "webview.platforms",
        "static_ffmpeg",
        "static_ffmpeg.run",
        "static_ffmpeg._add_paths",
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
        "vydrill_desktop",
        "vydrill_desktop.app",
        "vydrill_desktop.assets",
        "vydrill_desktop.bridge",
        "vydrill_desktop.single_instance",
        "vydrill_desktop.window",
        "websockets",
        "requests",
        "urllib3",
        "mutagen",
        "certifi",
        "secretstorage",
        "curl_cffi",
    ]


def _collect_excludes() -> list[str]:
    """Modules to leave out of the bundle."""
    excludes = [
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "tkinter",
        "test",
        "unittest",
        "pydoc_data",
        "lib2to3",
        "pip",
    ]
    try:
        import importlib.util

        if importlib.util.find_spec("setuptools") is None:
            excludes.extend(["distutils", "setuptools"])
    except ImportError:
        pass
    return excludes


# ---------------------------------------------------------------------------
# Bundle build
# ---------------------------------------------------------------------------


def _build_bundle(version: str, target_arch: str, sign_identity: str | None) -> Path:
    """Run PyInstaller and return the path to the built ``.app``."""
    # The bundle has to run on the target CPU *as a whole*: the bootloader,
    # the Python runtime and every extension module come from the interpreter
    # that runs PyInstaller.  PyInstaller only converts the bootloader to
    # ``target_arch``; it cannot cross-compile the collected Python code.
    # Building an arm64 bundle with an x86_64 interpreter therefore produces
    # a bundle whose Python half cannot be loaded — a defect that only shows
    # up at the very end of the build (or on the user's machine), so the
    # build refuses to start instead.
    host_arch = _host_python_arch()
    if host_arch != target_arch:
        raise SystemExit(
            f"error: cannot build the macOS {target_arch} bundle on a "
            f"{host_arch} host.\n"
            "       The Python interpreter that runs PyInstaller supplies the\n"
            "       Python runtime and every extension module, so they all carry\n"
            "       the host architecture.  Use a matching interpreter:\n"
            f"           {target_arch}:  run this script with an {target_arch} Python\n"
            "       (on Apple Silicon the system Python is arm64; on an Intel Mac\n"
            "        an arm64 interpreter has to be installed separately)."
        )

    # The executable inside the bundle keeps the lower-case name, so it
    # matches ``vydrill`` on Linux and ``vydrill.exe`` on Windows.  The
    # bundle itself carries the product name, exactly like the Windows
    # install folder and the Linux package.
    app_name = "vydrill"
    bundle_name = APP_NAME
    entry_point = REPO_ROOT / "build" / "scripts" / "entry_point.py"
    hooks_dir = REPO_ROOT / "build" / "scripts" / "hooks"
    runtime_hooks = [str(REPO_ROOT / "build" / "scripts" / "qt_blocker_hook.py")]

    icns = _prepare_icon()
    entitlements = BUILD_DIR / "vydrill.entitlements"
    entitlements.parent.mkdir(parents=True, exist_ok=True)
    entitlements.write_text(ENTITLEMENTS, encoding="utf-8")

    datas, binaries = _collect_datas_and_binaries(target_arch)

    # The challenge solver has to be in the build environment.  The installers
    # ship it, and without it YouTube answers with a ladder of still images
    # instead of the video.
    js_runtime_bundle.assert_challenge_solver()

    build_dir = BUILD_DIR / f"pyinstaller-macos-{target_arch}"
    dist_dir = DIST_DIR / f"installer-macos-{target_arch}"
    for path in (build_dir, dist_dir):
        if path.exists():
            shutil.rmtree(path)
    build_dir.mkdir(parents=True)
    dist_dir.mkdir(parents=True)

    spec_content = MACOS_SPEC.format(
        entry_point=entry_point.as_posix(),
        pathex=[
            str(REPO_ROOT),
            str(REPO_ROOT / "backend"),
            str(REPO_ROOT / "apps" / "desktop" / "shell"),
        ],
        binaries=binaries,
        datas=datas,
        hiddenimports=_collect_hiddenimports(),
        excludes=_collect_excludes(),
        app_name=app_name,
        bundle_name=bundle_name,
        bundle_identifier=BUNDLE_IDENTIFIER,
        version=version,
        target_arch=(
            f"'{_pyinstaller_target_arch(target_arch)}'"
            if target_arch
            else "None"
        ),
        codesign_identity=f"'{sign_identity}'" if sign_identity else "None",
        entitlements_file=f"'{entitlements.as_posix()}'" if sign_identity else "None",
        icon=f"'{icns.as_posix()}'" if icns else "None",
        runtime_hooks=runtime_hooks,
    )
    spec_content = spec_content.replace(
        "hookspath=[]", f"hookspath=[{hooks_dir.as_posix()!r}]"
    )
    spec_file = build_dir / f"{app_name}.spec"
    spec_file.write_text(spec_content, encoding="utf-8")

    _run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(build_dir),
            str(spec_file),
        ]
    )

    app = dist_dir / f"{bundle_name}.app"
    if not app.is_dir():
        raise SystemExit(f"error: PyInstaller did not produce {app}")

    # The PyInstaller bundle does not include the icon in the resources
    # folder when the BUNDLE() icon argument is used on some versions.
    if icns:
        resources = app / "Contents" / "Resources"
        resources.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icns, resources / "icon.icns")

    # Bundle the JavaScript runtime next to the executable, where the engine
    # looks for it.  yt-dlp needs a JavaScript engine to solve the challenge
    # pages that hide YouTube's media, and the application has to work on a
    # machine that has no JavaScript runtime installed.
    js_runtime_bundle.stage(
        app / "Contents" / "MacOS",
        _js_platform_key(target_arch),
        target_arch,
        REPO_ROOT / "build" / "runtime-cache" / "js",
    )

    # The bundle must not carry a binary the target cannot load: no Windows
    # PE file, no Linux ELF file, and no Mach-O of the wrong CPU type.  The
    # same gate guards the Linux and the Windows bundles.
    #
    # The pywebview payload has to go first: ``hook-webview.py`` copies the
    # Windows WebView2 assemblies and loaders into every bundle, and they
    # would make the audit below fail the build.
    _prune_windows_only_webview_libs(app)
    bundle_audit.assert_platform_purity(app, "macos", arch=target_arch)

    return app


# ---------------------------------------------------------------------------
# Signing and notarization
# ---------------------------------------------------------------------------


def _is_macho(path: Path) -> bool:
    """True when *path* is a Mach-O binary (thin or universal)."""
    try:
        with path.open("rb") as handle:
            magic = handle.read(4)
    except OSError:
        return False
    return magic in _MACHO_MAGICS or magic in _MACHO_FAT_MAGICS


def _sign_app(app: Path, sign_identity: str | None, entitlements: Path | None) -> None:
    """Sign the bundle with the hardened runtime."""
    if not sign_identity:
        print("==> No signing identity given; the bundle stays unsigned")
        return

    print(f"==> Signing {app.name} with '{sign_identity}'")
    sign_options = [
        "--force",
        "--sign",
        sign_identity,
        "--options",
        "runtime",
        "--timestamp",
    ]
    entitlement_args = ["--entitlements", str(entitlements)] if entitlements else []

    # Sign every Mach-O binary in the bundle, wherever it lives.
    #
    # ``codesign --deep`` only descends into the places macOS considers
    # code locations (``Contents/MacOS`` and ``Contents/Frameworks``).  The
    # bundled FFmpeg and FFprobe live in ``Contents/Resources`` and the
    # JavaScript runtime in ``Contents/MacOS/jsruntime`` — neither is
    # signed by the deep pass, and an unsigned nested executable is a
    # reason for Apple's notary service to reject the bundle.  So every
    # binary is signed explicitly first, and the outer bundle is sealed
    # afterwards.
    signed = 0
    for binary in sorted(app.rglob("*")):
        if not binary.is_file() or binary.is_symlink():
            continue
        if not _is_macho(binary):
            continue
        _run(["codesign", *sign_options, *entitlement_args, str(binary)])
        signed += 1
    print(f"==> Signed {signed} nested binary/binaries")

    # Nested code bundles (``.framework`` and ``.dylib``) are signed as
    # bundles in their own right.
    for nested in sorted(app.rglob("*.framework")) + sorted(app.rglob("*.dylib")):
        _run(["codesign", *sign_options, str(nested)])

    # The outer bundle is signed *without* ``--deep``.
    #
    # ``--deep`` re-signs the nested code it finds, which would silently
    # replace the signatures (and the entitlements) that were just applied
    # to the individual binaries — and it does not reach the binaries in
    # ``Contents/Resources`` anyway.  Signing the nested code first and
    # sealing the bundle afterwards is what Apple recommends, and it is
    # also the workaround PyInstaller documents for code that lives
    # outside the standard code locations.
    _run(["codesign", *sign_options, *entitlement_args, str(app)])

    # The verification keeps ``--deep``: it is the only way to notice a
    # nested binary that is still unsigned.
    _run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)])

    # The hardened runtime blocks unsigned executable memory, so the main
    # executable has to keep the JIT entitlement.  A bundle that lost it
    # starts and then dies with a SIGBUS, which is a miserable thing to
    # debug on a build machine — so it is checked right here.
    _verify_entitlements(app / "Contents" / "MacOS" / "vydrill", entitlements)


def _verify_entitlements(binary: Path, entitlements: Path | None) -> None:
    """Make sure *binary* still carries the entitlements it needs."""
    if entitlements is None:
        return

    expected = [
        line.strip().rstrip(",")
        for line in entitlements.read_text(encoding="utf-8").splitlines()
        if "<key>" in line
    ]
    if not expected:
        return

    result = _run(
        ["codesign", "--display", "--entitlements", "-", str(binary)],
        check=False,
        capture=True,
    )
    if result.returncode != 0:
        raise SystemExit(
            f"error: could not read the entitlements of {binary}; "
            "the bundle would not run with the hardened runtime"
        )

    output = result.stdout or ""
    missing = [key for key in expected if key not in output]
    if missing:
        raise SystemExit(
            "error: the signed executable is missing the entitlements "
            f"{', '.join(missing)};\n"
            "       the hardened runtime would refuse to start the app"
        )
    print(f"==> The executable keeps {len(expected)} entitlement(s)")


def _notarize(
    target: Path,
    notary_profile: str | None,
    apple_id: str | None,
    team_id: str | None,
    password: str | None,
) -> None:
    """Submit *target* to Apple's notary service and staple the ticket.

    Both deliverables have to be notarized: the ``.app`` (which ships
    inside the portable ``.app.tar.xz``) and the ``.dmg`` (which is what
    users actually download).  Gatekeeper evaluates the *outermost* artefact
    it is given, so an un-notarized ``.dmg`` is rejected even when the
    ``.app`` inside it carries a valid signature and ticket.

    A ``.app`` has to be zipped with ``ditto`` before it can be submitted;
    a ``.dmg`` is submitted as it is.

    The order is *sign → notarize → staple*.  Stapling does not invalidate
    a signature (Apple's own ``stapler(1)`` says so), but signing does
    invalidate a stapled ticket — so nothing may be signed after this
    function has run.
    """
    if not notary_profile and not (apple_id and team_id and password):
        print("==> No notarization credentials given; skipping")
        return

    zip_path: Path | None = None
    submit_target = target
    if target.suffix == ".app":
        zip_path = BUILD_DIR / f"{target.stem}-notarize.zip"
        if zip_path.exists():
            zip_path.unlink()
        _run(["ditto", "-c", "-k", "--keepParent", str(target), str(zip_path)])
        submit_target = zip_path

    if notary_profile:
        submit = [
            "xcrun",
            "notarytool",
            "submit",
            str(submit_target),
            "--keychain-profile",
            notary_profile,
            "--wait",
        ]
    else:
        submit = [
            "xcrun",
            "notarytool",
            "submit",
            str(submit_target),
            "--apple-id",
            apple_id or "",
            "--team-id",
            team_id or "",
            "--password",
            password or "",
            "--wait",
        ]

    print(f"==> Notarizing {target.name}")
    result = _run(submit, check=False, capture=True)
    output = (result.stdout or "") + (result.stderr or "")

    # ``notarytool`` reports the verdict in its output, and the exit code
    # alone is not a reliable signal on every version.  A build that ships
    # a rejected artefact is worse than a build that stops, so both the
    # exit code and the reported status have to say "Accepted".
    if result.returncode != 0 or "status: Invalid" in output:
        raise SystemExit(
            f"error: notarization of {target.name} failed (code {result.returncode}).\n"
            "       The notary service logs the reason; check it with:\n"
            "           xcrun notarytool log <submission-id> <bundle-id>\n"
        )
    if "status: Accepted" not in output:
        raise SystemExit(
            f"error: the notary service did not report 'Accepted' for {target.name}.\n"
            "       Its output was:\n"
            f"{output.strip()}\n"
            "       The build stops here rather than shipping an artefact\n"
            "       that Gatekeeper would reject."
        )

    _run(["xcrun", "stapler", "staple", str(target)])
    _run(["xcrun", "stapler", "validate", str(target)])

    # Stapling must not break the signature that was verified before the
    # notarization request.  It does not — Apple documents that the two are
    # independent — but the check is cheap and a broken signature would be
    # invisible until the user tried to open the app.
    if target.suffix == ".app":
        _run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(target)])

    if zip_path is not None:
        zip_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Disk image
# ---------------------------------------------------------------------------


def _build_dmg(
    version: str,
    target_arch: str,
    app: Path,
    sign_identity: str | None,
) -> Path:
    """Package the ``.app`` into a compressed disk image."""
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)
    dmg_path = INSTALLERS_DIR / f"vydrill-{version}-macos-{target_arch}.dmg"
    if dmg_path.exists():
        dmg_path.unlink()

    staging = BUILD_DIR / f"dmg-macos-{target_arch}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    # The Applications symlink is what makes the disk image drag-and-drop
    # installable.
    shutil.copytree(app, staging / app.name, symlinks=True)
    (staging / "Applications").symlink_to("/Applications")

    _run(
        [
            "hdiutil",
            "create",
            "-volname",
            f"VyDrill {version}",
            "-srcfolder",
            str(staging),
            "-ov",
            "-format",
            "UDZO",
            str(dmg_path),
        ]
    )

    if sign_identity:
        _run(
            [
                "codesign",
                "--force",
                "--sign",
                sign_identity,
                "--timestamp",
                str(dmg_path),
            ]
        )
        _run(["codesign", "--verify", "--strict", "--verbose=2", str(dmg_path)])

    shutil.rmtree(staging, ignore_errors=True)
    print(f"==> Built: {dmg_path}")
    return dmg_path


def _build_tar_xz(version: str, target_arch: str, app: Path) -> Path:
    """Package the ``.app`` into a portable ``.tar.xz`` archive."""
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)
    tar_dir = BUILD_DIR / f"tar-macos-{target_arch}"
    if tar_dir.exists():
        shutil.rmtree(tar_dir)
    tar_dir.mkdir(parents=True)

    archive_name = f"vydrill-{version}-macos-{target_arch}"
    shutil.copytree(app, tar_dir / archive_name / app.name, symlinks=True)

    tar_path = INSTALLERS_DIR / f"{archive_name}.tar.xz"
    if tar_path.exists():
        tar_path.unlink()
    _run(
        [
            "tar",
            "-cJf",
            str(tar_path),
            "-C",
            str(tar_dir),
            archive_name,
        ]
    )
    print(f"==> Built: {tar_path}")
    return tar_path


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--arch",
        choices=["amd64", "arm64", "both"],
        default="both",
        help="Target architecture",
    )
    parser.add_argument(
        "--sign-identity",
        help='Developer ID Application identity, e.g. "Developer ID Application: ..."',
    )
    parser.add_argument(
        "--notary-profile",
        help="notarytool keychain profile name for notarization",
    )
    parser.add_argument(
        "--apple-id",
        help="Apple ID used for notarization (without a keychain profile)",
    )
    parser.add_argument("--team-id", help="Apple team ID used for notarization")
    parser.add_argument(
        "--password",
        help="App-specific password used for notarization",
    )
    parser.add_argument(
        "--skip-dmg", action="store_true", help="Do not build the disk image"
    )
    parser.add_argument(
        "--skip-tar", action="store_true", help="Do not build the portable archive"
    )
    args = parser.parse_args(argv)

    _require_macos()

    version = _read_version()
    print(f"Building VyDrill {version} macOS artifacts")

    arches = ["amd64", "arm64"] if args.arch == "both" else [args.arch]
    entitlements = BUILD_DIR / "vydrill.entitlements"
    entitlements.parent.mkdir(parents=True, exist_ok=True)
    entitlements.write_text(ENTITLEMENTS, encoding="utf-8")

    # The artefacts are written here. The folder is created up front so that
    # the summary at the end of the run can list it even when every artefact
    # was skipped.
    INSTALLERS_DIR.mkdir(parents=True, exist_ok=True)

    for arch in arches:
        print(f"\n{'=' * 60}")
        print(f"Building macOS {arch}")
        print("=" * 60)

        app = _build_bundle(version, arch, args.sign_identity)
        _sign_app(app, args.sign_identity, entitlements)

        # The app is notarized first, so the portable archive and the disk
        # image both carry an app with a stapled ticket.
        _notarize(
            app,
            args.notary_profile,
            args.apple_id,
            args.team_id,
            args.password,
        )

        if not args.skip_tar:
            _build_tar_xz(version, arch, app)
        if not args.skip_dmg:
            dmg = _build_dmg(version, arch, app, args.sign_identity)
            # The disk image is the artefact users download, so it needs a
            # ticket of its own — Gatekeeper looks at the outermost file.
            _notarize(
                dmg,
                args.notary_profile,
                args.apple_id,
                args.team_id,
                args.password,
            )

    print("\n" + "=" * 60)
    print("All done! Installers in:", INSTALLERS_DIR)
    print("=" * 60)
    for path in sorted(INSTALLERS_DIR.iterdir()):
        if path.is_file() and "macos" in path.name:
            print(f"  {path.name} ({path.stat().st_size / 1024 / 1024:.1f} MB)")

    return 0


if __name__ == "__main__":
    os.chdir(REPO_ROOT)
    sys.exit(main())
