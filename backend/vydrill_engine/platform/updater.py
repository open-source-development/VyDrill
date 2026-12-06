"""Updating the external tools VyDrill depends on (architecture §10.4).

VyDrill does not carry its own copies of yt-dlp or FFmpeg. It uses the ones
that are installed beside it, and those two tools move quickly: a site
changes how it hands out its streams, and an extractor that is a few weeks
behind stops working.

So the application offers to update both of them, **from the Diagnostics
screen**, as an explicit action the user takes. Nothing is ever replaced
silently, and the update never touches anything outside the environment
VyDrill itself runs in:

* the extractor is installed with the **very interpreter that is running
  VyDrill** — ``sys.executable`` — so a separate downloader of the user's
  own, installed somewhere else, is left exactly as it was;
* FFmpeg is updated through the ``static-ffmpeg`` package, which is the
  package VyDrill already resolves its binaries through, so the update
  lands where the application looks for them.

The two are updated in the same way — a package installation through
``pip`` — but the FFmpeg update additionally re-provisions the binaries,
because the package only says *where* the build comes from; the build
itself is downloaded separately and cached on disk.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..diagnostics.logging import get_logger
from ..domain.errors import VyDrillError
from .binaries import FFMPEG, BinaryManager
from .text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS

logger = get_logger("updater")

#: The identifier of the extractor component.
COMPONENT_YTDLP = "yt-dlp"

#: The identifier of the FFmpeg component.
COMPONENT_FFMPEG = "ffmpeg"

#: The packages the extractor is delivered by.
#:
#: ``yt-dlp-ejs`` carries the JavaScript runtime the extractor needs to
#: solve the challenges several sites put in front of a download. It is
#: updated together with the extractor, because the two are released
#: together and work against each other.
YTDLP_PACKAGES = ("yt-dlp", "yt-dlp-ejs")

#: The package that delivers FFmpeg.
FFMPEG_PACKAGE = "static-ffmpeg"

#: How long a package installation may take, in seconds.
INSTALL_TIMEOUT = 900.0

#: How long the check for a newer version may take, in seconds.
CHECK_TIMEOUT = 15.0

#: Where the versions of the Python packages are looked up.
PYPI_URL = "https://pypi.org/pypi/{package}/json"

#: Matches the version number inside a tool's own version line.
_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")


def _version_tuple(version: str | None) -> tuple[int, ...]:
    """Return a comparable form of a version number.

    The numbers are compared, and a part that is not a number counts as
    zero. So ``2026.10.26`` is newer than ``2026.10.4``, and ``8.0.1`` is
    newer than ``8.0``.
    """
    if not version:
        return ()
    parts: list[int] = []
    for chunk in version.split("."):
        match = re.match(r"(\d+)", chunk)
        parts.append(int(match.group(1)) if match else 0)
    return tuple(parts)


def _is_newer(candidate: str | None, current: str | None) -> bool:
    """Whether ``candidate`` is a newer version than ``current``."""
    if not candidate:
        return False
    if not current:
        return True
    return _version_tuple(candidate) > _version_tuple(current)


@dataclass(slots=True)
class ComponentStatus:
    """What is known about one updatable component."""

    key: str
    label: str
    #: The version that is installed, or ``None`` when it is not known.
    installed: str | None = None
    #: The newest version that is published, or ``None`` when the check
    #: could not be made.
    latest: str | None = None
    #: Whether a newer version is published. ``None`` means the check could
    #: not be made — the network may be down, or the component is not
    #: delivered through a package index at all.
    update_available: bool | None = None
    #: Where the component was found, for the diagnostics screen.
    location: str | None = None
    #: A note about the component, shown under its version.
    detail: str | None = None
    #: Whether the component can be updated from here.
    can_update: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "installed": self.installed,
            "latest": self.latest,
            "update_available": self.update_available,
            "location": self.location,
            "detail": self.detail,
            "can_update": self.can_update,
        }


@dataclass(slots=True)
class ComponentUpdater:
    """Update the external tools VyDrill depends on.

    Args:
        binaries: The resolver that knows where FFmpeg lives.
    """

    binaries: BinaryManager
    #: One update runs at a time: two package installations at once would
    #: fight over the same environment.
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # -- reporting -----------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Report the state of every component that can be updated."""
        components = [self._ytdlp_status(), self._ffmpeg_status()]
        return {
            "components": [component.to_dict() for component in components],
            "python": sys.executable,
            "environment": str(Path(sys.executable).parent),
            "can_update": self._pip_available(),
        }

    def _ytdlp_status(self) -> ComponentStatus:
        """Report the state of the extractor."""
        installed = self._ytdlp_version()
        latest = self._published_version("yt-dlp")
        status = ComponentStatus(
            key=COMPONENT_YTDLP,
            label="yt-dlp (the extractor)",
            installed=installed,
            latest=latest,
            update_available=_is_newer(latest, installed) if latest else None,
            location=self._module_location("yt_dlp"),
            detail=(
                "The extractor reads the metadata and the streams from the site. "
                "A site that changes how it hands out its streams usually needs a "
                "newer extractor than the one that is installed."
            ),
        )
        if installed is None:
            status.can_update = False
            status.detail = (
                "The extractor is not installed in the environment VyDrill runs in."
            )
        return status

    def _ffmpeg_status(self) -> ComponentStatus:
        """Report the state of FFmpeg."""
        binary = self.binaries.status(FFMPEG)
        installed = _version_from_version_line(binary.version)
        latest = self._static_ffmpeg_target_version()
        status = ComponentStatus(
            key=COMPONENT_FFMPEG,
            label="FFmpeg (the media tool)",
            installed=installed,
            latest=latest,
            update_available=_is_newer(latest, installed) if latest else None,
            location=binary.path,
            detail=(
                "FFmpeg does the joining, the converting and the loudness levelling. "
                "It is delivered by the 'static-ffmpeg' package, so the update "
                "reinstalls that package and fetches the build it points at."
            ),
        )
        if not binary.found:
            status.can_update = False
            status.detail = (
                "FFmpeg was not found on this system. The update installs the build "
                "that matches this operating system and processor."
            )
        return status

    @staticmethod
    def _static_ffmpeg_target_version() -> str | None:
        """Return the FFmpeg version the installed package points at.

        The ``static-ffmpeg`` package does not carry FFmpeg itself: it
        carries the address of a build, and the build is downloaded
        separately. The version of FFmpeg that build holds is therefore read
        from that address, which names it.
        """
        try:
            from static_ffmpeg.run import PLATFORM_ZIP_FILES, get_platform_key
        except Exception:
            return None
        try:
            url = PLATFORM_ZIP_FILES[get_platform_key()]
        except Exception:
            return None
        # The address names the build: ``.../main/v8.0/linux.zip``.
        match = re.search(r"/v(\d+(?:\.\d+)*)/", url)
        if match:
            return match.group(1)
        match = _VERSION_RE.search(url.rsplit("/", 1)[-1])
        return match.group(1) if match else None

    # -- updating ------------------------------------------------------------

    def update(self, component: str, *, check_only: bool = False) -> dict[str, Any]:
        """Update one component, or report what an update would do.

        Args:
            component: ``"yt-dlp"`` or ``"ffmpeg"``.
            check_only: When true, nothing is installed; the component is
                only inspected. The payload then says what an update would
                change.

        Returns:
            A payload describing what was done, and the versions before and
            after.
        """
        key = component.strip().lower()
        if key in {"ytdlp", "yt_dlp", "yt-dlp"}:
            key = COMPONENT_YTDLP
        if key in {"ffmpeg", "ffprobe", "static-ffmpeg"}:
            key = COMPONENT_FFMPEG
        if key not in (COMPONENT_YTDLP, COMPONENT_FFMPEG):
            raise VyDrillError(
                f"Unknown component: {component}",
                code="INPUT_INVALID_OPTION",
            )

        if not self._lock.acquire(blocking=False):
            raise VyDrillError(
                "Another update is already running. Wait for it to finish.",
                code="INPUT_INVALID_OPTION",
                retryable=True,
            )
        try:
            if check_only:
                return self._check_only(key)
            if key == COMPONENT_YTDLP:
                return self._update_ytdlp()
            return self._update_ffmpeg()
        finally:
            self._lock.release()

    def _check_only(self, key: str) -> dict[str, Any]:
        """Report what an update of ``key`` would change."""
        status = (
            self._ytdlp_status() if key == COMPONENT_YTDLP else self._ffmpeg_status()
        )
        return {
            "ok": True,
            "component": key,
            "updated": False,
            "checked_only": True,
            "status": status.to_dict(),
        }

    def _update_ytdlp(self) -> dict[str, Any]:
        """Install the newest extractor into VyDrill's own environment."""
        before = self._ytdlp_version()
        logger.info("updating yt-dlp", extra={"component": "updater"})
        output = self._pip_install(*YTDLP_PACKAGES)
        after = self._reload_ytdlp() or self._ytdlp_version()

        logger.info(
            f"yt-dlp updated: {before} -> {after}",
            extra={"component": "updater"},
        )
        return {
            "ok": True,
            "component": COMPONENT_YTDLP,
            "updated": True,
            "before": before,
            "after": after,
            "output": output,
            "message": (
                f"yt-dlp was updated from {before or 'an unknown version'} "
                f"to {after or 'an unknown version'}."
            ),
        }

    def _update_ffmpeg(self) -> dict[str, Any]:
        """Install the newest FFmpeg build into VyDrill's own environment."""
        before = _version_from_version_line(self.binaries.status(FFMPEG).version)
        logger.info("updating FFmpeg", extra={"component": "updater"})
        output = self._pip_install(FFMPEG_PACKAGE)
        # The package only says where the build comes from; the build itself
        # is cached on the disk, and the cache is what has to be cleared for
        # a newer one to be fetched.
        removed = self._clear_static_ffmpeg_cache()
        fetched = self.binaries.fetch()
        self.binaries.invalidate()
        after = _version_from_version_line(self.binaries.status(FFMPEG).version)

        logger.info(
            f"FFmpeg updated: {before} -> {after}",
            extra={"component": "updater"},
        )
        return {
            "ok": True,
            "component": COMPONENT_FFMPEG,
            "updated": True,
            "before": before,
            "after": after,
            "output": output,
            "replaced_files": removed,
            "executables": fetched.get("executables"),
            "message": (
                f"FFmpeg was updated from {before or 'an unknown version'} "
                f"to {after or 'an unknown version'}."
            ),
        }

    # -- the installer -------------------------------------------------------

    def _pip_install(self, *packages: str) -> str:
        """Install the newest version of the given packages.

        The installation runs with the interpreter that is running VyDrill,
        so it lands in the environment VyDrill uses — and nowhere else. A
        separate downloader of the user's own, installed somewhere else, is
        not touched.
        """
        command = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--disable-pip-version-check",
            *packages,
        ]
        logger.info(
            f"running: {' '.join(command)}",
            extra={"component": "updater"},
        )
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                encoding=TOOL_OUTPUT_ENCODING,
                errors=TOOL_OUTPUT_ERRORS,
                timeout=INSTALL_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise VyDrillError(
                f"The update of {', '.join(packages)} took too long and was stopped.",
                code="UPGRADE_FAILED",
                retryable=True,
            ) from exc
        except OSError as exc:
            raise VyDrillError(
                f"The update of {', '.join(packages)} could not be started: {exc}",
                code="UPGRADE_FAILED",
                retryable=True,
            ) from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            logger.warning(
                f"package installation failed: {detail[:400]}",
                extra={"component": "updater"},
            )
            raise VyDrillError(
                f"The update of {', '.join(packages)} failed: {detail[:400]}",
                code="UPGRADE_FAILED",
                retryable=True,
            )
        return (result.stdout or "").strip()[-4000:]

    def _pip_available(self) -> bool:
        """Whether this interpreter can install packages."""
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "--version"],
                capture_output=True,
                encoding=TOOL_OUTPUT_ENCODING,
                errors=TOOL_OUTPUT_ERRORS,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    # -- the versions --------------------------------------------------------

    @staticmethod
    def _ytdlp_version() -> str | None:
        """Return the version of the extractor that is installed."""
        try:
            module = importlib.import_module("yt_dlp.version")
        except ImportError:
            return None
        version = getattr(module, "__version__", None)
        return str(version) if version else None

    @staticmethod
    def _module_location(name: str) -> str | None:
        """Return where a package is installed."""
        try:
            module = importlib.import_module(name)
        except ImportError:
            return None
        path = getattr(module, "__file__", None)
        return str(Path(path).parent) if path else None

    @staticmethod
    def _reload_ytdlp() -> str | None:
        """Re-read the extractor after it was updated in place.

        The package is imported once, when the engine starts. An update
        replaces the files on the disk, but the running process keeps the
        code it already loaded — so the new version is re-read here, and the
        extractor classes the adapters use are replaced with the new ones.
        """
        try:
            from ..source_adapters import ytdlp as adapter_module
        except Exception:  # pragma: no cover - defensive
            return None

        try:
            module = importlib.import_module("yt_dlp")
            importlib.reload(importlib.import_module("yt_dlp.version"))
            importlib.reload(module)
            from yt_dlp.utils import DownloadError, ExtractorError

            adapter_module.yt_dlp = module
            adapter_module.DownloadError = DownloadError
            adapter_module.ExtractorError = ExtractorError
        except Exception as exc:
            logger.warning(
                f"the updated extractor could not be reloaded: {exc}",
                extra={"component": "updater"},
            )
            return None

        version = getattr(module, "version", None)
        return str(getattr(version, "__version__", "")) or None

    @staticmethod
    def _published_version(package: str) -> str | None:
        """Return the newest published version of a package, if it can be read.

        The check is a single small request to the package index. It is
        allowed to fail: an application that is offline still has to be
        able to update the tools it already has, and a failed check simply
        means the screen cannot say whether something newer exists.
        """
        url = PYPI_URL.format(package=package)
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "VyDrill"},
        )
        try:
            with urllib.request.urlopen(request, timeout=CHECK_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            logger.info(
                f"the published version of {package} could not be read: {exc}",
                extra={"component": "updater"},
            )
            return None
        version = payload.get("info", {}).get("version")
        return str(version) if version else None

    # -- the FFmpeg cache ----------------------------------------------------

    def _clear_static_ffmpeg_cache(self) -> list[str]:
        """Remove the cached FFmpeg build, so a newer one is fetched.

        Only the files that the ``static-ffmpeg`` package itself keeps are
        removed: the marker it writes when a build is installed, and the
        two executables. Everything else in the folder is left alone, and
        the build is downloaded again straight afterwards.
        """
        removed: list[str] = []
        try:
            from static_ffmpeg import run as static_run
        except ImportError:
            return removed

        try:
            platform_dir = Path(static_run.get_platform_dir())
        except Exception:
            return removed

        if not platform_dir.is_dir():
            return removed

        candidates = [platform_dir / "installed.crumb"]
        for stem in ("ffmpeg", "ffprobe"):
            candidates.append(platform_dir / stem)
            candidates.append(platform_dir / f"{stem}.exe")
        nested = platform_dir / "bin"
        for stem in ("ffmpeg", "ffprobe"):
            candidates.append(nested / stem)
            candidates.append(nested / f"{stem}.exe")

        for candidate in candidates:
            try:
                if candidate.is_file():
                    candidate.unlink()
                    removed.append(str(candidate))
            except OSError as exc:
                logger.info(
                    f"the cached FFmpeg file {candidate} could not be removed: {exc}",
                    extra={"component": "updater"},
                )
        return removed


def _version_from_version_line(line: str | None) -> str | None:
    """Return the version number inside a tool's own version line.

    FFmpeg reports ``ffmpeg version 6.1.1 Copyright (c) ...``; the number
    that matters is the one right after the word.
    """
    if not line:
        return None
    lowered = line.lower()
    marker = "version"
    index = lowered.find(marker)
    if index >= 0:
        tail = line[index + len(marker) :].strip()
        match = _VERSION_RE.search(tail)
        if match:
            return match.group(1)
    match = _VERSION_RE.search(line)
    return match.group(1) if match else None


__all__ = [
    "COMPONENT_FFMPEG",
    "COMPONENT_YTDLP",
    "ComponentStatus",
    "ComponentUpdater",
]
