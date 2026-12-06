"""Runtime FFmpeg capability discovery (architecture §6.4).

The UI must never offer an option the installed FFmpeg build cannot execute.
Capabilities are probed once at startup and refreshed on demand.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..platform.binaries import BinaryManager
from ..platform.text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS

#: How long the test signal lasts. It has to be long enough for the
#: container's own overhead not to drown the measured bitrate.
PROBE_DURATION_SECONDS = 0.5

#: How much bigger a rung has to be than the one below it to count as a
#: genuine improvement. Encoders that have reached their ceiling produce
#: the same file whatever rate is asked for, and this is what tells the two
#: apart.
PROBE_IMPROVEMENT_RATIO = 1.02

#: Default total budget for one capability probe when no explicit deadline is
#: supplied. The budget covers the version query and every capability table.
DEFAULT_CAPABILITY_PROBE_TIMEOUT_SECONDS = 30.0

#: A monotonic clock. Tests can supply a deterministic replacement.
Clock = Callable[[], float]

#: A subprocess runner. The keyword arguments mirror :func:`subprocess.run`.
CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

#: A thread constructor. Tests can supply a lightweight fake.
ThreadFactory = Callable[..., threading.Thread]


class _ProbeDeadlineError(Exception):
    """Raised before a subprocess is started because the budget is exhausted."""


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
    #: The highest bitrate each audio encoder actually delivers, in kbps.
    #: Measured rather than assumed: an encoder that has reached its
    #: ceiling ignores a higher request, and a format that cannot carry the
    #: rate must not be offered at it.
    audio_bitrates: dict[str, int] = field(default_factory=dict)
    available: bool = False
    error: str | None = None

    def has_encoder(self, name: str) -> bool:
        return name.lower() in self.encoders

    def has_muxer(self, name: str) -> bool:
        return name.lower() in self.muxers

    def audio_ceiling(self, encoder: str | None) -> int | None:
        """The highest bitrate an encoder delivers, when it is known."""
        if not encoder:
            return None
        return self.audio_bitrates.get(encoder.lower())

    def to_dict(self, include_bitrates: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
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
        if include_bitrates:
            payload["audio_bitrates"] = dict(self.audio_bitrates)
        return payload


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


def probe_capabilities(
    binaries: BinaryManager,
    *,
    timeout: float = DEFAULT_CAPABILITY_PROBE_TIMEOUT_SECONDS,
    deadline: float | None = None,
    clock: Clock | None = None,
    runner: CommandRunner | None = None,
) -> CapabilitySnapshot:
    """Query FFmpeg and FFprobe for their supported features.

    Every subprocess timeout is derived from one absolute deadline rather
    than receiving a fresh timeout of its own. A caller that follows this
    probe with optional audio calibration can pass the same deadline to
    :func:`probe_audio_bitrates`, so the complete startup probe remains
    bounded by one budget.

    Args:
        binaries: The resolver for the FFmpeg and FFprobe executables.
        timeout: Total budget used when ``deadline`` is not supplied.
        deadline: An absolute :func:`time.monotonic` deadline. When present,
            it takes precedence over ``timeout``.
        clock: Monotonic clock, primarily useful for deterministic tests.
        runner: Optional subprocess runner used by the probe.

    Returns:
        The discovered snapshot. If the budget expires, any capability tables
        that already answered are retained and ``error`` describes the
        timeout.
    """
    clock = clock or time.monotonic
    effective_deadline = _resolve_deadline(deadline, timeout, clock)
    snapshot = CapabilitySnapshot()

    try:
        ffmpeg_path = binaries.ffmpeg_path()
        ffprobe_path = binaries.ffprobe_path()
    except Exception as exc:
        snapshot.error = str(exc)
        return snapshot

    remaining = _remaining(effective_deadline, clock)
    if remaining <= 0:
        return _capability_timeout_snapshot(snapshot)

    try:
        version_out = _run(
            [ffmpeg_path, "-version"],
            timeout=remaining,
            runner=runner,
        )
    except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
        return _capability_timeout_snapshot(snapshot)
    except (OSError, subprocess.SubprocessError) as exc:
        snapshot.error = f"Could not query FFmpeg: {exc}"
        return snapshot

    version_text = version_out.stdout or version_out.stderr or ""
    if isinstance(version_text, bytes):
        version_text = version_text.decode("utf-8", errors="replace")
    first_line = version_text.splitlines()
    snapshot.version = first_line[0].strip() if first_line else None
    match = _FFMPEG_VERSION_RE.search(version_text)
    if match:
        snapshot.version = f"ffmpeg {match.group(1)}"
    config_match = _CONFIG_RE.search(version_text)
    snapshot.configuration = config_match.group(1).strip() if config_match else None

    queries = (
        ("encoders", [ffmpeg_path, "-hide_banner", "-encoders"]),
        ("decoders", [ffmpeg_path, "-hide_banner", "-decoders"]),
        ("muxers", [ffmpeg_path, "-hide_banner", "-muxers"]),
        ("demuxers", [ffmpeg_path, "-hide_banner", "-demuxers"]),
        ("filters", [ffmpeg_path, "-hide_banner", "-filters"]),
    )
    for attribute, command in queries:
        try:
            values = _parse_capabilities(
                command,
                deadline=effective_deadline,
                clock=clock,
                runner=runner,
            )
        except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
            return _capability_timeout_snapshot(snapshot)
        setattr(snapshot, attribute, values)

    # FFprobe gives us the demuxer list too; use it as a cross-check.
    try:
        probe_demuxers = _parse_capabilities(
            [ffprobe_path, "-hide_banner", "-demuxers"],
            deadline=effective_deadline,
            clock=clock,
            runner=runner,
        )
    except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
        return _capability_timeout_snapshot(snapshot)
    snapshot.demuxers |= probe_demuxers

    snapshot.available = bool(snapshot.encoders or snapshot.muxers)
    return snapshot


def _resolve_deadline(deadline: float | None, timeout: float, clock: Clock) -> float:
    """Return the absolute deadline for a bounded probe."""
    if deadline is not None:
        return float(deadline)
    return clock() + max(0.0, float(timeout))


def _remaining(deadline: float, clock: Clock) -> float:
    """Return the non-negative time left before ``deadline``."""
    return max(0.0, deadline - clock())


def _capability_timeout_snapshot(snapshot: CapabilitySnapshot) -> CapabilitySnapshot:
    """Mark a snapshot as partial or unavailable after a timeout."""
    snapshot.available = bool(snapshot.encoders or snapshot.muxers)
    if snapshot.available:
        snapshot.error = "FFmpeg capability probing timed out; the snapshot is partial."
    else:
        snapshot.error = "FFmpeg capability probing timed out before any capabilities were found."
    return snapshot


def _run(
    cmd: list[str],
    timeout: float,
    *,
    runner: CommandRunner | None = None,
) -> subprocess.CompletedProcess[str]:
    run = runner or subprocess.run
    return run(
        cmd,
        capture_output=True,
        encoding=TOOL_OUTPUT_ENCODING,
        errors=TOOL_OUTPUT_ERRORS,
        timeout=timeout,
        check=False,
    )


def probe_audio_bitrates(
    ffmpeg_path: str,
    ladders: dict[str, dict[str, Any]],
    *,
    timeout: float = DEFAULT_CAPABILITY_PROBE_TIMEOUT_SECONDS,
    deadline: float | None = None,
    advertised_encoders: set[str] | None = None,
    clock: Clock | None = None,
    runner: CommandRunner | None = None,
    thread_factory: ThreadFactory | None = None,
) -> dict[str, int]:
    """Measure the highest bitrate each audio encoder really delivers.

    An encoder's advertised ceiling is not the same as what it produces.
    FFmpeg's own AAC encoder, for instance, accepts any rate but stops at
    roughly 250 kbps, and ``libvorbis`` refuses a rate its build cannot
    reach. Offering a bitrate the build cannot deliver would produce a file
    that does not match its label, so the ceiling is **measured**: a short
    noise signal is encoded at each rate, and the size of the result says
    how much was really written.

    The ladder is walked from the bottom upwards. A rung counts as a
    genuine step up only when the file it produces is measurably bigger
    than the one below it — which is exactly how an encoder that has reached
    its ceiling is told apart from one that still has room.

    Args:
        ffmpeg_path: The FFmpeg binary to use.
        ladders: ``{encoder: {"muxer": ..., "rates": [...]}}``. The muxer
            is the container the probe writes into; it does not affect the
            encoder's own ceiling.
        timeout: Total budget used when ``deadline`` is not supplied.
        deadline: An absolute :func:`time.monotonic` deadline shared with the
            capability-table probe.
        advertised_encoders: When supplied, only ladders for these encoders
            are measured.
        clock: Monotonic clock, primarily useful for deterministic tests.
        runner: Optional subprocess runner used by the probe.
        thread_factory: Optional thread constructor used by the probe.

    Returns:
        ``{encoder: highest kbps}`` for the encoders that answered. When the
        deadline expires, measurements that completed before it are returned
        as a partial result.
    """
    clock = clock or time.monotonic
    effective_deadline = _resolve_deadline(deadline, timeout, clock)
    results: dict[str, int] = {}
    lock = threading.Lock()

    if advertised_encoders is not None:
        allowed = {encoder.lower() for encoder in advertised_encoders}
        ladders = {
            encoder: spec
            for encoder, spec in ladders.items()
            if encoder.lower() in allowed
        }
    if not ladders or _remaining(effective_deadline, clock) <= 0:
        return {}

    def _probe_one(encoder: str, spec: dict[str, Any]) -> None:
        rates = [int(rate) for rate in spec.get("rates", [])]
        muxer = str(spec.get("muxer") or "")
        if not rates or not muxer:
            return

        ceiling: int | None = None
        measured = 0
        for rate in rates:
            remaining = _remaining(effective_deadline, clock)
            if remaining <= 0:
                break
            try:
                achieved = _measure_bitrate(
                    ffmpeg_path,
                    encoder,
                    muxer,
                    rate,
                    remaining,
                    deadline=effective_deadline,
                    clock=clock,
                    runner=runner,
                )
            except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
                # Keep a rung that completed before the shared deadline. The
                # encoder's result is partial, but it is still useful.
                break
            if achieved is None:
                # The encoder refused the rate outright.
                break
            if ceiling is None or achieved > measured * PROBE_IMPROVEMENT_RATIO:
                ceiling = rate
                measured = achieved
            else:
                # Asking for more produced no more: the encoder has reached
                # its ceiling.
                break

        if ceiling is not None:
            with lock:
                results[encoder.lower()] = ceiling

    factory = thread_factory or threading.Thread
    threads = [
        factory(
            target=_probe_one,
            args=(encoder, spec),
            name=f"vydrill-bitrate-{encoder}",
            daemon=True,
        )
        for encoder, spec in ladders.items()
    ]
    for thread in threads:
        thread.start()

    # Every worker is joined against the same absolute deadline. Recalculating
    # the remaining time for each join prevents the first slow worker from
    # granting every later worker a fresh timeout.
    for thread in threads:
        thread.join(timeout=_remaining(effective_deadline, clock))

    with lock:
        return dict(results)


def _measure_bitrate(
    ffmpeg_path: str,
    encoder: str,
    muxer: str,
    rate: int,
    timeout: float,
    *,
    deadline: float | None = None,
    clock: Clock | None = None,
    runner: CommandRunner | None = None,
) -> int | None:
    """Encode a short signal at ``rate`` and report what came out, in kbps."""
    clock = clock or time.monotonic
    remaining = _remaining(deadline, clock) if deadline is not None else timeout
    if remaining <= 0:
        raise _ProbeDeadlineError
    subprocess_timeout = min(timeout, remaining) if deadline is not None else timeout

    with tempfile.TemporaryDirectory(prefix="vydrill-bitrate-") as folder:
        target = Path(folder) / "probe.bin"
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            (
                f"anoisesrc=duration={PROBE_DURATION_SECONDS}"
                f":color=pink:sample_rate=48000"
            ),
            "-ac",
            "2",
            "-c:a",
            encoder,
            "-b:a",
            f"{rate}k",
            "-f",
            muxer,
            "-y",
            str(target),
        ]
        try:
            result = _run(command, timeout=subprocess_timeout, runner=runner)
        except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
            raise
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        try:
            size = target.stat().st_size
        except OSError:
            return None
        if size <= 0:
            return None
        return int(size * 8 / PROBE_DURATION_SECONDS / 1000)


def _parse_capabilities(
    cmd: list[str],
    *,
    timeout: float = DEFAULT_CAPABILITY_PROBE_TIMEOUT_SECONDS,
    deadline: float | None = None,
    clock: Clock | None = None,
    runner: CommandRunner | None = None,
) -> set[str]:
    """Parse the capability table printed by an ``ffmpeg -<kind>s`` command."""
    clock = clock or time.monotonic
    effective_deadline = _resolve_deadline(deadline, timeout, clock)
    remaining = _remaining(effective_deadline, clock)
    if remaining <= 0:
        raise _ProbeDeadlineError

    try:
        result = _run(cmd, timeout=remaining, runner=runner)
    except (subprocess.TimeoutExpired, TimeoutError, _ProbeDeadlineError):
        raise
    except (OSError, subprocess.SubprocessError):
        return set()

    output = result.stdout or ""
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")

    names: set[str] = set()
    for line in output.splitlines():
        match = _CAPABILITY_RE.match(line)
        if not match:
            continue
        name = match.group("name").strip().lower()
        # Skip the legend rows (``V..... = Video``) and separator lines.
        if not name or name in {"=", "--"} or name.startswith("-"):
            continue
        names.add(name)
    return names
