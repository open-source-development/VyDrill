"""Runtime FFmpeg capability discovery (architecture §6.4).

The UI must never offer an option the installed FFmpeg build cannot execute.
Capabilities are probed once at startup and refreshed on demand.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

from ..platform.binaries import BinaryManager


@dataclass(slots=True)
class CapabilitySnapshot:
    """What the installed FFmpeg build can actually do."""

    version: str | None = None
    configuration: str | None = None
    encoders: set[str] = field(default_factory=set)
    decoders: set[str] = field(default_factory=set)
    muxers: set[str] = field(default_factory=set)
    demuxers: set[str] = field(default_factory=set)
    filters: set[str] = field(default_factory=set)
    available: bool = False
    error: str | None = None

    def has_encoder(self, name: str) -> bool:
        return name.lower() in self.encoders

    def has_muxer(self, name: str) -> bool:
        return name.lower() in self.muxers

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "version": self.version,
            "configuration": self.configuration,
            "error": self.error,
            "encoders": sorted(self.encoders),
            "muxers": sorted(self.muxers),
            "filters": sorted(self.filters),
            "counts": {
                "encoders": len(self.encoders),
                "decoders": len(self.decoders),
                "muxers": len(self.muxers),
                "demuxers": len(self.demuxers),
                "filters": len(self.filters),
            },
        }


_FFMPEG_VERSION_RE = re.compile(r"ffmpeg version (\S+)")
_CONFIG_RE = re.compile(r"^configuration:\s*(.+)$", re.MULTILINE)

#: FFmpeg prints capability tables in several shapes:
#:
#:   `` V....D aac``   — encoders / decoders (6 flag characters)
#:   ``  E mp4``       — muxers (1-2 flag characters)
#:   `` D  aac``       — demuxers
#:   `` ... abench``   — filters (3 flag characters)
#:
#: The flag column is always a run of letters and dots, followed by the
#: capability name. Legend rows use ``=`` as the "name" and are excluded.
_CAPABILITY_RE = re.compile(
    r"^\s+(?P<flags>[A-Z.|.]{1,6})\s+(?P<name>[A-Za-z0-9_][A-Za-z0-9_.\-]*)"
)


def probe_capabilities(binaries: BinaryManager) -> CapabilitySnapshot:
    """Query FFmpeg and FFprobe for their supported features."""
    snapshot = CapabilitySnapshot()

    try:
        ffmpeg_path = binaries.ffmpeg_path()
        ffprobe_path = binaries.ffprobe_path()
    except Exception as exc:
        snapshot.error = str(exc)
        return snapshot

    try:
        version_out = _run([ffmpeg_path, "-version"], timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        snapshot.error = f"Could not query FFmpeg: {exc}"
        return snapshot

    first_line = (version_out.stdout or version_out.stderr or "").splitlines()
    snapshot.version = first_line[0].strip() if first_line else None
    match = _FFMPEG_VERSION_RE.search(version_out.stdout or "")
    if match:
        snapshot.version = f"ffmpeg {match.group(1)}"
    config_match = _CONFIG_RE.search(version_out.stdout or "")
    snapshot.configuration = config_match.group(1).strip() if config_match else None

    snapshot.encoders = _parse_capabilities([ffmpeg_path, "-hide_banner", "-encoders"])
    snapshot.decoders = _parse_capabilities([ffmpeg_path, "-hide_banner", "-decoders"])
    snapshot.muxers = _parse_capabilities([ffmpeg_path, "-hide_banner", "-muxers"])
    snapshot.demuxers = _parse_capabilities([ffmpeg_path, "-hide_banner", "-demuxers"])
    snapshot.filters = _parse_capabilities([ffmpeg_path, "-hide_banner", "-filters"])

    # FFprobe gives us the demuxer list too; use it as a cross-check.
    probe_demuxers = _parse_capabilities([ffprobe_path, "-hide_banner", "-demuxers"])
    snapshot.demuxers |= probe_demuxers

    snapshot.available = bool(snapshot.encoders or snapshot.muxers)
    return snapshot


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _parse_capabilities(cmd: list[str]) -> set[str]:
    """Parse the capability table printed by an ``ffmpeg -<kind>s`` command."""
    try:
        result = _run(cmd, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()

    names: set[str] = set()
    for line in (result.stdout or "").splitlines():
        match = _CAPABILITY_RE.match(line)
        if not match:
            continue
        name = match.group("name").strip().lower()
        # Skip the legend rows (``V..... = Video``) and separator lines.
        if not name or name in {"=", "--"} or name.startswith("-"):
            continue
        names.add(name)
    return names
