"""Output verification (architecture §11.5).

A job is only marked COMPLETED after the output exists, is non-empty, is
probe-readable, and has the expected streams. Truncated files are rejected.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ..domain.errors import OutputVerificationError
from ..domain.models import MediaProbe
from .probe import MediaProbeService


class OutputVerifier:
    """Validate produced media before it is published to the library."""

    def __init__(self, probe_service: MediaProbeService) -> None:
        self.probe = probe_service

    def verify(
        self,
        path: str | Path,
        *,
        expect_video: bool = True,
        expect_audio: bool = True,
        expect_media: bool = True,
        expected_duration: float | None = None,
        duration_tolerance: float = 2.0,
    ) -> MediaProbe:
        """Verify an output file and return its probe.

        Args:
            path: The file to verify.
            expect_video: Whether a video stream is required.
            expect_audio: Whether an audio stream is required.
            expect_media: Whether *at least one* media stream (video or
                audio) is required. This is the guarantee that survives an
                unknown selection: a raw yt-dlp selector may resolve to an
                audio-only file, a video-only file or a merged file, but it
                must never resolve to something without a single media
                stream.

        Raises:
            OutputVerificationError: If any check fails.
        """
        target = Path(path)

        if not target.exists():
            raise OutputVerificationError(f"Expected output was not created: {target.name}")
        if not target.is_file():
            raise OutputVerificationError(f"Output path is not a file: {target.name}")

        size = target.stat().st_size
        if size <= 0:
            raise OutputVerificationError(f"Output file is empty: {target.name}")

        result = self.probe.probe(target)

        if expect_media and not result.video_streams and not result.audio_streams:
            raise OutputVerificationError(f"Output has no media stream: {target.name}")
        if expect_video and not result.video_streams:
            raise OutputVerificationError(f"Output has no video stream: {target.name}")
        if expect_audio and not result.audio_streams:
            raise OutputVerificationError(f"Output has no audio stream: {target.name}")

        if expected_duration and result.duration:
            drift = abs(result.duration - expected_duration)
            if drift > duration_tolerance:
                raise OutputVerificationError(
                    f"Output duration differs from the source by {drift:.1f}s "
                    f"({result.duration:.1f}s vs {expected_duration:.1f}s); the file may be truncated."
                )

        return result

    @staticmethod
    def sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
        """Compute the SHA-256 of a file, streaming to bound memory use."""
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            while chunk := handle.read(chunk_size):
                digest.update(chunk)
        return digest.hexdigest()

    def summarise(self, probe: MediaProbe) -> dict[str, Any]:
        """Return a compact summary of a probed file for the UI."""
        return {
            "duration": probe.duration,
            "size_bytes": probe.size_bytes,
            "container": probe.format_name,
            "width": probe.width,
            "height": probe.height,
            "video_codec": probe.video_streams[0].get("codec_name")
            if probe.video_streams
            else None,
            "audio_codec": probe.audio_streams[0].get("codec_name")
            if probe.audio_streams
            else None,
            "bit_rate": probe.bit_rate,
        }
