"""End-to-end test of the sidecar protocol.

This spawns the real engine as a subprocess and speaks the same
newline-delimited JSON protocol the Tauri host uses. It verifies that the
process starts, answers commands on stdout, keeps stdout free of log noise,
and shuts down cleanly when stdin closes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="The sidecar protocol test uses POSIX process semantics",
)


class SidecarClient:
    """A minimal client for the sidecar's NDJSON protocol."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self._counter = 0

    def request(self, command: str, payload: dict | None = None, timeout: float = 30.0) -> dict:
        self._counter += 1
        request_id = f"test-{self._counter}"
        frame = {
            "protocol_version": 1,
            "request_id": request_id,
            "type": command,
            "payload": payload or {},
        }
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(frame).encode("utf-8") + b"\n")
        self.process.stdin.flush()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            assert self.process.stdout is not None
            line = self.process.stdout.readline()
            if not line:
                raise AssertionError("the sidecar closed stdout before responding")
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            message = json.loads(text)
            if message.get("request_id") == request_id:
                return message
        raise AssertionError(f"timed out waiting for a response to {command}")


@pytest.fixture()
def sidecar(tmp_path: Path):
    """Start the engine sidecar with an isolated data directory."""
    env = dict(os.environ)
    env["VYDRILL_PORTABLE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VYDRILL_DATA_ROOT"] = str(tmp_path / "data")
    env["VYDRILL_CONFIG_ROOT"] = str(tmp_path / "config")

    process = subprocess.Popen(
        [sys.executable, "-m", "vydrill_engine"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    client = SidecarClient(process)
    try:
        yield client
    finally:
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=15)
        except Exception:
            process.kill()


def test_ping(sidecar: SidecarClient) -> None:
    response = sidecar.request("ping")
    assert response["ok"] is True
    assert response["payload"]["pong"] is True
    assert response["protocol_version"] == 1


def test_status(sidecar: SidecarClient) -> None:
    response = sidecar.request("app.get_status")
    assert response["ok"] is True
    payload = response["payload"]
    assert payload["app_name"] == "VyDrill"
    assert payload["tagline"] == "From Stream to Storage"
    assert payload["protocol_version"] == 1
    assert "platform" in payload
    assert "binaries" in payload


def test_unknown_command_is_rejected(sidecar: SidecarClient) -> None:
    response = sidecar.request("definitely.not.a.command")
    assert response["ok"] is False
    assert response["error"]["code"] == "COMMAND_NOT_ALLOWED"
    assert response["error"]["retryable"] is False


def test_settings_roundtrip(sidecar: SidecarClient) -> None:
    response = sidecar.request("settings.get")
    assert response["ok"] is True
    assert "theme" in response["payload"]["settings"]

    response = sidecar.request("settings.update", {"settings": {"theme": "dark"}})
    assert response["ok"] is True
    assert response["payload"]["settings"]["theme"] == "dark"

    response = sidecar.request("settings.get")
    assert response["payload"]["settings"]["theme"] == "dark"


def test_rejects_unknown_setting(sidecar: SidecarClient) -> None:
    response = sidecar.request("settings.update", {"settings": {"not_a_real_setting": 1}})
    assert response["ok"] is False
    assert response["error"]["code"] == "INPUT_INVALID_OPTION"


def test_url_validation(sidecar: SidecarClient) -> None:
    response = sidecar.request(
        "source.validate_url", {"url": "https://www.youtube.com/watch?v=abc"}
    )
    assert response["ok"] is True
    assert response["payload"]["valid"] is True
    assert response["payload"]["adapter_key"] == "youtube"

    response = sidecar.request("source.validate_url", {"url": "file:///etc/passwd"})
    assert response["ok"] is True
    assert response["payload"]["valid"] is False


def test_job_listing_is_empty_at_start(sidecar: SidecarClient) -> None:
    response = sidecar.request("job.list")
    assert response["ok"] is True
    assert response["payload"]["jobs"] == []


def test_profiles_are_listed(sidecar: SidecarClient) -> None:
    response = sidecar.request("profiles.list")
    assert response["ok"] is True
    keys = {profile["key"] for profile in response["payload"]["profiles"]}
    assert {"best", "mobile", "audio"} <= keys


def test_stdout_carries_only_protocol_messages(sidecar: SidecarClient) -> None:
    """Logs must go to stderr, never to stdout."""
    sidecar.request("ping")
    sidecar.request("app.get_status")

    # Every line the client can read from stdout must be valid JSON.
    assert sidecar.process.stdout is not None
    sidecar.process.stdin.close()  # type: ignore[union-attr]
    for line in sidecar.process.stdout:
        text = line.decode("utf-8", errors="replace").strip()
        if text:
            json.loads(text)  # raises if a log line leaked into stdout


def test_engine_exits_when_stdin_closes(tmp_path: Path) -> None:
    env = dict(os.environ)
    env["VYDRILL_PORTABLE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VYDRILL_DATA_ROOT"] = str(tmp_path / "data")
    env["VYDRILL_CONFIG_ROOT"] = str(tmp_path / "config")

    process = subprocess.Popen(
        [sys.executable, "-m", "vydrill_engine"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert process.stdin is not None
    process.stdin.write(
        json.dumps(
            {"protocol_version": 1, "request_id": "x", "type": "ping", "payload": {}}
        ).encode()
        + b"\n"
    )
    process.stdin.flush()
    process.stdin.close()
    process.wait(timeout=20)
    assert process.returncode == 0
