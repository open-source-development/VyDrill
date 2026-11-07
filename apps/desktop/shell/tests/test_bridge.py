"""Bridge security and protocol tests (architecture §16).

The bridge is the only way into the engine, so it has to hold the line
against:

* a request that does not carry the session token,
* a request that claims to come from another host (DNS rebinding),
* a cross-origin request from a page in the user's browser,
* a path that tries to escape the asset directory,
* a payload that is too large or not JSON at all.

The tests also pin the request/response contract the interface depends on.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from typing import Any

import pytest

from vydrill_desktop.bridge import TOKEN_HEADER, TOKEN_PARAM, BridgeServer


def request(
    bridge: BridgeServer,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], bytes]:
    """Perform one HTTP request against the bridge."""
    connection = http.client.HTTPConnection(bridge.host, bridge.port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def post(
    bridge: BridgeServer,
    command: str,
    payload: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Post a command to the bridge."""
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers[TOKEN_HEADER] = token
    headers.update(extra_headers or {})
    return request(
        bridge,
        "POST",
        f"/api/v1/{command}",
        body=json.dumps(payload or {}).encode("utf-8"),
        headers=headers,
    )


# -- health -----------------------------------------------------------------


def test_health_is_public(bridge: BridgeServer) -> None:
    """The interface must be able to discover the bridge before it has a token."""
    status, _, body = request(bridge, "GET", "/api/v1/health")
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is True
    assert payload["app"] == "VyDrill"


# -- the session token ------------------------------------------------------


def test_command_without_a_token_is_refused(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "ping")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"


def test_command_with_a_wrong_token_is_refused(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "ping", token="not-the-token")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"


def test_command_with_the_session_token_is_accepted(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "ping", token=bridge.token)
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is True
    assert payload["payload"]["pong"] is True


def test_token_may_travel_in_the_query_string(bridge: BridgeServer) -> None:
    """The event stream cannot set headers, so the token may travel in the URL."""
    status, _, body = request(
        bridge,
        "POST",
        f"/api/v1/ping?{TOKEN_PARAM}={bridge.token}",
        body=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert status == 200
    assert json.loads(body)["ok"] is True


# -- host and origin --------------------------------------------------------


def test_a_foreign_host_is_refused(bridge: BridgeServer) -> None:
    """A rebound DNS name must not reach the engine."""
    status, _, body = post(
        bridge,
        "ping",
        token=bridge.token,
        extra_headers={"Host": "evil.example"},
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_a_foreign_origin_is_refused(bridge: BridgeServer) -> None:
    """A page on another site must not be able to drive the engine."""
    status, _, body = post(
        bridge,
        "ping",
        token=bridge.token,
        extra_headers={"Origin": "https://evil.example"},
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_a_local_origin_is_accepted(bridge: BridgeServer) -> None:
    status, _, body = post(
        bridge,
        "ping",
        token=bridge.token,
        extra_headers={"Origin": f"http://{bridge.host}:{bridge.port}"},
    )
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_no_cors_headers_are_sent(bridge: BridgeServer) -> None:
    """Without CORS headers a browser on another origin cannot read a reply."""
    _, headers, _ = post(bridge, "ping", token=bridge.token)
    assert "Access-Control-Allow-Origin" not in headers


# -- payload handling -------------------------------------------------------


def test_invalid_json_is_refused(bridge: BridgeServer) -> None:
    status, _, body = request(
        bridge,
        "POST",
        "/api/v1/ping",
        body=b"{not json",
        headers={"Content-Type": "application/json", TOKEN_HEADER: bridge.token},
    )
    assert status == 400
    assert json.loads(body)["error"]["code"] == "BRIDGE_INVALID_JSON"


def test_a_json_array_is_refused(bridge: BridgeServer) -> None:
    status, _, body = request(
        bridge,
        "POST",
        "/api/v1/ping",
        body=b"[1, 2, 3]",
        headers={"Content-Type": "application/json", TOKEN_HEADER: bridge.token},
    )
    assert status == 400
    assert json.loads(body)["error"]["code"] == "BRIDGE_INVALID_JSON"


def test_an_oversized_payload_is_refused(bridge: BridgeServer) -> None:
    """The bridge refuses an oversized body instead of buffering it."""
    connection = http.client.HTTPConnection(bridge.host, bridge.port, timeout=10)
    try:
        connection.putrequest("POST", "/api/v1/ping")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(9 * 1024 * 1024))
        connection.putheader(TOKEN_HEADER, bridge.token)
        connection.endheaders()
        response = connection.getresponse()
        payload = response.read()
        assert response.status == 413
        assert json.loads(payload)["error"]["code"] == "BRIDGE_PAYLOAD_TOO_LARGE"
    finally:
        connection.close()


def test_an_unknown_endpoint_is_not_found(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "ping/extra", token=bridge.token)
    assert status == 404
    assert json.loads(body)["error"]["code"] == "BRIDGE_NOT_FOUND"


# -- the engine contract ----------------------------------------------------


def test_the_engine_receives_the_command_and_the_payload(bridge: BridgeServer, engine) -> None:
    post(bridge, "ping", {"hello": "world"}, token=bridge.token)
    assert engine.requests
    forwarded = engine.requests[-1]
    assert forwarded["type"] == "ping"
    assert forwarded["payload"] == {"hello": "world"}
    assert forwarded["protocol_version"] == 1
    assert forwarded["request_id"]


def test_an_engine_error_is_forwarded_as_an_error_envelope(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "boom", token=bridge.token)
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "INTERNAL_ERROR"
    assert payload["error"]["message"] == "the engine exploded"


def test_an_unknown_command_is_refused_by_the_engine(bridge: BridgeServer) -> None:
    status, _, body = post(bridge, "definitely.not.a.command", token=bridge.token)
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "COMMAND_NOT_ALLOWED"


# -- static assets ----------------------------------------------------------


def test_the_interface_is_served_for_the_root(bridge: BridgeServer) -> None:
    status, headers, body = request(
        bridge, "GET", "/", headers={TOKEN_HEADER: bridge.token}
    )
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"VyDrill" in body
    # The interface must not be able to load remote code.
    assert "Content-Security-Policy" in headers


def test_static_assets_are_served(bridge: BridgeServer) -> None:
    status, headers, body = request(
        bridge, "GET", "/assets/app.js", headers={TOKEN_HEADER: bridge.token}
    )
    assert status == 200
    assert b"vydrill" in body
    assert headers["Content-Type"].startswith("text/javascript")


def test_a_path_that_escapes_the_asset_directory_is_refused(bridge: BridgeServer) -> None:
    status, _, body = request(
        bridge,
        "GET",
        "/../../etc/passwd",
        headers={TOKEN_HEADER: bridge.token},
    )
    assert status in {403, 404}
    if status == 403:
        assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_static_assets_need_the_token_too(bridge: BridgeServer) -> None:
    status, _, body = request(bridge, "GET", "/assets/app.js")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"


# -- the event stream -------------------------------------------------------


def test_events_are_pushed_to_a_connected_client(bridge: BridgeServer) -> None:
    """The interface receives job events over the server-sent-event stream."""
    connection = http.client.HTTPConnection(bridge.host, bridge.port, timeout=15)
    connection.request(
        "GET",
        f"/api/v1/events?{TOKEN_PARAM}={bridge.token}",
        headers={"Accept": "text/event-stream"},
    )
    response = connection.getresponse()
    assert response.status == 200
    assert response.getheader("Content-Type", "").startswith("text/event-stream")

    received: list[str] = []

    def reader() -> None:
        while True:
            line = response.fp.readline()  # type: ignore[union-attr]
            if not line:
                return
            text = line.decode("utf-8", errors="replace").strip()
            if text.startswith("data:"):
                received.append(text[len("data:") :].strip())

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()

    # Give the client a moment to subscribe before publishing.
    deadline = time.monotonic() + 5
    while bridge.broadcaster.client_count == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert bridge.broadcaster.client_count == 1

    bridge.publish_event("job-1", "job.progress", {"percent": 42.0})

    deadline = time.monotonic() + 5
    while not received and time.monotonic() < deadline:
        time.sleep(0.05)

    connection.close()
    thread.join(timeout=2)

    assert received, "expected the event to reach the connected client"
    payload = json.loads(received[0])
    assert payload["type"] == "job.progress"
    assert payload["payload"]["job_id"] == "job-1"
    assert payload["payload"]["percent"] == 42.0


def test_the_event_stream_needs_the_token(bridge: BridgeServer) -> None:
    status, _, body = request(bridge, "GET", "/api/v1/events")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"


@pytest.mark.parametrize(
    "origin",
    ["https://evil.example", "http://evil.example"],
)
def test_the_event_stream_refuses_a_foreign_origin(bridge: BridgeServer, origin: str) -> None:
    status, _, body = request(
        bridge,
        "GET",
        f"/api/v1/events?{TOKEN_PARAM}={bridge.token}",
        headers={"Origin": origin},
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


# -- lifecycle --------------------------------------------------------------


def test_the_bridge_binds_to_loopback_only(bridge: BridgeServer) -> None:
    assert bridge.host == "127.0.0.1"
    assert bridge.port > 0


def test_the_opening_url_carries_the_token(bridge: BridgeServer) -> None:
    assert bridge.url.startswith(f"http://{bridge.host}:{bridge.port}/")
    assert TOKEN_PARAM in bridge.url
    assert bridge.token in bridge.url
    assert bridge.token not in bridge.clean_url
