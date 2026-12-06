#!/usr/bin/env python3
"""The JavaScript runtime that ships inside the installers.

yt-dlp needs a JavaScript engine to solve the challenge pages that YouTube
and other sites put in front of their media.  The installers have to work on
a machine that has no JavaScript engine installed, so VyDrill ships one.

The engine is **QuickJS-NG**.  It is a couple of megabytes, it is statically
linked on Linux, and it is the engine yt-dlp itself recommends for its
solver scripts.  Deno would work as well, but it is an order of magnitude
larger and publishes no 32-bit builds at all, which would leave both i386
installers without a runtime.

The runtime is staged into the bundle as ``jsruntime/qjs`` next to the
application executable, where the engine finds it without any configuration.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

#: The QuickJS-NG release the installers bundle.
QUICKJS_NG_VERSION = "0.18.0"

#: Where the release assets are published.
RELEASE_URL = (
    "https://github.com/quickjs-ng/quickjs/releases/download/"
    f"v{QUICKJS_NG_VERSION}"
)

#: The asset published for each (platform, architecture) pair.
#:
#: The platform keys match the ones the rest of the build uses: ``linux``,
#: ``linux-i386``, ``win32`` and ``darwin``/``darwin_arm64``.
PLATFORM_ASSETS: dict[tuple[str, str], str] = {
    ("linux", "amd64"): "qjs-linux-x86_64",
    ("linux", "i386"): "qjs-linux-x86",
    ("linux-i386", "amd64"): "qjs-linux-x86_64",
    ("linux-i386", "i386"): "qjs-linux-x86",
    ("win32", "amd64"): "qjs-windows-x86_64.exe",
    ("win32", "i386"): "qjs-windows-x86.exe",
    ("darwin", "amd64"): "qjs-darwin-x86_64",
    ("darwin", "arm64"): "qjs-darwin-arm64",
    ("darwin_arm64", "amd64"): "qjs-darwin-x86_64",
    ("darwin_arm64", "arm64"): "qjs-darwin-arm64",
}

#: The name the runtime is staged under inside the bundle.
STAGED_NAME = "qjs"

#: The folder the runtime is staged in, relative to the bundle root.
STAGED_DIR = "jsruntime"

#: How often a download is retried before the build gives up.
DOWNLOAD_ATTEMPTS = 3


def asset_name(platform_key: str, target_arch: str) -> str | None:
    """Return the release asset for a platform and architecture."""
    return PLATFORM_ASSETS.get((platform_key, target_arch))


def cache_key(platform_key: str, target_arch: str) -> str:
    """Return the name of the build-time cache folder for a target."""
    arch = "i386" if target_arch == "i386" else (target_arch or "amd64")
    return f"{platform_key}-{arch}"


def _download(url: str, destination: Path) -> None:
    """Download a URL to a path, retrying a few times."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        temporary = destination.with_suffix(destination.suffix + ".part")
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "vydrill-build"}
            )
            with urllib.request.urlopen(request, timeout=180) as response:
                temporary.write_bytes(response.read())
            temporary.replace(destination)
            return
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc
            temporary.unlink(missing_ok=True)
            print(
                f"==> download attempt {attempt}/{DOWNLOAD_ATTEMPTS} failed: {exc}",
                file=sys.stderr,
            )
    raise SystemExit(f"error: could not download {url}: {last_error}")


def prepare(
    platform_key: str,
    target_arch: str,
    cache_root: Path,
) -> Path | None:
    """Return the cached JavaScript runtime for a target, downloading it once.

    ``None`` when the platform and architecture have no published build.
    """
    name = asset_name(platform_key, target_arch)
    if name is None:
        return None

    folder = cache_root / cache_key(platform_key, target_arch)
    target = folder / name
    if target.is_file() and target.stat().st_size > 0:
        return target

    print(f"==> Downloading QuickJS-NG {QUICKJS_NG_VERSION} for {platform_key}/{target_arch}")
    _download(f"{RELEASE_URL}/{name}", target)
    target.chmod(0o755)
    return target


def describe_architecture(path: Path) -> str:
    """Return the architecture of a binary, read from its own header.

    ``file`` is not always installed, and its wording differs between
    versions, so the header is parsed directly instead.
    """
    with path.open("rb") as handle:
        header = handle.read(4096)

    if header[:4] == b"\x7fELF":
        bits = {1: 32, 2: 64}.get(header[4])
        machine = struct.unpack_from("<H", header, 18)[0]
        names = {3: "i386", 62: "x86_64", 183: "aarch64"}
        return f"ELF {bits or '?'}-bit {names.get(machine, f'machine-{machine}')}"

    if header[:2] == b"MZ":
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        if offset + 6 <= len(header) and header[offset : offset + 4] == b"PE\x00\x00":
            machine = struct.unpack_from("<H", header, offset + 4)[0]
            names = {0x014C: "i386", 0x8664: "x86_64", 0xAA64: "aarch64"}
            bits = 32 if machine == 0x014C else 64
            return f"PE{bits} {names.get(machine, f'machine-{machine:#x}')}"
        return "PE"

    if header[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        cpu = struct.unpack_from("<I", header, 4)[0]
        names = {0x01000007: "x86_64", 0x0100000C: "arm64"}
        return f"Mach-O {names.get(cpu, f'cpu-{cpu:#x}')}"

    return "unknown"


def assert_architecture(path: Path, target_arch: str) -> None:
    """Fail the build when a runtime does not match the target architecture."""
    actual = describe_architecture(path)
    wanted = {
        "amd64": "x86_64",
        "i386": "i386",
        "arm64": "arm64",
    }.get(target_arch, target_arch)
    if wanted and wanted not in actual:
        raise SystemExit(
            f"error: the JavaScript runtime does not match the target architecture\n"
            f"  file:     {path}\n"
            f"  expected: {wanted}\n"
            f"  actual:   {actual}"
        )


def stage(
    bundle_dir: Path,
    platform_key: str,
    target_arch: str,
    cache_root: Path,
) -> Path | None:
    """Copy the JavaScript runtime into a bundle.

    The runtime is placed in ``jsruntime/qjs`` next to the application
    executable rather than inside ``_internal``: it has to keep its
    executable bit, and the engine looks for it beside the executable.
    """
    source = prepare(platform_key, target_arch, cache_root)
    if source is None:
        print(
            f"==> Warning: no JavaScript runtime is published for "
            f"{platform_key}/{target_arch}",
            file=sys.stderr,
        )
        return None

    assert_architecture(source, target_arch)

    is_windows = platform_key.startswith("win")
    staged_name = f"{STAGED_NAME}.exe" if is_windows else STAGED_NAME
    target_dir = bundle_dir / STAGED_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / staged_name
    shutil.copy2(source, target)
    # PyInstaller's copy helpers do not preserve the executable bit.
    target.chmod(0o755)

    size = target.stat().st_size / 1024 / 1024
    print(
        f"==> Bundled the JavaScript runtime for {platform_key}/{target_arch} "
        f"({size:.1f} MB) at {target}"
    )
    return target


def challenge_solver_assets() -> list[Path]:
    """Return the challenge-solver scripts of the running interpreter."""
    try:
        import yt_dlp_ejs
    except ImportError:
        return []
    root = Path(yt_dlp_ejs.__file__).resolve().parent
    return sorted(root.rglob("*.js"))


def assert_challenge_solver() -> None:
    """Fail the build when the challenge solver is not installed.

    ``yt-dlp-ejs`` carries the JavaScript that solves YouTube's challenge.
    Without it the site answers with a ladder of still images instead of the
    video, and the installer would ship a feature that cannot work.
    """
    assets = challenge_solver_assets()
    if not assets:
        raise SystemExit(
            "error: the build environment is missing the yt-dlp-ejs challenge solver.\n"
            '  install it with: python -m pip install "yt-dlp-ejs>=0.8.0"\n'
            "  the installers must ship it: without it YouTube answers with still\n"
            "  images instead of a video."
        )
    print(f"==> Challenge solver present ({len(assets)} script(s))")


def runtime_version(path: Path) -> str | None:
    """Return the version the runtime reports, or ``None``."""
    try:
        result = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr or "").strip()
    return output.splitlines()[0].strip() if output else None
