"""FFmpeg process execution (architecture §11.2).

Safety rules enforced here:

* Arguments are always passed as a **list** — never a shell string.
* No user-supplied value is ever interpolated into a shell command.
* stderr is captured with a bounded size and redacted before being surfaced.
* Processes can be cancelled by terminating the child and its process group.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..domain.errors import MediaProcessError
from ..platform.binaries import BinaryManager

#: Matches a ``key=value`` FFmpeg progress field.
_PROGRESS_RE = re.compile(r"(\w+)=(-?\d+(?:\.\d+)?)")

#: Redaction patterns applied to captured stderr.
_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(authorization:\s*bearer\s+)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(cookie:\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(password\s*[:=]\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&](?:token|key|secret|sig|password|auth)=)[^&\s\"']+"), r"\1[REDACTED]"),
]


def redact(text: str) -> str:
    """Strip credentials and secret query parameters from captured output."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


@dataclass(slots=True)
class ProcessResult:
    """Outcome of an FFmpeg invocation."""

    returncode: int
    stdout: str
    stderr: str
    duration: float
    command: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


ProgressCallback = Callable[[float, float | None, float | None], None]


class MediaProcessService:
    """Build and run safe FFmpeg argument lists."""

    def __init__(self, binaries: BinaryManager) -> None:
        self.binaries = binaries

    # -- argument construction ---------------------------------------------

    @staticmethod
    def build_merge_args(
        ffmpeg: str,
        video_input: str,
        audio_input: str,
        output: str,
        *,
        video_codec: str | None = None,
        audio_codec: str | None = None,
        audio_bitrate: str | None = None,
        extra_args: list[str] | None = None,
    ) -> list[str]:
        """Build an argument list that merges a video and audio stream.

        With no codecs specified this is a **stream copy** (no re-encoding).
        """
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y"]
        args += ["-i", video_input]
        args += ["-i", audio_input]
        if video_codec:
            args += ["-c:v", video_codec]
        else:
            args += ["-c:v", "copy"]
        if audio_codec:
            args += ["-c:a", audio_codec]
            if audio_bitrate:
                args += ["-b:a", audio_bitrate]
        else:
            args += ["-c:a", "copy"]
        args += ["-map", "0:v:0", "-map", "1:a:0"]
        if extra_args:
            args += list(extra_args)
        args += [output]
        return args

    @staticmethod
    def build_remux_args(ffmpeg: str, input_path: str, output: str) -> list[str]:
        """Copy all streams into a different container without re-encoding."""
        return [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            input_path,
            "-c",
            "copy",
            output,
        ]

    @staticmethod
    def build_transcode_args(
        ffmpeg: str,
        input_path: str,
        output: str,
        *,
        video_codec: str | None = None,
        video_height: int | None = None,
        fps: float | None = None,
        video_bitrate: str | None = None,
        preset: str | None = None,
        audio_codec: str | None = None,
        audio_bitrate: str | None = None,
        crf: int | None = None,
        extra_args: list[str] | None = None,
    ) -> list[str]:
        """Decode and re-encode into a target codec/preset."""
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path]
        if video_codec:
            args += ["-c:v", video_codec]
        if video_height:
            # Scale while preserving aspect ratio; even dimensions keep codecs happy.
            args += ["-vf", f"scale=-2:{video_height}"]
        if fps:
            args += ["-r", str(fps)]
        if video_bitrate:
            args += ["-b:v", video_bitrate]
        if crf is not None:
            args += ["-crf", str(crf)]
        if preset:
            args += ["-preset", preset]
        if audio_codec:
            args += ["-c:a", audio_codec]
            if audio_bitrate:
                args += ["-b:a", audio_bitrate]
        if extra_args:
            args += list(extra_args)
        args += [output]
        return args

    @staticmethod
    def build_audio_extract_args(
        ffmpeg: str,
        input_path: str,
        output: str,
        *,
        audio_codec: str | None = None,
        audio_bitrate: str | None = None,
        stream_index: int = 0,
    ) -> list[str]:
        """Extract one audio stream, optionally re-encoding it."""
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path]
        if audio_codec:
            args += ["-c:a", audio_codec]
            if audio_bitrate:
                args += ["-b:a", audio_bitrate]
        else:
            args += ["-c:a", "copy"]
        args += ["-map", f"0:a:{stream_index}", output]
        return args

    @staticmethod
    def build_thumbnail_args(
        ffmpeg: str, input_path: str, output: str, at_seconds: float = 0.0
    ) -> list[str]:
        """Extract a single frame as a thumbnail."""
        return [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-ss",
            f"{max(0.0, at_seconds):.3f}",
            "-i",
            input_path,
            "-frames:v",
            "1",
            "-q:v",
            "3",
            output,
        ]

    @staticmethod
    def build_metadata_args(
        ffmpeg: str, input_path: str, output: str, metadata: dict[str, str]
    ) -> list[str]:
        """Remux while writing metadata tags."""
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path, "-c", "copy"]
        for key, value in metadata.items():
            args += ["-metadata", f"{key}={value}"]
        args += [output]
        return args

    # -- execution ----------------------------------------------------------

    def run(
        self,
        args: list[str],
        *,
        timeout: float | None = None,
        cancel_event: threading.Event | None = None,
        progress: ProgressCallback | None = None,
        total_duration: float | None = None,
        on_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> ProcessResult:
        """Run an FFmpeg command, returning its result.

        Args:
            args: The complete argument list, argv[0] being the executable.
            timeout: Optional wall-clock timeout in seconds.
            cancel_event: When set, the process is terminated promptly.
            progress: Callback invoked with ``(percent, speed, eta)``.
            total_duration: Source duration used to compute percent/ETA.
            on_start: Called with the started process, for cancellation wiring.
        """
        ffmpeg = self.binaries.ffmpeg_path()
        command = [ffmpeg, *[a for a in args[1:] if a is not None]]

        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                start_new_session=(os.name != "nt"),
            )
        except OSError as exc:
            raise MediaProcessError(f"Could not start FFmpeg: {exc}") from exc

        if on_start:
            on_start(process)

        stderr_chunks: list[bytes] = []
        captured = 0
        max_capture = 256 * 1024  # bounded stderr capture

        def _drain() -> None:
            nonlocal captured
            assert process.stderr is not None
            for line in process.stderr:
                if captured < max_capture:
                    stderr_chunks.append(line)
                    captured += len(line)
                if progress and total_duration:
                    _emit_progress(line, total_duration, progress)

        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()

        started = time.monotonic()
        killed = False
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    killed = True
                    self._terminate(process)
                    break
                if timeout is not None and (time.monotonic() - started) > timeout:
                    killed = True
                    self._terminate(process)
                    break
                if process.poll() is not None:
                    break
                time.sleep(0.05)
        finally:
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                self._terminate(process)
                stdout, stderr = process.communicate(timeout=5)

        reader.join(timeout=2)
        duration = time.monotonic() - started

        stderr_text = redact(b"".join(stderr_chunks).decode("utf-8", errors="replace"))
        stdout_text = (stdout or b"").decode("utf-8", errors="replace")

        if killed:
            raise MediaProcessError("FFmpeg was cancelled.", code="MEDIA_PROCESS_CANCELLED")

        return ProcessResult(
            returncode=process.returncode or 0,
            stdout=stdout_text,
            stderr=stderr_text,
            duration=duration,
            command=command,
        )

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes]) -> None:
        """Terminate the FFmpeg process and any children it spawned."""
        try:
            if os.name != "nt":
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            else:
                process.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(OSError):
                process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name != "nt":
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                else:
                    process.kill()
            except OSError:
                pass


def _emit_progress(line: bytes, total_duration: float, callback: ProgressCallback) -> None:
    """Parse an FFmpeg ``out_time_ms=`` progress line and invoke the callback."""
    text = line.decode("utf-8", errors="replace").strip()
    if "out_time_ms=" not in text:
        return
    fields = dict(_PROGRESS_RE.findall(text))
    out_time_ms = fields.get("out_time_ms")
    if out_time_ms is None:
        return
    # FFmpeg reports microseconds under the name out_time_ms in some builds.
    try:
        out_time = float(out_time_ms) / 1_000_000.0
    except ValueError:
        return
    percent = min(100.0, max(0.0, (out_time / total_duration) * 100.0)) if total_duration else 0.0
    speed_text = fields.get("speed")
    speed = None
    if speed_text:
        try:
            speed = float(speed_text.rstrip("x"))
        except ValueError:
            speed = None
    eta = None
    if speed and speed > 0 and total_duration:
        remaining = max(0.0, total_duration - out_time)
        eta = remaining / speed
    callback(percent, speed, eta)
