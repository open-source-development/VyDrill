"""Fast regression tests for the bounded capability-probing startup."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest

from vydrill_engine.application import bootstrap
from vydrill_engine.media.capabilities import (
    CapabilitySnapshot,
    probe_audio_bitrates,
    probe_capabilities,
)
from vydrill_engine.media.formats import advertised_audio_bitrate_ladders


class FakeBinaries:
    """A binary resolver that never launches a real executable."""

    def ffmpeg_path(self) -> str:
        return "/fake/ffmpeg"

    def ffprobe_path(self) -> str:
        return "/fake/ffprobe"


class FakeClock:
    """A monotonic clock whose value is controlled by the test."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeThread:
    """A thread double that records the timeout granted to each join."""

    join_timeouts: ClassVar[list[float | None]] = []

    def __init__(
        self,
        *,
        target,
        args,
        name: str,
        daemon: bool,
        clock: FakeClock,
        blocked: bool,
    ) -> None:
        self.target = target
        self.args = args
        self.name = name
        self.daemon = daemon
        self.clock = clock
        self.blocked = blocked
        self.alive = False

    def start(self) -> None:
        if self.blocked:
            self.alive = True
            return
        self.target(*self.args)

    def join(self, timeout: float | None = None) -> None:
        self.join_timeouts.append(timeout)
        self.clock.now += timeout or 0.0

    def is_alive(self) -> bool:
        return self.alive


def _completed(command: list[str], stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")


def test_capability_subprocess_timeouts_use_the_remaining_budget() -> None:
    """Each table command receives only the time left in the shared budget."""
    clock = FakeClock()
    timeouts: list[float] = []

    def runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        timeouts.append(float(kwargs["timeout"]))
        clock.now += 0.25
        if "-version" in command:
            return _completed(command, "ffmpeg version 7.0\nconfiguration: --fake\n")
        if "-encoders" in command:
            return _completed(command, " V..... aac\n")
        if "-muxers" in command:
            return _completed(command, " E mp4\n")
        return _completed(command)

    snapshot = probe_capabilities(
        FakeBinaries(),
        timeout=2.0,
        clock=clock,
        runner=runner,
    )

    assert snapshot.available
    assert snapshot.encoders == {"aac"}
    assert timeouts[0] == pytest.approx(2.0)
    assert timeouts == sorted(timeouts, reverse=True)
    assert all(0.0 < timeout <= 2.0 for timeout in timeouts)
    assert sum(0.25 for _ in timeouts) <= 2.0


def test_capability_timeout_keeps_the_partial_snapshot() -> None:
    """A timeout after the encoder table leaves the useful partial data."""

    def runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "-version" in command:
            return _completed(command, "ffmpeg version 7.0\n")
        if "-encoders" in command:
            return _completed(command, " V..... aac\n")
        raise subprocess.TimeoutExpired(command, float(kwargs["timeout"]))

    snapshot = probe_capabilities(
        FakeBinaries(),
        timeout=2.0,
        clock=FakeClock(),
        runner=runner,
    )

    assert snapshot.available
    assert snapshot.encoders == {"aac"}
    assert snapshot.decoders == set()
    assert snapshot.error is not None
    assert "timed out" in snapshot.error
    assert "partial" in snapshot.error


def test_capability_timeout_before_any_table_returns_an_unavailable_snapshot() -> None:
    """A timeout with no answers must not claim that FFmpeg is available."""

    def runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, float(kwargs["timeout"]))

    snapshot = probe_capabilities(
        FakeBinaries(),
        timeout=2.0,
        clock=FakeClock(),
        runner=runner,
    )

    assert not snapshot.available
    assert snapshot.error is not None
    assert "timed out" in snapshot.error


def test_audio_workers_filter_encoders_and_join_against_one_deadline() -> None:
    """Unadvertised encoders are skipped and joins never restart the budget."""
    clock = FakeClock()
    FakeThread.join_timeouts = []
    probed_encoders: list[str] = []

    def runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        encoder = command[command.index("-c:a") + 1]
        probed_encoders.append(encoder)
        # A constant size makes the second rung stop the ladder after the
        # first, while still exercising the real file-size measurement path.
        Path(command[-1]).write_bytes(b"x" * 1000)
        return _completed(command)

    def thread_factory(**kwargs: Any) -> FakeThread:
        encoder = kwargs["args"][0]
        return FakeThread(
            **kwargs,
            clock=clock,
            blocked=encoder == "libopus",
        )

    ladders = {
        "libopus": {"muxer": "opus", "rates": [64, 96]},
        "aac": {"muxer": "ipod", "rates": [128, 192]},
        "libmp3lame": {"muxer": "mp3", "rates": [128, 192]},
    }
    measured = probe_audio_bitrates(
        "/fake/ffmpeg",
        ladders,
        timeout=2.0,
        clock=clock,
        runner=runner,
        thread_factory=thread_factory,
        advertised_encoders={"libopus", "aac"},
    )

    assert measured == {"aac": 128}
    assert set(probed_encoders) == {"aac"}
    assert FakeThread.join_timeouts == [pytest.approx(2.0), pytest.approx(0.0)]
    assert clock.now <= 2.0


def test_audio_timeout_keeps_a_rate_completed_before_the_timeout() -> None:
    """A timed-out ladder still reports the last rung that really answered."""
    clock = FakeClock()
    calls = 0

    def runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise subprocess.TimeoutExpired(command, float(kwargs["timeout"]))
        Path(command[-1]).write_bytes(b"x" * 1000)
        return _completed(command)

    def thread_factory(**kwargs: Any) -> FakeThread:
        return FakeThread(**kwargs, clock=clock, blocked=False)

    measured = probe_audio_bitrates(
        "/fake/ffmpeg",
        {"aac": {"muxer": "ipod", "rates": [128, 192]}},
        timeout=2.0,
        clock=clock,
        runner=runner,
        thread_factory=thread_factory,
    )

    assert measured == {"aac": 128}


def test_only_advertised_encoders_have_bitrate_ladders() -> None:
    """Absent encoders are removed before any calibration subprocess starts."""
    snapshot = CapabilitySnapshot(
        available=True,
        encoders={"aac", "libopus"},
        muxers={"ipod", "opus"},
    )

    ladders = advertised_audio_bitrate_ladders(snapshot)

    assert set(ladders) == {"aac", "libopus"}


def test_runtime_probe_shares_one_deadline_with_audio_calibration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The table and calibration receive the exact same absolute deadline."""
    captured: dict[str, Any] = {}
    snapshot = CapabilitySnapshot(
        available=True,
        encoders={"aac"},
        muxers={"ipod"},
    )

    def fake_table_probe(_binaries: Any, *, deadline: float) -> CapabilitySnapshot:
        captured["table_deadline"] = deadline
        return snapshot

    def fake_audio_probe(
        _ffmpeg_path: str,
        ladders: dict[str, dict[str, Any]],
        *,
        deadline: float,
    ) -> dict[str, int]:
        captured["audio_deadline"] = deadline
        captured["ladders"] = ladders
        return {"aac": 128}

    monkeypatch.setattr(bootstrap, "probe_capabilities", fake_table_probe)
    monkeypatch.setattr(bootstrap, "probe_audio_bitrates", fake_audio_probe)
    deadline = time.monotonic() + 30.0

    result = bootstrap._probe_runtime_capabilities(FakeBinaries(), deadline=deadline)

    assert captured["table_deadline"] == deadline
    assert captured["audio_deadline"] == deadline
    assert set(captured["ladders"]) == {"aac"}
    assert result.audio_bitrates == {"aac": 128}


def test_android_startup_probe_has_a_twelve_second_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android keeps capability discovery within the requested startup window."""
    monkeypatch.setattr(bootstrap, "detect_platform", lambda: "android")

    budget = bootstrap._capability_probe_budget_seconds()

    assert 10.0 <= budget <= 15.0
    assert budget == bootstrap.ANDROID_CAPABILITY_PROBE_BUDGET_SECONDS

    monkeypatch.setattr(bootstrap, "detect_platform", lambda: "linux")
    desktop_budget = bootstrap._capability_probe_budget_seconds()
    assert budget * 2 <= desktop_budget


def test_runtime_probe_failure_does_not_abort_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected capability-probe failure is reported as unavailable."""

    def fail_probe(_binaries: Any, *, deadline: float) -> CapabilitySnapshot:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(bootstrap, "probe_capabilities", fail_probe)

    result = bootstrap._probe_runtime_capabilities(
        FakeBinaries(),
        deadline=time.monotonic() + 30.0,
    )

    assert not result.available
    assert result.error is not None
    assert "probe exploded" in result.error
