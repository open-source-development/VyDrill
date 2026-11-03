"""FFmpeg / FFprobe binary resolution and health checking (architecture §10.4).

Resolution order:

1. A user-configured external path (advanced setting, validated).
2. The bundled per-target binary shipped next to the application.
3. Any ``ffmpeg`` / ``ffprobe`` found on ``PATH``.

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
from .paths import detect_arch, detect_platform

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"

#: Executable filename per platform.
EXE_NAME = {"windows": ".exe", "macos": "", "linux": ""}


def _exe(stem: str) -> str:
    return f"{stem}{EXE_NAME.get(detect_platform(), '')}"


@dataclass(slots=True)
class BinaryStatus:
    """Health and provenance information for one resolved binary."""

    name: str
    found: bool
    path: str | None = None
    version: str | None = None
    source: str = "missing"  # bundled | path | user | missing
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
        if not self.bundled_dir:
            return []
        target = f"{detect_platform()}-{detect_arch()}"
        candidates = [
            self.bundled_dir / target / _exe(stem),
            self.bundled_dir / _exe(stem),
        ]
        # A frozen sidecar may sit in ../lib/ or ../bin/ relative to itself.
        exe_dir = Path(__file__).resolve().parent
        for rel in ("../bin", "../lib", "."):
            candidates.append((exe_dir / rel / target / _exe(stem)).resolve())
        return candidates

    def _resolve(self, stem: str, user_path: str | None) -> BinaryStatus:
        status = BinaryStatus(name=stem, found=False)

        # 1. User-configured path.
        if user_path:
            candidate = Path(user_path).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                status.found = True
                status.path = str(candidate.resolve())
                status.source = "user"
                status.version = self._probe_version(candidate)
                return status
            status.error = f"Configured {stem} path is not an executable file: {user_path}"
            return status

        # 2. Bundled binary for this target.
        for candidate in self._bundled_candidates(stem):
            if candidate.is_file():
                if detect_platform() != "windows" and not os.access(candidate, os.X_OK):
                    # Try to repair the executable bit (common after unzip/copy).
                    try:
                        candidate.chmod(candidate.stat().st_mode | 0o111)
                    except OSError:
                        continue
                if detect_platform() == "windows" or os.access(candidate, os.X_OK):
                    status.found = True
                    status.path = str(candidate.resolve())
                    status.source = "bundled"
                    status.version = self._probe_version(candidate)
                    return status

        # 3. System PATH.
        system = shutil.which(stem)
        if system:
            status.found = True
            status.path = system
            status.source = "path"
            status.version = self._probe_version(Path(system))
            return status

        status.error = f"{stem} was not found. Install it or configure a path in Settings."
        return status

    @staticmethod
    def _probe_version(executable: Path) -> str | None:
        """Return the first line of ``<tool> -version``, e.g. ``ffmpeg version 6.1.1``."""
        try:
            result = subprocess.run(
                [str(executable), "-version"],
                capture_output=True,
                text=True,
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
