"""Shared fixtures for the desktop shell tests."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from vydrill_desktop.bridge import BridgeServer


class FakeEngine:
    """A stand-in for the engine's IPC server.

    It records every request the bridge forwards and answers with the same
    envelope the real engine uses, so the bridge can be tested without
    starting the whole engine.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Answer one request message."""
        with self._lock:
            self.requests.append(message)

        request_id = str(message.get("request_id") or "")
        command = str(message.get("type") or "")

        if command == "ping":
            return {
                "protocol_version": 1,
                "request_id": request_id,
                "type": "response",
                "ok": True,
                "payload": {"pong": True},
            }
        if command == "boom":
            return {
                "protocol_version": 1,
                "request_id": request_id,
                "type": "response",
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "the engine exploded",
                    "retryable": False,
                    "correlation_id": request_id,
                },
            }
        return {
            "protocol_version": 1,
            "request_id": request_id,
            "type": "response",
            "ok": False,
            "error": {
                "code": "COMMAND_NOT_ALLOWED",
                "message": f"Unknown command: {command}",
                "retryable": False,
                "correlation_id": request_id,
            },
        }


@pytest.fixture()
def engine() -> FakeEngine:
    return FakeEngine()


@pytest.fixture()
def static_dir(tmp_path: Path) -> Path:
    """A minimal built interface."""
    directory = tmp_path / "static"
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(
        "<!doctype html><title>VyDrill</title>"
        "<script>console.log('vydrill');</script>"
        '<script type="module" src="/assets/app.js"></script>'
        '<link rel="stylesheet" href="/assets/app.css">',
        encoding="utf-8",
    )
    (directory / "assets" / "app.js").write_text("console.log('vydrill');\n", encoding="utf-8")
    (directory / "assets" / "app.css").write_text("body{margin:0}\n", encoding="utf-8")
    return directory


@pytest.fixture()
def bridge(engine: FakeEngine, static_dir: Path):
    """A running bridge on a random loopback port."""
    server = BridgeServer(engine, static_dir=static_dir)
    server.start()
    try:
        yield server
    finally:
        server.stop()
