"""FFmpeg / FFprobe binary resolution and health checking (architecture §10.4).

The desktop builds do not ship per-OS binaries, so the external tools are
resolved at runtime there.  The Android APK does package ABI-specific native
executables and exports their exact paths before Python starts. The resolution
order is:

1. A user-configured external path (advanced setting, validated).
2. On Android, the exact FFmpeg/FFprobe executables packaged in the APK.
3. Binaries already provisioned by the ``static-ffmpeg`` Python package
   (pip-installable, selects the right build for the running OS/CPU).
4. A binary staged in the repository's ``tools/ffmpeg/binaries`` folder
   (development builds).
5. Any ``ffmpeg`` / ``ffprobe`` found on ``PATH``.

The resolver never downloads and executes a replacement binary silently
(architecture §10.4). Provisioning through ``static-ffmpeg`` is an **explicit**
action triggered from the Diagnostics screen (:meth:`BinaryManager.fetch`), and
the first run of that action reports exactly what will be downloaded.

We never download and execute a replacement binary silently. The resolver
verifies the executable exists, is executable where required, and reports a
version string that the diagnostics screen can display.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..domain.errors import BinaryNotFoundError
from .android import FFMPEG_PATH_ENV, FFPROBE_PATH_ENV, NATIVE_LIBRARY_DIR_ENV
from .paths import detect_arch, detect_platform
from .text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"

#: Native executable names used by python-for-android in the APK's native
#: library directory.  The ``.so`` suffix does not make these ordinary
#: libraries: each file has a program entry point and Android installs it
#: with executable permissions.
ANDROID_BINARY_NAMES = {
    FFMPEG: "libffmpegbin.so",
    FFPROBE: "libffprobebin.so",
}

#: Executable filename per platform.
EXE_NAME = {"windows": ".exe", "macos": "", "linux": "", "android": ""}

#: Provenance labels reported in the diagnostics screen.
SOURCE_USER = "user"
SOURCE_STATIC = "static-ffmpeg"
SOURCE_BUNDLED = "bundled"
SOURCE_PATH = "path"
SOURCE_MISSING = "missing"


def _exe(stem: str) -> str:
    return f"{stem}{EXE_NAME.get(detect_platform(), '')}"


@dataclass(slots=True)
class BinaryStatus:
    """Health and provenance information for one resolved binary."""

    name: str
    found: bool
    path: str | None = None
    version: str | None = None
    source: str = SOURCE_MISSING
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "found": self.found,
            "path": self.path,
            "version": self.version,
            "source": self.source,
            "error": self.error,
        }


@dataclass(slots=True)
class BinaryManager:
    """Resolve and validate the external tools VyDrill depends on.

    Args:
        bundled_dir: Directory containing target-specific bundled binaries.
        user_ffmpeg: Optional user-configured ffmpeg executable path.
        user_ffprobe: Optional user-configured ffprobe executable path.
    """

    bundled_dir: Path | None = None
    user_ffmpeg: str | None = None
    user_ffprobe: str | None = None
    _cache: dict[str, BinaryStatus] = field(default_factory=dict, init=False, repr=False)

    # -- candidate discovery ------------------------------------------------

    def _bundled_candidates(self, stem: str) -> list[Path]:
        """Repository-local and Android-packaged binaries."""
        candidates: list[Path] = []
        target = f"{detect_platform()}-{detect_arch()}"
        if detect_platform() == "android":
            # Modern p4a builds keep native executables in the ABI-specific
            # native-library directory.  The activity exports that directory,
            # but the path is also accepted as a fallback for a shell started
            # without the custom activity.
            native_dir = os.environ.get(NATIVE_LIBRARY_DIR_ENV, "").strip()
            if native_dir:
                candidates.append(
                    Path(native_dir) / ANDROID_BINARY_NAMES.get(stem, _exe(stem))
                )

            # Older p4a builds exposed the same executables through executable
            # symlinks in the app's private .bin folder.
            app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
            if app_path:
                candidates.append(Path(app_path) / ".bin" / _exe(stem))

        if self.bundled_dir:
            candidates.extend(
                [
                    self.bundled_dir / target / _exe(stem),
                    self.bundled_dir / _exe(stem),
                ]
            )
        # A frozen build may sit in ../bin/ or ../lib/ relative to itself.
        exe_dir = Path(__file__).resolve().parent
        for rel in ("../bin", "../lib", "."):
            candidates.append((exe_dir / rel / target / _exe(stem)).resolve())
        return candidates

    @staticmethod
    def _environment_candidate(stem: str) -> Path | None:
        """Return the exact Android executable path exported by the activity."""
        if detect_platform() != "android":
            return None
        variable = FFMPEG_PATH_ENV if stem == FFMPEG else FFPROBE_PATH_ENV
        value = os.environ.get(variable, "").strip()
        return Path(value).expanduser() if value else None

    @staticmethod
    def _static_candidates(stem: str) -> list[Path]:
        """Binaries already provisioned by the ``static-ffmpeg`` package.

        This never triggers a download: only binaries that are already on disk
        are considered. Use :meth:`fetch` to provision them explicitly.
        """
        try:
            from static_ffmpeg import run as static_run
        except ImportError:
            return []

        try:
            platform_dir = Path(static_run.get_platform_dir())
        except Exception:
            # ``get_platform_dir`` raises for unsupported platforms.
            return []

        candidates: list[Path] = []
        if platform_dir.is_dir():
            for entry in sorted(platform_dir.iterdir()):
                if entry.is_file() and entry.stem.lower() == stem:
                    candidates.append(entry)
        # Some layouts nest the binaries one level deeper.
        nested = platform_dir / "bin"
        if nested.is_dir():
            for entry in sorted(nested.iterdir()):
                if entry.is_file() and entry.stem.lower() == stem:
                    candidates.append(entry)
        return candidates

    # -- resolution ---------------------------------------------------------

    def _resolve(self, stem: str, user_path: str | None) -> BinaryStatus:
        status = BinaryStatus(name=stem, found=False)

        # 1. User-configured path.
        if user_path:
            candidate = Path(user_path).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                status.found = True
                # Keep the invocation path.  Resolving a symlink is useful
                # for identity, but it can hide the name a caller expects to
                # invoke.  Android's p4a layout is exactly that case:
                # ``.bin/ffmpeg`` points at ``lib/<abi>/libffmpegbin.so``.
                status.path = str(candidate.absolute())
                status.source = SOURCE_USER
                status.version = self._probe_version(candidate)
                return status
            status.error = f"Configured {stem} path is not an executable file: {user_path}"
            return status

        # 2. The exact executable packaged in the Android APK.  This path is
        # exported by VyDrillActivity and is already ABI-correct.
        environment_candidate = self._environment_candidate(stem)
        if environment_candidate is not None:
            resolved = self._accept(environment_candidate, status, SOURCE_BUNDLED)
            if resolved:
                return status

        # 3. static-ffmpeg (already provisioned; never downloaded implicitly).
        # Android must use the native binaries packaged in the APK first: the
        # host's static-ffmpeg build is for a desktop Linux ABI and cannot run
        # inside the Android process.
        if detect_platform() != "android":
            for candidate in self._static_candidates(stem):
                resolved = self._accept(candidate, status, SOURCE_STATIC)
                if resolved:
                    return status

        # 4. Repository-local development build or Android-packaged binary.
        for candidate in self._bundled_candidates(stem):
            resolved = self._accept(candidate, status, SOURCE_BUNDLED)
            if resolved:
                return status

        # 5. System PATH.
        system = shutil.which(stem)
        if system:
            status.found = True
            status.path = system
            status.source = SOURCE_PATH
            status.version = self._probe_version(Path(system))
            return status

        status.error = (
            f"{stem} was not found. Install the 'static-ffmpeg' package "
            f"('pip install static-ffmpeg'), put {stem} on your PATH, or set a "
            f"custom path in Settings."
        )
        return status

    def _accept(self, candidate: Path, status: BinaryStatus, source: str) -> bool:
        """Validate a candidate executable and record it on ``status``."""
        try:
            if not candidate.is_file():
                return False
            if detect_platform() != "windows" and not os.access(candidate, os.X_OK):
                # Try to repair the executable bit (common after unzip/copy).
                try:
                    candidate.chmod(candidate.stat().st_mode | 0o111)
                except OSError:
                    return False
            if detect_platform() != "windows" and not os.access(candidate, os.X_OK):
                return False
        except OSError:
            return False

        status.found = True
        # Preserve a symlink's invocation name.  See the note in ``_resolve``:
        # the path is handed to yt-dlp and may also be shown in diagnostics.
        status.path = str(candidate.absolute())
        status.source = source
        status.version = self._probe_version(candidate)
        return True

    @staticmethod
    def _probe_version(executable: Path) -> str | None:
        """Return the first line of ``<tool> -version``, e.g. ``ffmpeg version 6.1.1``."""
        try:
            result = subprocess.run(
                [str(executable), "-version"],
                capture_output=True,
                encoding=TOOL_OUTPUT_ENCODING,
                errors=TOOL_OUTPUT_ERRORS,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        first = (result.stdout or result.stderr or "").strip().splitlines()
        return first[0].strip() if first else None

    # -- public API ---------------------------------------------------------

    def ffmpeg_path(self) -> str:
        """Return the resolved ffmpeg path, raising if unavailable."""
        status = self.status(FFMPEG)
        if not status.found or not status.path:
            raise BinaryNotFoundError(
                status.error or "FFmpeg is not available on this system.",
                details={"binary": FFMPEG},
            )
        return status.path

    def ffprobe_path(self) -> str:
        """Return the resolved ffprobe path, raising if unavailable."""
        status = self.status(FFPROBE)
        if not status.found or not status.path:
            raise BinaryNotFoundError(
                status.error or "FFprobe is not available on this system.",
                details={"binary": FFPROBE},
            )
        return status.path

    def status(self, stem: str) -> BinaryStatus:
        """Return (and cache) the health status of ``ffmpeg`` or ``ffprobe``."""
        if stem not in self._cache:
            user = self.user_ffmpeg if stem == FFMPEG else self.user_ffprobe
            self._cache[stem] = self._resolve(stem, user)
        return self._cache[stem]

    def health(self) -> dict[str, Any]:
        """Return a health report suitable for the diagnostics screen."""
        ffmpeg = self.status(FFMPEG)
        ffprobe = self.status(FFPROBE)
        healthy = ffmpeg.found and ffprobe.found
        return {
            "healthy": healthy,
            "target": f"{detect_platform()}-{detect_arch()}",
            "binaries": [ffmpeg.to_dict(), ffprobe.to_dict()],
            "provisioning": {
                "static_ffmpeg_installed": self._static_ffmpeg_installed(),
                "static_ffmpeg_platform": self._static_ffmpeg_platform(),
                "can_fetch": self._static_ffmpeg_installed(),
            },
        }

    @staticmethod
    def _static_ffmpeg_installed() -> bool:
        try:
            import static_ffmpeg  # noqa: F401
        except ImportError:
            return False
        return True

    @staticmethod
    def _static_ffmpeg_platform() -> str | None:
        try:
            from static_ffmpeg import run as static_run

            return static_run.get_platform_key()
        except Exception:
            return None

    def fetch(self) -> dict[str, Any]:
        """Provision FFmpeg/FFprobe through the ``static-ffmpeg`` package.

        This is an explicit, user-initiated action (architecture §10.4: binaries
        are never replaced silently). It downloads the build that matches the
        running operating system and CPU architecture.
        """
        try:
            from static_ffmpeg import run as static_run
        except ImportError as exc:
            raise BinaryNotFoundError(
                "The 'static-ffmpeg' package is not installed. "
                "Run: pip install static-ffmpeg",
                details={"binary": FFMPEG},
            ) from exc

        try:
            executables = static_run.get_or_fetch_platform_executables_else_raise()
        except Exception as exc:
            raise BinaryNotFoundError(
                f"Could not provision FFmpeg for this system: {exc}",
                details={"binary": FFMPEG},
                retryable=True,
            ) from exc

        # ``static-ffmpeg`` hands back a ``(ffmpeg, ffprobe)`` pair, not a
        # mapping. It is named here so the payload says which is which.
        ffmpeg_exe, ffprobe_exe = executables

        self.invalidate()
        return {
            "ok": True,
            "platform": self._static_ffmpeg_platform(),
            "executables": {
                FFMPEG: str(ffmpeg_exe),
                FFPROBE: str(ffprobe_exe),
            },
            "health": self.health(),
        }

    def invalidate(self) -> None:
        """Clear cached resolution results (after a settings change)."""
        self._cache.clear()

    def manifest(self) -> dict[str, Any] | None:
        """Load the bundled build manifest if present."""
        if not self.bundled_dir:
            return None
        manifest = self.bundled_dir / "build-manifest.json"
        if manifest.is_file():
            try:
                return json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
        return None
