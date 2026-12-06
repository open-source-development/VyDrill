"""Tests for the sidecar IPC protocol (architecture §9.3, §15)."""

from __future__ import annotations

import io
import json

import pytest

from vydrill_engine.ipc.protocol import (
    PROTOCOL_VERSION,
    Channel,
    Event,
    ProtocolError,
    Request,
    Response,
    decode,
    encode,
)


def test_encode_produces_a_newline_terminated_frame() -> None:
    frame = encode({"type": "ping"})
    assert frame.endswith(b"\n")
    assert json.loads(frame) == {"type": "ping"}


def test_decode_roundtrip() -> None:
    payload = {"protocol_version": 1, "request_id": "r1", "type": "ping", "payload": {}}
    assert decode(json.dumps(payload)) == payload


def test_decode_rejects_malformed_json() -> None:
    with pytest.raises(ProtocolError):
        decode("{not json")


def test_decode_rejects_empty_frame() -> None:
    with pytest.raises(ProtocolError):
        decode("   ")


def test_decode_rejects_non_object() -> None:
    with pytest.raises(ProtocolError):
        decode("[1,2,3]")


def test_decode_rejects_missing_type() -> None:
    with pytest.raises(ProtocolError):
        decode('{"request_id": "r1"}')


def test_decode_rejects_wrong_protocol_version() -> None:
    with pytest.raises(ProtocolError):
        decode('{"protocol_version": 99, "type": "ping"}')


def test_response_envelope_shape() -> None:
    response = Response(request_id="r1", ok=True, payload={"value": 1})
    body = response.to_dict()
    assert body["protocol_version"] == PROTOCOL_VERSION
    assert body["request_id"] == "r1"
    assert body["type"] == "response"
    assert body["ok"] is True
    assert body["payload"] == {"value": 1}


def test_error_envelope_shape() -> None:
    response = Response(
        request_id="r1",
        ok=False,
        error={"code": "SOURCE_NOT_SUPPORTED", "message": "Nope.", "retryable": False},
    )
    body = response.to_dict()
    assert body["ok"] is False
    assert body["error"]["code"] == "SOURCE_NOT_SUPPORTED"


def test_event_envelope_shape() -> None:
    event = Event(type="job.progress", payload={"job_id": "j1", "percent": 42})
    body = event.to_dict()
    assert body["type"] == "job.progress"
    assert body["payload"]["percent"] == 42


def test_channel_reads_requests() -> None:
    reader = io.StringIO('{"type": "ping", "request_id": "r1"}\n')
    writer = io.StringIO()
    channel = Channel(reader=reader, writer=writer)

    request = channel.read_request()
    assert request is not None
    assert request.type == "ping"
    assert request.request_id == "r1"

    channel.send_response(Response(request_id="r1", ok=True))
    written = json.loads(writer.getvalue())
    assert written["ok"] is True


def test_channel_returns_none_at_end_of_stream() -> None:
    channel = Channel(reader=io.StringIO(""), writer=io.StringIO())
    assert channel.read_request() is None


def test_channel_send_error() -> None:
    writer = io.StringIO()
    channel = Channel(reader=io.StringIO(""), writer=writer)
    channel.send_error("r9", "COMMAND_NOT_ALLOWED", "Nope")
    written = json.loads(writer.getvalue())
    assert written["error"]["code"] == "COMMAND_NOT_ALLOWED"
    # The correlation id lives inside the error envelope (architecture §15.3).
    assert written["error"]["correlation_id"] == "r9"
    assert written["ok"] is False


def test_a_frame_with_a_character_the_locale_cannot_write_is_still_written() -> None:
    """A title may carry any character, so the frame is always UTF-8.

    The standard streams of a Windows process are opened with the locale
    codec, and a frame carrying a character that codec cannot represent would
    fail to be written at all — the host would then wait for an answer that
    never comes.
    """
    writer = io.StringIO()
    channel = Channel(reader=io.StringIO(""), writer=writer)
    channel.send_response(
        Response(request_id="r1", ok=True, payload={"title": "日本語 — café 🎬"})
    )
    written = json.loads(writer.getvalue())
    assert written["payload"]["title"] == "日本語 — café 🎬"


def test_the_standard_streams_are_reconfigured_as_utf8() -> None:
    """The real standard streams are switched to UTF-8 when the channel opens."""
    import sys

    channel = Channel()
    assert channel.writer.encoding.lower().replace("-", "") == "utf8"
    assert channel.reader.encoding.lower().replace("-", "") == "utf8"
    # Leave the process the way it was found.
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding=None, errors=None)
            except (ValueError, OSError):
                pass


def test_request_from_dict_defaults() -> None:
    request = Request.from_dict({"type": "ping"})
    assert request.request_id == ""
    assert request.payload == {}
