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

#: Matches the ``out_time=HH:MM:SS.micro`` field of FFmpeg's progress report.
_OUT_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2}(?:\.\d+)?)$")

#: The arguments that make FFmpeg report its progress.
#:
#: FFmpeg only writes the progress lines when it is asked to, and it writes
#: them to **stdout** — the diagnostics go to stderr. Without these
#: arguments a conversion runs to completion while reporting nothing at
#: all, and the queue shows a job that sits at zero percent and looks
#: stuck.
PROGRESS_ARGS: tuple[str, ...] = ("-progress", "pipe:1", "-nostats")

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


#: The loudness target the streaming services normalise to, in LUFS.
#:
#: -14 LUFS with a true peak of -1.5 dBTP is what YouTube, Spotify and the
#: other streaming platforms aim for, so a normalised file sits at the same
#: level as everything else the user listens to.
LOUDNESS_TARGET = "I=-14:TP=-1.5:LRA=11"


def audio_filter_for(enhance: str | None) -> str | None:
    """Return the FFmpeg filter chain for the chosen audio enhancement.

    ``"normalise"`` levels the loudness to the streaming target, so a quiet
    recording and a loud one end up at the same volume. The audio is
    re-encoded for it, which the caller already does when a format is chosen.
    """
    if not enhance:
        return None
    key = enhance.strip().lower()
    if key == "normalise":
        return f"loudnorm={LOUDNESS_TARGET}"
    raise MediaProcessError(
        f"Unknown audio enhancement: {enhance}",
        code="INPUT_INVALID_OPTION",
    )


def bitrate_argument(bitrate: str | None) -> str | None:
    """Turn a bitrate into the form FFmpeg understands.

    The catalogue keeps the rates as plain numbers — ``"320"`` means 320
    kbps, because that is what the interface shows. FFmpeg, on the other
    hand, reads a bare number as **bits per second**: ``-b:a 320`` asks for
    320 bits per second, not 320 kbps, and every encoder quietly clamps
    that to its own minimum. The unit is therefore added here, once, so
    that the rate the user picked is the rate that is encoded.
    """
    if bitrate is None:
        return None
    text = str(bitrate).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return f"{text}k"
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
            rate = bitrate_argument(audio_bitrate)
            if rate:
                args += ["-b:a", rate]
        else:
            args += ["-c:a", "copy"]
        args += ["-map", "0:v:0", "-map", "1:a:0"]
        if extra_args:
            args += list(extra_args)
        args += PROGRESS_ARGS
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
            *PROGRESS_ARGS,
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
        audio_filter: str | None = None,
        crf: int | None = None,
        pixel_format: str | None = None,
        extra_args: list[str] | None = None,
    ) -> list[str]:
        """Decode and re-encode into a target codec/preset.

        ``audio_filter`` is an FFmpeg filter chain applied to the audio
        before it is written — the loudness normaliser, for example. A
        filter cannot be applied to a copied stream, so the caller has to
        name an encoder when one is used.
        """
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path]
        if video_codec:
            args += ["-c:v", video_codec]
        if pixel_format:
            args += ["-pix_fmt", pixel_format]
        if video_height:
            # Scale while preserving aspect ratio; even dimensions keep codecs happy.
            args += ["-vf", f"scale=-2:{video_height}"]
        if fps:
            args += ["-r", str(fps)]
        if video_bitrate:
            rate = bitrate_argument(video_bitrate)
            if rate:
                args += ["-b:v", rate]
        if crf is not None:
            args += ["-crf", str(crf)]
        if preset:
            args += ["-preset", preset]
        if audio_codec:
            args += ["-c:a", audio_codec]
            rate = bitrate_argument(audio_bitrate)
            if rate:
                args += ["-b:a", rate]
        if audio_filter:
            args += ["-af", audio_filter]
        if extra_args:
            args += list(extra_args)
        args += PROGRESS_ARGS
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
        audio_filter: str | None = None,
    ) -> list[str]:
        """Extract one audio stream, optionally re-encoding it.

        ``audio_filter`` is an FFmpeg filter chain applied to the audio
        before it is written — the loudness normaliser, for example.
        """
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path]
        if audio_codec:
            args += ["-c:a", audio_codec]
            rate = bitrate_argument(audio_bitrate)
            if rate:
                args += ["-b:a", rate]
        else:
            args += ["-c:a", "copy"]
        if audio_filter:
            args += ["-af", audio_filter]
        args += ["-map", f"0:a:{stream_index}"]
        args += PROGRESS_ARGS
        args += [output]
        return args

    @staticmethod
    def build_audio_enhance_args(
        ffmpeg: str,
        input_path: str,
        output: str,
        *,
        audio_codec: str | None = None,
        audio_bitrate: str | None = None,
        audio_filter: str | None = None,
        audio_sample_rate: int | None = None,
    ) -> list[str]:
        """Re-encode the audio of a file and leave its picture untouched.

        This is what turns a downloaded video into one that sounds the way
        the user asked for: the audio is levelled to the streaming target
        and carried at the rate that was chosen, while the video is copied
        over byte for byte — re-encoding the picture as well would cost a
        great deal of time and lose quality for nothing.

        A filter cannot be applied to a copied stream, so asking for one
        means the audio is re-encoded even when no codec was named.

        ``audio_sample_rate`` keeps the rate the source carried. The
        loudness filter measures the true peak at a very high rate and
        leaves its output there, so without this the file would carry
        audio at twice the rate it had — which costs bandwidth and adds
        nothing at all.
        """
        args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", input_path]
        args += ["-c:v", "copy"]
        if audio_codec:
            args += ["-c:a", audio_codec]
            rate = bitrate_argument(audio_bitrate)
            if rate:
                args += ["-b:a", rate]
        elif audio_filter:
            # The filter needs a stream to work on, so the audio is
            # re-encoded even though no codec was named.
            args += ["-c:a", "aac"]
            rate = bitrate_argument(audio_bitrate)
            if rate:
                args += ["-b:a", rate]
        else:
            args += ["-c:a", "copy"]
        if audio_filter:
            args += ["-af", audio_filter]
        if audio_sample_rate and audio_sample_rate > 0:
            args += ["-ar", str(int(audio_sample_rate))]
        args += PROGRESS_ARGS
        args += [output]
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
        stdout_chunks: list[bytes] = []
        captured = 0
        max_capture = 256 * 1024  # bounded stderr capture

        def _drain() -> None:
            nonlocal captured
            assert process.stderr is not None
            for line in process.stderr:
                if captured < max_capture:
                    stderr_chunks.append(line)
                    captured += len(line)

        def _drain_progress() -> None:
            """Read the progress FFmpeg writes to stdout.

            The progress lines are on stdout because FFmpeg was asked to put
            them there (``-progress pipe:1``); stderr carries the
            diagnostics instead. A conversion that never reports its
            progress looks like a job that has hung.

            The pipe is drained even when nobody is listening: a pipe that
            nobody reads fills up, and then FFmpeg stops writing.
            """
            assert process.stdout is not None
            # The reader is stateful: FFmpeg writes one field per line, so
            # the speed and the elapsed time have to be put together by
            # hand before the time remaining can be worked out.
            reader_state = (
                ProgressReader(total_duration, progress)
                if progress is not None and total_duration
                else None
            )
            for line in process.stdout:
                if len(stdout_chunks) < 4096:
                    stdout_chunks.append(line)
                if reader_state is not None:
                    reader_state.feed(line)

        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()
        progress_reader = threading.Thread(target=_drain_progress, daemon=True)
        progress_reader.start()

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
            # The process has stopped, so both pipes reach their end and the
            # drain threads finish on their own. They are given a moment to
            # do so before the streams are closed under them.
            reader.join(timeout=5)
            progress_reader.join(timeout=5)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    with contextlib.suppress(Exception):
                        stream.close()

        duration = time.monotonic() - started

        stderr_text = redact(b"".join(stderr_chunks).decode("utf-8", errors="replace"))
        stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")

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
    """Parse one FFmpeg progress line and invoke the callback.

    .. deprecated::
        Use :class:`ProgressReader` instead. FFmpeg writes **one field per
        line**, so the speed and the elapsed time arrive in different lines
        and have to be remembered together — this function only ever saw the
        line that carried the elapsed time, which is why the estimate of the
        time remaining was never worked out.
    """
    reader = ProgressReader(total_duration, callback)
    reader.feed(line)


class ProgressReader:
    """Turn FFmpeg's progress report into ``(percent, speed, eta)`` updates.

    FFmpeg writes **one field per line**:

    .. code-block:: text

        out_time_ms=5990748
        out_time=00:00:05.990748
        speed=24.7x
        progress=continue

    The elapsed time and the speed therefore never arrive together, and the
    speed is the one that is needed to work out how much is left. The reader
    therefore remembers the speed it has seen and uses it for the estimate —
    without it, a conversion reports its progress but never says how long it
    will take, and the queue shows an ETA of "Calculating" for the whole run.

    Two quirks of the report are handled here:

    * ``out_time_ms`` carries **microseconds**, despite its name. FFmpeg
      writes the same number under ``out_time_us``.
    * the first report of a run says ``N/A`` for every field, because nothing
      has been written yet. Those lines are ignored rather than mistaken for
      a zero.
    """

    def __init__(self, total_duration: float, callback: ProgressCallback) -> None:
        self.total_duration = total_duration or 0.0
        self.callback = callback
        #: The last speed FFmpeg reported, in multiples of real time.
        self.speed: float | None = None
        #: The last elapsed time, in seconds.
        self.out_time: float | None = None

    def feed(self, raw: bytes | str) -> None:
        """Take one line of the progress report and report what it means."""
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", errors="replace").strip()
        else:
            text = raw.strip()
        if not text or "=" not in text:
            return

        key, _, value = text.partition("=")
        key = key.strip()
        value = value.strip()

        if key == "speed":
            self._read_speed(value)
            # The speed arrives after the elapsed time of the same block, so
            # reporting here gives the freshest estimate of the time left.
            self._report()
            return
        if key in ("out_time_us", "out_time_ms"):
            self._read_microseconds(value)
        elif key == "out_time":
            self._read_clock(value)

        self._report()

    # -- field readers -------------------------------------------------------

    def _read_speed(self, value: str) -> None:
        """Remember the speed, which arrives on a line of its own."""
        if not value or value.upper() == "N/A":
            return
        try:
            speed = float(value.rstrip("x").strip())
        except ValueError:
            return
        if speed > 0:
            self.speed = speed

    def _read_microseconds(self, value: str) -> None:
        """Read the elapsed time, which FFmpeg reports in microseconds."""
        if not value or value.upper() == "N/A":
            return
        try:
            micros = float(value)
        except ValueError:
            return
        self.out_time = micros / 1_000_000.0

    def _read_clock(self, value: str) -> None:
        """Read the elapsed time from the ``HH:MM:SS.micro`` form."""
        if not value or value.upper() == "N/A":
            return
        match = _OUT_TIME_RE.match(value)
        if match is None:
            return
        hours, minutes, seconds = match.groups()
        self.out_time = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    # -- reporting -----------------------------------------------------------

    def _report(self) -> None:
        """Tell the caller how far the work has got, and how long is left."""
        if self.out_time is None:
            return

        percent = 0.0
        if self.total_duration > 0:
            percent = min(100.0, max(0.0, (self.out_time / self.total_duration) * 100.0))

        eta: float | None = None
        if self.speed and self.speed > 0 and self.total_duration > 0:
            remaining = max(0.0, self.total_duration - self.out_time)
            eta = remaining / self.speed

        self.callback(percent, self.speed, eta)
