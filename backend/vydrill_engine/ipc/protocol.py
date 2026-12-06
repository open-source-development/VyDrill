"""Sidecar IPC protocol (architecture §9.3).

Newline-delimited JSON over stdin/stdout.

* **stdout** is reserved exclusively for protocol messages.
* **stderr** carries logs.
* Every message carries ``protocol_version``, ``request_id``, ``type`` and
  ``payload``.

Messages are validated, size-bounded and correlated by request id.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, TextIO

PROTOCOL_VERSION = 1

#: Maximum size of a single protocol message.
MAX_MESSAGE_BYTES = 8 * 1024 * 1024

#: The encoding the protocol frames are written in.
#:
#: The frames are UTF-8 by definition — a title may carry any character — but
#: the standard streams of a Windows process are opened with the *locale*
#: codec (cp1252 on a Western installation).  A frame that carries a
#: character the locale codec cannot represent would then fail to be written
#: at all, and the host would wait for an answer that never comes.
PROTOCOL_ENCODING = "utf-8"

#: Message types the host may send.
REQUEST_TYPES = frozenset(
    {
        "app.get_status",
        "source.validate_url",
        "source.discover",
        "source.search",
        "source.list",
        "job.create",
        "job.list",
        "job.get",
        "job.pause",
        "job.resume",
        "job.cancel",
        "job.retry",
        "playlist.discover",
        "playlist.enqueue",
        "media.probe",
        "media.convert",
        "library.search",
        "library.remove",
        "settings.get",
        "settings.update",
        "profiles.list",
        "diagnostics.export",
        "diagnostics.health",
        "capabilities.get",
        "clipboard.read_text",
        "clipboard.write_text",
        "ping",
    }
)


@dataclass(slots=True)
class Request:
    """An inbound request from the desktop host."""

    request_id: str
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    protocol_version: int = PROTOCOL_VERSION

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Request:
        """Build a request from a wire message.

        Raises:
            ProtocolError: If the message declares a protocol version this
                engine does not speak.
        """
        version = int(data.get("protocol_version") or PROTOCOL_VERSION)
        if version != PROTOCOL_VERSION:
            raise ProtocolError(
                f"Unsupported protocol version {version}; this engine speaks v{PROTOCOL_VERSION}."
            )
        return cls(
            request_id=str(data.get("request_id") or ""),
            type=str(data.get("type") or ""),
            payload=data.get("payload") or {},
            protocol_version=version,
        )


@dataclass(slots=True)
class Response:
    """A reply to a request."""

    request_id: str
    ok: bool
    payload: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    protocol_version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "protocol_version": self.protocol_version,
            "request_id": self.request_id,
            "type": "response",
            "ok": self.ok,
            "payload": self.payload,
        }
        if self.error is not None:
            body["error"] = self.error
        return body


@dataclass(slots=True)
class Event:
    """An unsolicited event pushed to the host."""

    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    request_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": self.request_id,
            "type": self.type,
            "payload": self.payload,
        }


class ProtocolError(Exception):
    """Raised when an inbound message violates the protocol."""


def encode(message: dict[str, Any]) -> bytes:
    """Serialise a message to a newline-terminated JSON frame."""
    raw = json.dumps(message, ensure_ascii=False, separators=(",", ":"), default=str)
    data = raw.encode("utf-8")
    if len(data) > MAX_MESSAGE_BYTES:
        raise ProtocolError(f"Protocol message exceeds {MAX_MESSAGE_BYTES} bytes")
    return data + b"\n"


def _utf8_stream(stream: TextIO) -> TextIO:
    """Make a standard stream carry UTF-8 rather than the locale codec.

    A stream that cannot be reconfigured — an in-memory buffer in a test, a
    stream that is already closed — is returned unchanged.
    """
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return stream
    try:
        reconfigure(encoding=PROTOCOL_ENCODING, errors="replace")
    except (ValueError, OSError, AttributeError):
        return stream
    return stream


def decode(line: str | bytes) -> dict[str, Any]:
    """Parse and validate one inbound frame.

    Raises:
        ProtocolError: If the frame is not valid JSON or has the wrong shape.
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    line = line.strip()
    if not line:
        raise ProtocolError("Empty protocol frame")
    if len(line.encode("utf-8")) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Protocol frame is too large")

    try:
        data = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Malformed JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ProtocolError("Protocol frame must be a JSON object")

    version = data.get("protocol_version")
    if version is not None and int(version) != PROTOCOL_VERSION:
        raise ProtocolError(
            f"Unsupported protocol version {version}; this engine speaks v{PROTOCOL_VERSION}."
        )

    message_type = data.get("type")
    if not message_type:
        raise ProtocolError("Protocol frame is missing 'type'")

    return data


class Channel:
    """Reads requests and writes responses/events over a pair of streams."""

    def __init__(self, reader: TextIO | None = None, writer: TextIO | None = None) -> None:
        self.reader = _utf8_stream(reader if reader is not None else sys.stdin)
        self.writer = _utf8_stream(writer if writer is not None else sys.stdout)

    def read_request(self) -> Request | None:
        """Read the next request. Returns None at end of stream."""
        line = self.reader.readline()
        if not line:
            return None
        return Request.from_dict(decode(line))

    def send_response(self, response: Response) -> None:
        self._write(response.to_dict())

    def send_event(self, event: Event) -> None:
        self._write(event.to_dict())

    def send_error(
        self, request_id: str, code: str, message: str, *, retryable: bool = False
    ) -> None:
        self.send_response(
            Response(
                request_id=request_id,
                ok=False,
                error={
                    "code": code,
                    "message": message,
                    "retryable": retryable,
                    "correlation_id": request_id,
                },
            )
        )

    def _write(self, message: dict[str, Any]) -> None:
        try:
            self.writer.write(encode(message).decode("utf-8"))
            self.writer.flush()
        except (BrokenPipeError, ValueError):
            # The host closed the pipe; nothing useful can be done.
            pass
