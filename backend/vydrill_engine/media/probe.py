"""FFprobe inspection service (architecture §11.1).

All subprocess calls use argument arrays — never shell command strings — so
metadata from an untrusted source can never inject shell syntax.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from ..domain.errors import CorruptMediaError, MediaError
from ..domain.models import MediaProbe
from ..platform.binaries import BinaryManager
from ..platform.text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS


class MediaProbeService:
    """Inspect media files using FFprobe and normalise the output."""

    def __init__(self, binaries: BinaryManager) -> None:
        self.binaries = binaries

    def probe(self, path: str | Path, timeout: float = 60.0) -> MediaProbe:
        """Return normalised metadata for ``path``.

        Raises:
            MediaError: If the file is missing or FFprobe cannot read it.
        """
        target = Path(path)
        if not target.is_file():
            raise MediaError(f"File not found: {target}", code="MEDIA_FILE_NOT_FOUND")

        ffprobe = self.binaries.ffprobe_path()
        args = [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(target),
        ]

        try:
            result = subprocess.run(
                args,
                capture_output=True,
                encoding=TOOL_OUTPUT_ENCODING,
                errors=TOOL_OUTPUT_ERRORS,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaError(f"FFprobe timed out reading {target}") from exc
        except OSError as exc:
            raise MediaError(f"Could not run FFprobe: {exc}") from exc

        if result.returncode != 0:
            raise CorruptMediaError(
                f"FFprobe could not read {target.name}: {result.stderr.strip()[:400]}"
            )

        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise MediaError(f"FFprobe returned malformed JSON for {target.name}") from exc

        return self._normalise(target, payload)

    @staticmethod
    def _normalise(target: Path, payload: dict[str, Any]) -> MediaProbe:
        fmt = payload.get("format") or {}
        streams = payload.get("streams") or []

        video: list[dict[str, Any]] = []
        audio: list[dict[str, Any]] = []
        subtitles: list[dict[str, Any]] = []

        for stream in streams:
            kind = stream.get("codec_type")
            entry = {
                "index": stream.get("index"),
                "codec_name": stream.get("codec_name"),
                "codec_long_name": stream.get("codec_long_name"),
                "profile": stream.get("profile"),
                "pixel_format": stream.get("pix_fmt"),
                "width": stream.get("width"),
                "height": stream.get("height"),
                "fps": _parse_fraction(stream.get("avg_frame_rate") or stream.get("r_frame_rate")),
                "bit_rate": _as_int(stream.get("bit_rate")),
                "sample_rate": _as_int(stream.get("sample_rate")),
                "channels": stream.get("channels"),
                "channel_layout": stream.get("channel_layout"),
                "language": (stream.get("tags") or {}).get("language"),
                "title": (stream.get("tags") or {}).get("title"),
                "duration": _as_float(stream.get("duration")),
                "is_default": bool(stream.get("disposition", {}).get("default")),
            }
            if kind == "video":
                video.append(entry)
            elif kind == "audio":
                audio.append(entry)
            elif kind == "subtitle":
                subtitles.append(entry)

        size = _as_int(fmt.get("size"))
        if size is None:
            try:
                size = target.stat().st_size
            except OSError:
                size = None

        return MediaProbe(
            path=str(target),
            duration=_as_float(fmt.get("duration")),
            size_bytes=size,
            bit_rate=_as_int(fmt.get("bit_rate")),
            format_name=fmt.get("format_name"),
            video_streams=video,
            audio_streams=audio,
            subtitle_streams=subtitles,
            tags={k: str(v) for k, v in (fmt.get("tags") or {}).items()},
        )


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_fraction(value: str | None) -> float | None:
    """Parse FFmpeg's ``num/den`` frame-rate notation."""
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            den_value = float(den)
            if den_value == 0:
                return None
            return round(float(num) / den_value, 3)
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None
