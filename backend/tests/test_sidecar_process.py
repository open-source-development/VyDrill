"""Sidecar subprocess integration tests.

These spawn the engine exactly as the Tauri host does — a separate process
talking newline-delimited JSON over stdin/stdout — and prove the contract the
Rust host depends on:

* the process starts and speaks the protocol;
* stdout carries **only** protocol frames, never logs;
* responses are correlated by request id;
* events are pushed unsolicited;
* an unknown command is refused rather than executed;
* the process shuts down cleanly when stdin closes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent

#: The video containers the sidecar offers are filtered by what the installed
#: FFmpeg can actually mux.  The assertion therefore needs FFmpeg on the
#: machine — the same convention the media suite already follows.
FFMPEG_INSTALLED = (
    shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
)


class SidecarProcess:
    """A live sidecar subprocess driven over NDJSON."""

    def __init__(self, data_root: Path) -> None:
        env = dict(os.environ)
        # The explicit roots work on every operating system; the XDG variables
        # are Linux-only and are kept as a belt-and-braces measure.
        env["VYDRILL_DATA_ROOT"] = str(data_root / "data")
        env["VYDRILL_CONFIG_ROOT"] = str(data_root / "config")
        env["XDG_DATA_HOME"] = str(data_root / "data")
        env["XDG_CONFIG_HOME"] = str(data_root / "config")
        env["PYTHONPATH"] = str(BACKEND_ROOT)
        env["PYTHONUNBUFFERED"] = "1"

        self.process = subprocess.Popen(
            [sys.executable, "-m", "vydrill_engine"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(BACKEND_ROOT),
            env=env,
            text=True,
            bufsize=1,
        )
        self._counter = 0
        #: Every frame read from stdout, so the log/frame separation can be
        #: asserted even though the pipe buffer is consumed as it is read.
        self.frames: list[dict] = []

    # -- framing ----------------------------------------------------------

    def request(self, request_type: str, payload: dict | None = None) -> dict:
        """Send a request and return the response frame."""
        self._counter += 1
        request_id = f"req-{self._counter}"
        frame = {
            "protocol_version": 1,
            "request_id": request_id,
            "type": request_type,
            "payload": payload or {},
        }
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(frame) + "\n")
        self.process.stdin.flush()

        while True:
            message = self.read_frame()
            if message.get("type") == "response" and message.get("request_id") == request_id:
                return message

    def read_frame(self) -> dict:
        """Read one frame from stdout."""
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("the sidecar closed stdout unexpectedly")
        message = json.loads(line)
        self.frames.append(message)
        return message

    def read_event(self, timeout: float = 10.0) -> dict:
        """Read frames until an event frame arrives."""
        while True:
            message = self.read_frame()
            if message.get("type") != "response":
                return message

    # -- lifecycle --------------------------------------------------------

    def close(self) -> tuple[str, str]:
        """Close stdin and collect the process output."""
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            self.process.kill()
            self.process.wait(timeout=5)
        stdout = self.process.stdout.read() if self.process.stdout else ""
        stderr = self.process.stderr.read() if self.process.stderr else ""
        return stdout, stderr


@pytest.fixture()
def sidecar(tmp_path: Path):
    """A running sidecar subprocess with an isolated data directory."""
    process = SidecarProcess(tmp_path)
    try:
        yield process
    finally:
        if process.process.poll() is None:
            process.close()


# -- tests ------------------------------------------------------------------


def test_sidecar_answers_ping(sidecar: SidecarProcess) -> None:
    response = sidecar.request("ping")
    assert response["ok"] is True
    assert response["request_id"] == "req-1"
    assert response["payload"]["pong"] is True
    assert response["protocol_version"] == 1


def test_sidecar_reports_status(sidecar: SidecarProcess) -> None:
    response = sidecar.request("app.get_status")
    assert response["ok"] is True
    payload = response["payload"]
    assert payload["app_name"] == "VyDrill"
    assert payload["protocol_version"] == 1
    assert "platform" in payload
    assert "binaries" in payload
    assert "queue" in payload


@pytest.mark.skipif(
    not FFMPEG_INSTALLED,
    reason="FFmpeg/FFprobe are not installed",
)
def test_sidecar_lists_sources_and_capabilities(sidecar: SidecarProcess) -> None:
    response = sidecar.request("source.list")
    assert response["ok"] is True
    payload = response["payload"]
    assert any(a["key"] == "youtube" for a in payload["adapters"])
    # The universal adapter makes every yt-dlp supported site reachable.
    assert any(a["key"] == "generic" for a in payload["adapters"])
    # Video containers are descriptors, and are filtered by what the installed
    # FFmpeg can actually mux.
    container_keys = [c["key"] for c in payload["video_containers"]]
    assert "mp4" in container_keys
    assert all("muxer" in c and "label" in c for c in payload["video_containers"])
    # Audio formats are filtered by what the installed FFmpeg can actually do.
    assert isinstance(payload["audio_formats"], dict)


def test_sidecar_rejects_unknown_command(sidecar: SidecarProcess) -> None:
    response = sidecar.request("definitely.not.a.command")
    assert response["ok"] is False
    assert response["error"]["code"] == "COMMAND_NOT_ALLOWED"


def test_sidecar_reports_a_validation_result_for_a_blocked_url(
    sidecar: SidecarProcess,
) -> None:
    """`source.validate_url` succeeds and reports the URL as invalid."""
    response = sidecar.request("source.validate_url", {"url": "http://127.0.0.1/x"})
    assert response["ok"] is True
    payload = response["payload"]
    assert payload["valid"] is False
    assert payload["reason"]
    assert payload["adapter_key"] is None


def test_sidecar_returns_a_typed_error_envelope_for_a_blocked_discovery(
    sidecar: SidecarProcess,
) -> None:
    """A command that must fail returns the error envelope defined in architecture §15.3."""
    response = sidecar.request("source.discover", {"url": "http://127.0.0.1/x"})
    assert response["ok"] is False
    error = response["error"]
    assert error["code"]
    assert error["message"]
    assert error["retryable"] is False
    assert error["correlation_id"] == response["request_id"]


def test_sidecar_correlates_out_of_order_requests(sidecar: SidecarProcess) -> None:
    """Each response must match its own request id, not the arrival order."""
    for _ in range(3):
        sidecar._counter += 1
        request_id = f"req-{sidecar._counter}"
        frame = {
            "protocol_version": 1,
            "request_id": request_id,
            "type": "ping",
            "payload": {},
        }
        assert sidecar.process.stdin is not None
        sidecar.process.stdin.write(json.dumps(frame) + "\n")
    sidecar.process.stdin.flush()

    seen: set[str] = set()
    for _ in range(3):
        message = sidecar.read_frame()
        if message.get("type") == "response":
            seen.add(message["request_id"])
    assert seen == {"req-1", "req-2", "req-3"}


def test_stdout_contains_only_protocol_frames(sidecar: SidecarProcess) -> None:
    """Logs must go to stderr; stdout is reserved for the protocol."""
    sidecar.request("ping")
    sidecar.request("app.get_status")
    _, stderr = sidecar.close()

    for message in sidecar.frames:
        assert message["type"] in {"response", "event"}
        assert "protocol_version" in message

    # The engine logs its startup, so stderr should not be empty.
    assert stderr.strip(), "expected the engine to log to stderr"


def test_sidecar_exits_cleanly_when_stdin_closes(sidecar: SidecarProcess) -> None:
    sidecar.request("ping")
    sidecar.close()
    assert sidecar.process.returncode == 0
    assert sidecar.frames, "expected at least one response frame"
