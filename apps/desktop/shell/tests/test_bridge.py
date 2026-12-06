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

import base64
import hashlib
import http.client
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vydrill_desktop import bridge as bridge_module
from vydrill_desktop.bridge import (
    TOKEN_COOKIE,
    TOKEN_HEADER,
    TOKEN_PARAM,
    BridgeServer,
    _content_security_policy,
)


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


def test_health_refuses_a_foreign_host_or_origin(bridge: BridgeServer) -> None:
    """Even the liveness route is restricted to the local service."""
    for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
        status, _, body = request(
            bridge,
            "GET",
            "/api/v1/health",
            headers=headers,
        )
        assert status == 403
        assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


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


# -- raising the window ------------------------------------------------------


def test_the_window_can_be_raised_over_the_bridge(engine, static_dir: Path) -> None:
    """A second copy of the application asks the running one to come forward.

    The command belongs to the shell rather than to the engine, so it is
    answered by the bridge itself and never reaches the engine's allowlist.
    """
    raised: list[bool] = []

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        on_raise_window=lambda: (raised.append(True), True)[1],
    )
    server.start()
    try:
        status, _, body = post(server, "window.raise", token=server.token)
        assert status == 200
        payload = json.loads(body)
        assert payload["ok"] is True
        assert payload["payload"]["raised"] is True
        assert raised == [True]
        assert engine.requests == [], "the engine must not see the shell command"
    finally:
        server.stop()


def test_raising_the_window_needs_the_token(engine) -> None:
    """The raise command is as protected as every other command."""
    server = BridgeServer(engine, on_raise_window=lambda: True)
    server.start()
    try:
        status, _, body = post(server, "window.raise")
        assert status == 401
        assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"
    finally:
        server.stop()


def test_raising_without_a_callback_reports_it(engine) -> None:
    """A bridge with no window behind it says so rather than failing."""
    server = BridgeServer(engine)
    server.start()
    try:
        status, _, body = post(server, "window.raise", token=server.token)
        assert status == 200
        assert json.loads(body)["payload"]["raised"] is False
    finally:
        server.stop()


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


ANDROID_API_21_CHROME_37_UA = (
    "Mozilla/5.0 (Linux; Android 5.0.2; Nexus 7 Build/LRX22G) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
    "Chrome/37.0.0.0 Mobile Safari/537.36"
)


def _write_legacy_index(static_dir: Path) -> bytes:
    """Add a distinguishable legacy interface to the test build."""
    legacy_dir = static_dir / "legacy"
    legacy_dir.mkdir(exist_ok=True)
    body = (
        b"<!doctype html><title>Legacy VyDrill</title>"
        b"<script>console.log('legacy');</script>"
    )
    (legacy_dir / "index.html").write_bytes(body)
    return body


@pytest.mark.parametrize("path", ["/", "/index.html"])
def test_old_android_chromium_gets_the_legacy_index(
    bridge: BridgeServer,
    static_dir: Path,
    path: str,
) -> None:
    """The Chromium 37 WebView shipped with API 21 needs the legacy bundle."""
    legacy = _write_legacy_index(static_dir)

    status, headers, body = request(
        bridge,
        "GET",
        path,
        headers={"User-Agent": ANDROID_API_21_CHROME_37_UA},
    )

    assert status == 200
    assert body == legacy
    # The legacy page uses the same browser session and security headers as
    # the normal root page.
    assert f"{TOKEN_COOKIE}={bridge.token}" in headers["Set-Cookie"]
    assert "Content-Security-Policy" in headers


@pytest.mark.parametrize("chrome_version", ["111.0.0.0", "120.0.0.0"])
def test_modern_android_chrome_gets_the_modern_index(
    bridge: BridgeServer,
    static_dir: Path,
    chrome_version: str,
) -> None:
    """Chrome 111 and newer can run every modern CSS feature."""
    _write_legacy_index(static_dir)
    user_agent = (
        "Mozilla/5.0 (Linux; Android 12; Pixel 3) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{chrome_version} Mobile Safari/537.36"
    )

    status, _, body = request(
        bridge,
        "GET",
        "/",
        headers={"User-Agent": user_agent},
    )

    assert status == 200
    assert body == (static_dir / "index.html").read_bytes()


def test_android_chrome_107_gets_the_legacy_index(
    bridge: BridgeServer,
    static_dir: Path,
) -> None:
    """Chromium 107-110 predates color-mix() and cannot paint the modern CSS."""
    legacy = _write_legacy_index(static_dir)
    user_agent = (
        "Mozilla/5.0 (Linux; Android 12; Pixel 3) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/107.0.0.0 Mobile Safari/537.36"
    )

    status, _, body = request(
        bridge,
        "GET",
        "/",
        headers={"User-Agent": user_agent},
    )

    assert status == 200
    assert body == legacy


def test_desktop_browser_gets_the_modern_index(
    bridge: BridgeServer,
    static_dir: Path,
) -> None:
    """A desktop Chrome must not be routed to the Android compatibility page."""
    _write_legacy_index(static_dir)
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )

    status, _, body = request(
        bridge,
        "GET",
        "/",
        headers={"User-Agent": user_agent},
    )

    assert status == 200
    assert body == (static_dir / "index.html").read_bytes()


def test_old_android_without_a_legacy_index_gets_the_missing_ui_page(
    bridge: BridgeServer,
    static_dir: Path,
) -> None:
    """A missing compatibility build is reported, not hidden by the modern page."""
    status, _, body = request(
        bridge,
        "GET",
        "/",
        headers={"User-Agent": ANDROID_API_21_CHROME_37_UA},
    )

    assert status == 200
    assert b"The user interface has not been built yet." in body
    assert body != (static_dir / "index.html").read_bytes()


def test_android_chromium_version_token_is_recognized() -> None:
    """Some old WebViews identify their engine as Chromium rather than Chrome."""
    user_agent = (
        "Mozilla/5.0 (Linux; Android 5.0.2; Nexus 7 Build/LRX22G) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chromium/37.0.0.0 Mobile Safari/537.36"
    )

    assert bridge_module._uses_legacy_android_ui(user_agent) is True


def test_android_11_and_older_always_use_the_legacy_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OEM images may omit the WebView version, so the SDK level is decisive."""
    monkeypatch.setenv(bridge_module.ANDROID_SDK_INT_ENV, "30")

    assert bridge_module._uses_legacy_android_ui(None) is True


def test_android_12_with_an_old_webview_uses_the_legacy_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android 12 shipped with Chromium 92, older than the modern target."""
    monkeypatch.setenv(bridge_module.ANDROID_SDK_INT_ENV, "31")
    user_agent = (
        "Mozilla/5.0 (Linux; Android 12; Pixel 6) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/92.0.4515.159 Mobile Safari/537.36"
    )

    assert bridge_module._uses_legacy_android_ui(user_agent) is True


def test_a_current_android_webview_uses_the_modern_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A current Chromium release can execute the modern Vite bundle."""
    monkeypatch.setenv(bridge_module.ANDROID_SDK_INT_ENV, "35")
    user_agent = (
        "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
    )

    assert bridge_module._uses_legacy_android_ui(user_agent) is False


def test_android_35_without_a_version_token_uses_the_legacy_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unknown OEM engine is treated conservatively rather than risking a blank page."""
    monkeypatch.setenv(bridge_module.ANDROID_SDK_INT_ENV, "35")
    user_agent = "Mozilla/5.0 (Linux; Android 15; Mobile) AppleWebKit/537.36"

    assert bridge_module._uses_legacy_android_ui(user_agent) is True


def test_the_plain_root_serves_the_real_application(bridge: BridgeServer) -> None:
    """A normal local browser gets the same interface without a token in the URL."""
    status, headers, body = request(bridge, "GET", "/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"VyDrill" in body
    # The interface must not be able to load remote code.
    assert "Content-Security-Policy" in headers


def test_the_plain_root_installs_the_private_session_cookie(bridge: BridgeServer) -> None:
    """The local browser receives the credential used by protected routes."""
    status, headers, _ = request(bridge, "GET", "/")
    assert status == 200

    cookie = headers["Set-Cookie"]
    assert f"{TOKEN_COOKIE}={bridge.token}" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert "Path=/" in cookie


def test_the_tokenized_index_is_also_accepted(bridge: BridgeServer) -> None:
    """The native window's tokenized opening URL remains supported."""
    status, headers, body = request(
        bridge, "GET", "/", headers={TOKEN_HEADER: bridge.token}
    )
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"VyDrill" in body
    assert f"{TOKEN_COOKIE}={bridge.token}" in headers["Set-Cookie"]


def test_static_assets_accept_the_explicit_token(bridge: BridgeServer) -> None:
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


def test_static_assets_require_a_cookie_or_token(bridge: BridgeServer) -> None:
    """The application bundle is not exposed as an unauthenticated API."""
    status, _, body = request(bridge, "GET", "/assets/app.js")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"


def test_static_assets_are_served_to_the_authorized_browser_session(
    bridge: BridgeServer,
) -> None:
    """The root page's private cookie authorizes ordinary subresources."""
    status, headers, body = request(
        bridge,
        "GET",
        "/assets/app.js",
        headers={"Cookie": f"{TOKEN_COOKIE}={bridge.token}"},
    )
    assert status == 200
    assert b"vydrill" in body
    assert headers["Content-Type"].startswith("text/javascript")


def test_the_plain_root_cookie_authorizes_commands(bridge: BridgeServer) -> None:
    """The cookie installed by the root is accepted by the command API."""
    status, headers, _ = request(bridge, "GET", "/")
    assert status == 200
    cookie = headers["Set-Cookie"].split(";", 1)[0]

    status, _, body = post(
        bridge,
        "ping",
        extra_headers={"Cookie": cookie},
    )
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_the_plain_root_refuses_a_foreign_host(bridge: BridgeServer) -> None:
    """DNS rebinding cannot obtain the local application session."""
    status, _, body = request(bridge, "GET", "/", headers={"Host": "evil.example"})
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_the_plain_root_refuses_a_foreign_origin(bridge: BridgeServer) -> None:
    """A page on another site cannot obtain the local application session."""
    status, _, body = request(
        bridge,
        "GET",
        "/",
        headers={"Origin": "https://evil.example"},
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_an_asset_from_a_foreign_origin_is_refused(bridge: BridgeServer) -> None:
    """An asset is readable, but a page on another site still cannot load it."""
    status, _, body = request(
        bridge, "GET", "/assets/app.js", headers={"Origin": "https://evil.example"}
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_an_asset_with_a_foreign_host_is_refused(bridge: BridgeServer) -> None:
    """DNS rebinding is still blocked for the assets."""
    status, _, body = request(
        bridge, "GET", "/assets/app.js", headers={"Host": "evil.example"}
    )
    assert status == 403
    assert json.loads(body)["error"]["code"] == "BRIDGE_FORBIDDEN"


def test_every_asset_the_interface_references_can_be_loaded(bridge: BridgeServer) -> None:
    """The whole page loads for the desktop window and a local browser.

    The opening response installs a private cookie. The browser sends it
    with the script, stylesheet and image requests exactly as the page
    names them, so the interface is never blank.
    """
    status, headers, page = request(bridge, "GET", "/")
    assert status == 200
    assert f"{TOKEN_COOKIE}={bridge.token}" in headers["Set-Cookie"]

    references = re.findall(rb'(?:src|href)="([^"]+)"', page)
    assert references, "the page must reference at least one asset"

    for reference in references:
        asset = reference.decode("utf-8")
        if not asset.startswith("/"):
            continue
        asset_status, _, _ = request(
            bridge,
            "GET",
            asset,
            headers={"Cookie": f"{TOKEN_COOKIE}={bridge.token}"},
        )
        assert asset_status == 200, f"{asset} was not served"


def test_the_content_security_policy_allows_the_inline_script_by_hash(
    bridge: BridgeServer,
) -> None:
    """The page's inline script runs, and the policy stays strict."""
    status, headers, page = request(
        bridge, "GET", "/", headers={TOKEN_HEADER: bridge.token}
    )
    assert status == 200

    policy = headers["Content-Security-Policy"]
    script_src = _directive(policy, "script-src")
    assert "'self'" in script_src
    assert "'unsafe-inline'" not in script_src, "the script policy must stay strict"

    inline_scripts = re.findall(
        rb"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script\s*>", page, re.DOTALL
    )
    assert inline_scripts, "the page must carry its inline theme script"
    for script in inline_scripts:
        digest = base64.b64encode(hashlib.sha256(script).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in script_src


def test_the_content_security_policy_allows_a_legacy_bootstrap_data_src_script() -> None:
    """The legacy SystemJS bootstrap is hashed even though it has data-src.

    Chromium 37 only runs an inline script when its exact contents are
    allowed by the CSP.  The legacy entry keeps the application URL in a
    ``data-src`` attribute, so treating that attribute as a real ``src``
    would leave the bootstrap blocked and the Android 5 screen blank.
    """
    script = b"System.import(document.getElementById('entry').getAttribute('data-src'));"
    page = b'<script id="entry" data-src="/legacy/app.js">' + script + b"</script>"

    policy = _content_security_policy(page)
    script_src = _directive(policy, "script-src")
    digest = base64.b64encode(hashlib.sha256(script).digest()).decode("ascii")

    assert f"'sha256-{digest}'" in script_src


def test_the_content_security_policy_has_no_inline_script_when_there_is_none() -> None:
    """A page without inline scripts still gets a valid, strict policy."""
    policy = _content_security_policy(b"<!doctype html><title>x</title>")
    assert _directive(policy, "script-src") == "'self'"
    assert "default-src 'self'" in policy


def test_the_content_security_policy_allows_a_media_source(bridge: BridgeServer) -> None:
    """A live stream is fed through a media source, and that needs blob:.

    The address of a media source is a blob address. Without it in the
    media policy the browser refuses the media, and the video never starts.
    """
    status, headers, _ = request(
        bridge, "GET", "/", headers={TOKEN_HEADER: bridge.token}
    )
    assert status == 200

    media_src = _directive(headers["Content-Security-Policy"], "media-src")
    assert "'self'" in media_src
    assert "blob:" in media_src


def _directive(policy: str, name: str) -> str:
    """Return one directive of a Content-Security-Policy header."""
    for part in policy.split(";"):
        key, _, value = part.strip().partition(" ")
        if key == name:
            return value.strip()
    raise AssertionError(f"the policy has no {name!r} directive: {policy!r}")


# -- the event stream -------------------------------------------------------


def test_events_are_pushed_to_a_connected_client(bridge: BridgeServer) -> None:
    """The interface receives job events over the server-sent-event stream."""
    connection = http.client.HTTPConnection(bridge.host, bridge.port, timeout=15)
    connection.request(
        "GET",
        "/api/v1/events",
        headers={
            "Accept": "text/event-stream",
            "Cookie": f"{TOKEN_COOKIE}={bridge.token}",
        },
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


# -- upstream media ----------------------------------------------------------


def test_a_proxied_source_uses_the_explicit_ca_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A direct-media relay must use the trust roots named by the app.

    On Android the embedded OpenSSL has no compiled-in trust store.  The
    relay therefore has to pass the packaged ``SSL_CERT_FILE`` to its SSL
    context explicitly rather than relying on urllib's implicit default.
    """
    ca_file = tmp_path / "cacert.pem"
    ca_file.write_text("test bundle", encoding="utf-8")
    marker = object()
    captured: dict[str, Any] = {}

    def create_default_context(*, cafile: str | None = None):
        captured["cafile"] = cafile
        return marker

    monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
    monkeypatch.setattr(
        bridge_module.ssl,
        "create_default_context",
        create_default_context,
    )

    context = bridge_module._upstream_ssl_context()

    assert context is marker
    assert captured == {"cafile": str(ca_file)}


def test_a_proxied_source_keeps_system_trust_without_a_named_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Desktop systems continue to use their normal trust store."""
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    assert bridge_module._upstream_ssl_context() is None


# -- live streaming ----------------------------------------------------------


class _FakeSession:
    """A live session whose file is still being written."""

    def __init__(self, path: Path, *, ready: bool = True) -> None:
        self.local_path = path
        self.content_type = "video/mp4"
        self.mode = "live"
        self.status = "ready" if ready else "preparing"
        self.process = None

    @property
    def ready(self) -> bool:
        return self.status == "ready"


class _FakeStreamService:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session

    def get(self, session_id: str):
        return self.session if session_id == "live-1" else None


def test_a_live_stream_is_served_while_it_is_still_growing(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    """The file has no length yet, so it is sent in chunks as it arrives."""
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 4096)

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        connection = http.client.HTTPConnection(server.host, server.port, timeout=10)
        connection.request(
            "GET",
            "/api/v1/stream/live-1",
            headers={"Cookie": f"{TOKEN_COOKIE}={server.token}"},
        )
        response = connection.getresponse()
        assert response.status == 200
        assert response.getheader("Transfer-Encoding") == "chunked"
        assert response.getheader("Content-Type") == "video/mp4"

        # The body is chunked, so it is read until the response ends.
        body = response.read()
        connection.close()
        assert b"a" * 4096 in body
    finally:
        server.stop()


def test_a_stream_path_with_a_media_extension_finds_the_same_session(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    """The container extension helps Android choose an extractor.

    The extension belongs to the media address, not to the session id, so
    the route removes it before looking up the session.  Extensionless URLs
    stay valid for clients created before the extension was introduced.
    """
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 4096)

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        status, headers, body = request(
            server,
            "GET",
            "/api/v1/stream/live-1.mp4",
            headers={"Cookie": f"{TOKEN_COOKIE}={server.token}"},
        )
        assert status == 200
        assert headers["Content-Type"] == "video/mp4"
        assert b"a" * 4096 in body
    finally:
        server.stop()


def test_a_live_stream_needs_the_token(engine, static_dir: Path, tmp_path: Path) -> None:
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 16)
    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        status, _, body = request(server, "GET", "/api/v1/stream/live-1")
        assert status == 401
        assert json.loads(body)["error"]["code"] == "BRIDGE_UNAUTHORIZED"
    finally:
        server.stop()


def test_a_stream_that_is_not_ready_is_refused(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 16)
    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media, ready=False)),
    )
    server.start()
    try:
        status, _, body = request(
            server,
            "GET",
            f"/api/v1/stream/live-1?{TOKEN_PARAM}={server.token}",
        )
        assert status == 503
        assert json.loads(body)["error"]["code"] == "STREAM_NOT_READY"
    finally:
        server.stop()


def test_a_range_request_on_a_live_stream_is_answered_with_partial_content(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    """A seek must not restart the video from the top.

    Answering a range request with ``200 OK`` tells the player that the
    bytes begin at the start of the file, so a seek would send it back to
    the beginning — the "the whole video glitches when I move the slider"
    bug. The answer has to be ``206`` with the range that was asked for.
    """
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 4096)

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        connection = http.client.HTTPConnection(server.host, server.port, timeout=10)
        connection.request(
            "GET",
            "/api/v1/stream/live-1",
            headers={TOKEN_HEADER: server.token, "Range": "bytes=1000-"},
        )
        response = connection.getresponse()
        assert response.status == 206
        assert response.getheader("Content-Range") == "bytes 1000-4095/*"
        assert response.getheader("Accept-Ranges") == "bytes"

        body = response.read()
        connection.close()
        assert len(body) == 3096
        assert body == b"a" * 3096
    finally:
        server.stop()


def test_a_range_past_the_end_of_a_finished_live_stream_is_refused(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    """A finished stream cannot serve a position it does not have."""
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"a" * 16)

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        status, headers, _ = request(
            server,
            "GET",
            "/api/v1/stream/live-1",
            headers={TOKEN_HEADER: server.token, "Range": "bytes=999999-"},
        )
        assert status == 416
        assert headers["Content-Range"] == "bytes */16"
    finally:
        server.stop()


def test_a_live_stream_without_a_range_is_served_from_the_beginning(
    engine, static_dir: Path, tmp_path: Path
) -> None:
    """The first request carries no range, so the whole file is served."""
    media = tmp_path / "stream.mp4"
    media.write_bytes(b"b" * 128)

    server = BridgeServer(
        engine,
        static_dir=static_dir,
        stream_service=_FakeStreamService(_FakeSession(media)),
    )
    server.start()
    try:
        connection = http.client.HTTPConnection(server.host, server.port, timeout=10)
        connection.request(
            "GET",
            "/api/v1/stream/live-1",
            headers={TOKEN_HEADER: server.token},
        )
        response = connection.getresponse()
        assert response.status == 200
        body = response.read()
        connection.close()
        assert body == b"b" * 128
    finally:
        server.stop()


# -- lifecycle --------------------------------------------------------------


def test_the_bridge_binds_to_loopback_only(bridge: BridgeServer) -> None:
    assert bridge.host == "127.0.0.1"
    assert bridge.port > 0


def test_the_opening_url_carries_the_token(bridge: BridgeServer) -> None:
    assert bridge.url.startswith(f"http://{bridge.host}:{bridge.port}/")
    assert TOKEN_PARAM in bridge.url
    assert bridge.token in bridge.url
    assert bridge.token not in bridge.clean_url
