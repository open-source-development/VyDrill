"""The local bridge between the desktop shell and the media engine.

The bridge is a **loopback-only** HTTP server that exposes exactly three
things:

``GET  /``                 the compiled user interface
``POST /api/v1/<command>`` one engine command
``GET  /api/v1/events``    a server-sent-event stream of engine events
``GET  /api/v1/stream/<id>`` the bytes of one streaming playback session

Security model (architecture §16):

* the server binds to ``127.0.0.1`` on an OS-assigned or explicitly selected
  port;
* the ``Host`` and ``Origin`` headers are checked, which blocks DNS
  rebinding and cross-site requests from a page in the user's browser;
* no CORS headers are sent, so a browser on another origin cannot read any
  response;
* static file serving is confined to the UI asset directory.

The native window and a normal browser on the same machine use this exact
bridge and the exact compiled interface. A local request for the application
root installs a private, ``HttpOnly``, ``SameSite=Strict`` session cookie.
That cookie — or the explicit per-session token carried by the native
window's opening URL — then protects the **commands**, the **event stream**,
the **media bytes** and the **application assets**. The cookie is needed
because ordinary browser requests such as a script, stylesheet, image or
media request cannot attach a custom authorization header.

The plain root is deliberately available to a local browser so users do not
need a token in the address bar. It is not an unauthenticated API: the
commands, events, media and assets still require the private cookie or the
explicit token, and the ``Host`` and ``Origin`` checks apply throughout.

The bridge never executes a command supplied by the request body: it hands
the command name to the engine's allowlist, which rejects anything it does
not know.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import ssl
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from . import APP_NAME, __version__
from .assets import resolve_static_dir

logger = logging.getLogger("vydrill.bridge")

#: Header used to carry the session token.
TOKEN_HEADER = "X-VyDrill-Token"

#: Query parameter used to carry the session token (for EventSource, which
#: cannot set request headers).
TOKEN_PARAM = "token"

#: Private cookie used by the desktop web view and local browsers.
#: The interface's script and stylesheet are ordinary browser requests and
#: cannot attach a custom header. The application root places this cookie,
#: which authorizes the session's commands, events, media and assets without
#: putting a token in the address bar.
TOKEN_COOKIE = "vydrill.bridge"

#: Environment variable that overrides the generated session token.
TOKEN_ENV = "VYDRILL_BRIDGE_TOKEN"

#: How many events may queue for one slow client before it is disconnected.
EVENT_QUEUE_LIMIT = 512

#: Keep-alive interval for the event stream, in seconds.
SSE_KEEPALIVE_SECONDS = 15.0

#: How long the bridge waits for a live stream to produce its first bytes
#: before it tells the player that the stream did not start.
LIVE_START_TIMEOUT = 20.0

#: Media extensions understood by the playback route.
#:
#: Android's early media stack uses the extension in the media URL to choose
#: an extractor.  The route removes a recognised extension before looking up
#: the session, while extensionless URLs remain valid for older clients.
STREAM_MEDIA_EXTENSIONS = frozenset(
    {
        "3gp",
        "aac",
        "flv",
        "m3u8",
        "m4a",
        "m4v",
        "mkv",
        "mov",
        "mp3",
        "mp4",
        "oga",
        "ogg",
        "opus",
        "wav",
        "webm",
    }
)

#: MIME types for the frontend's static assets.  The system ``mimetypes``
#: module is not trusted here because Windows' registry maps ``.js`` to
#: ``text/plain`` in some configurations, which would cause a browser to
#: refuse execution of a ``<script type="module">`` (strict MIME checking).
_STATIC_ASSET_MIME_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}

#: The modern Vite bundle targets Chromium 111 and newer.
#:
#: Android's WebView is updated independently of the operating system, so
#: the Android API level alone cannot describe the JavaScript engine that is
#: actually installed.  Both facts are therefore considered.  Chromium 111
#: is the first release with ``color-mix()``; Chromium 107-110 cannot render
#: every modern stylesheet rule used by the interface.
MODERN_ANDROID_CHROME_MAJOR = 111

#: Android 11 (API 30) and older are always given the Chromium 37 bundle.
#:
#: Their WebView installations range from Chromium 37 to much newer releases,
#: and OEM builds frequently omit a useful Chrome version token.  Selecting
#: the compatibility bundle by API level prevents those devices from being
#: handed modern syntax they cannot parse (the white-screen failure).
LEGACY_ANDROID_MAX_SDK = 30

#: Environment variable written by the Android activity before Python starts.
ANDROID_SDK_INT_ENV = "VYDRILL_ANDROID_SDK_INT"

_ANDROID_USER_AGENT_RE = re.compile(r"\bAndroid\b", re.IGNORECASE)
_ANDROID_CHROMIUM_VERSION_RE = re.compile(
    r"\b(?:Chrome|Chromium)/(\d+)\b",
    re.IGNORECASE,
)


def _uses_legacy_android_ui(user_agent: str | None) -> bool:
    """Whether a request needs the old Android WebView interface.

    The decision uses the Android SDK level when the application is running
    inside Android, and the WebView's Chromium version as a second signal.
    Both are needed: an Android 11 device may have a current WebView, while
    an Android 12 device may still have an old one that was never updated.
    A desktop browser always receives the modern interface.
    """
    sdk_text = os.environ.get(ANDROID_SDK_INT_ENV, "").strip()
    sdk_int = 0
    if sdk_text:
        try:
            sdk_int = int(sdk_text)
        except ValueError:
            sdk_int = 0

    # Android 11 and older are always given the compatibility bundle.  Their
    # WebView may have been updated, but OEM images frequently ship an old
    # engine and omit its version, so the operating-system level is the safe
    # boundary for them.
    if sdk_int > 0 and sdk_int <= LEGACY_ANDROID_MAX_SDK:
        return True

    if not user_agent or not _ANDROID_USER_AGENT_RE.search(user_agent):
        return False

    versions = [
        int(match.group(1))
        for match in _ANDROID_CHROMIUM_VERSION_RE.finditer(user_agent)
    ]
    if versions:
        # The WebView version is decisive on newer Android releases.  Android
        # 12 shipped with Chromium 92, which is older than the modern bundle's
        # Chromium 111 target even though the operating system itself is new.
        return any(version < MODERN_ANDROID_CHROME_MAJOR for version in versions)

    # A current Android release without a version token is treated
    # conservatively.  OEM WebViews commonly omit the token, and some of them
    # are old enough that the modern bundle would leave the user with a blank
    # page.  The compatibility bundle works on every supported engine.
    return True


def _upstream_ssl_context() -> ssl.SSLContext | None:
    """Build the SSL context used for a relayed source URL.

    ``urllib``'s implicit default context is not enough on Android.  The
    embedded OpenSSL build has no compiled-in trust store, and a context can
    be created before the Android entry point points ``SSL_CERT_FILE`` at
    the packaged Mozilla bundle.  Passing that file explicitly makes the
    proxy path use the same verified roots as yt-dlp and FFmpeg on every
    supported Android release.

    Desktop environments that do not name a bundle keep urllib's normal
    system trust behaviour.
    """
    ca_file = os.environ.get("SSL_CERT_FILE", "").strip()
    if not ca_file:
        return None
    return ssl.create_default_context(cafile=ca_file)


class EventBroadcaster:
    """Fan engine events out to every connected event stream."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: list[Queue[dict[str, Any]]] = []

    def subscribe(self) -> Queue[dict[str, Any]]:
        queue: Queue[dict[str, Any]] = Queue(maxsize=EVENT_QUEUE_LIMIT)
        with self._lock:
            self._clients.append(queue)
        return queue

    def unsubscribe(self, queue: Queue[dict[str, Any]]) -> None:
        with self._lock:
            if queue in self._clients:
                self._clients.remove(queue)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "payload": payload}
        with self._lock:
            clients = list(self._clients)
        for queue in clients:
            try:
                queue.put_nowait(message)
            except Exception:
                # A client that cannot keep up is disconnected rather than
                # allowed to block the engine.
                self.unsubscribe(queue)

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)


class BridgeServer:
    """Serve the user interface and the engine commands over loopback HTTP."""

    def __init__(
        self,
        engine: Any,
        *,
        static_dir: Path | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        stream_service: Any = None,
        on_raise_window: Callable[[], bool] | None = None,
    ) -> None:
        self.engine = engine
        self.static_dir = static_dir if static_dir is not None else resolve_static_dir()
        self.host = host
        self._requested_port = port
        # The streaming service is optional: a bridge without it simply has no
        # playback endpoint.
        self.stream_service = stream_service
        # Raising the window belongs to the shell, not to the engine, so it is
        # handled by the bridge itself. A second copy of the application uses
        # it to bring the running window to the front.
        self.on_raise_window = on_raise_window
        # The token may be supplied explicitly (tests, automation) so a
        # supervising process can reach the bridge without scraping stdout.
        self.token = os.environ.get(TOKEN_ENV) or secrets.token_urlsafe(32)
        self.broadcaster = EventBroadcaster()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start serving in a background thread."""
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="vydrill-bridge",
            daemon=True,
        )
        self._thread.start()
        logger.info("bridge listening on %s", self.url)

    def stop(self) -> None:
        if self._httpd is not None:
            with contextlib.suppress(Exception):
                self._httpd.shutdown()
            with contextlib.suppress(Exception):
                self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> BridgeServer:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- addresses ----------------------------------------------------------

    @property
    def port(self) -> int:
        """The port the bridge is listening on."""
        if self._httpd is None:
            return self._requested_port
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        """The URL that opens the application (token included)."""
        return f"http://{self.host}:{self.port}/?{TOKEN_PARAM}={self.token}"

    @property
    def clean_url(self) -> str:
        """The URL without the session token."""
        return f"http://{self.host}:{self.port}/"

    # -- events -------------------------------------------------------------

    def publish_event(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        """Publish one engine event to the connected clients."""
        self.broadcaster.publish(event_type, {"job_id": job_id, **payload})


def _make_handler(bridge: BridgeServer) -> type[BaseHTTPRequestHandler]:
    """Build the request handler bound to one bridge instance."""

    class BridgeHandler(BaseHTTPRequestHandler):
        server_version = f"{APP_NAME}/{__version__}"
        protocol_version = "HTTP/1.1"

        # -- helpers ------------------------------------------------------

        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("bridge: " + format, *args)

        def _send_json(self, status: int, body: dict[str, Any], *, close: bool = False) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if close:
                # The request body was not read, so the connection cannot be
                # reused for another request.
                self.close_connection = True
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

        def _send_error_json(
            self, status: int, code: str, message: str, *, close: bool = False
        ) -> None:
            self._send_json(
                status, {"error": {"code": code, "message": message}}, close=close
            )

        def _host_is_local(self) -> bool:
            """Reject requests whose Host header is not this server."""
            host_header = self.headers.get("Host", "")
            if not host_header:
                return False
            hostname = host_header.rsplit(":", 1)[0] if ":" in host_header else host_header
            return hostname in {"127.0.0.1", "localhost", "[::1]"}

        def _origin_is_local(self) -> bool:
            """Reject cross-origin requests (DNS rebinding / CSRF)."""
            origin = self.headers.get("Origin")
            if not origin:
                # Same-origin fetches from the UI omit the Origin header.
                return True
            parts = urlsplit(origin)
            return parts.hostname in {"127.0.0.1", "localhost", "::1"}

        def _token_ok(self, query: dict[str, list[str]]) -> bool:
            header_token = self.headers.get(TOKEN_HEADER)
            if header_token and secrets.compare_digest(header_token, bridge.token):
                return True
            query_token = (query.get(TOKEN_PARAM) or [""])[0]
            if query_token and secrets.compare_digest(query_token, bridge.token):
                return True

            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
            except Exception:
                return False
            morsel = cookie.get(TOKEN_COOKIE)
            return bool(morsel and secrets.compare_digest(morsel.value, bridge.token))

        def _authorised(self, query: dict[str, list[str]]) -> bool:
            if not self._host_is_local() or not self._origin_is_local():
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "BRIDGE_FORBIDDEN",
                    "This request did not come from the local VyDrill service.",
                )
                return False
            if not self._token_ok(query):
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED,
                    "BRIDGE_UNAUTHORIZED",
                    "Invalid or missing session token.",
                )
                return False
            return True

        # -- routing ------------------------------------------------------

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            path = parts.path

            if path == "/api/v1/health":
                if not self._host_is_local() or not self._origin_is_local():
                    self._send_error_json(
                        HTTPStatus.FORBIDDEN,
                        "BRIDGE_FORBIDDEN",
                        "This request did not come from the local VyDrill service.",
                    )
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "app": APP_NAME, "version": __version__},
                )
                return

            if path == "/api/v1/events":
                self._serve_events(query)
                return

            if path.startswith("/api/v1/stream/"):
                stream_name = path[len("/api/v1/stream/") :]
                if not stream_name or "/" in stream_name:
                    self._send_error_json(
                        HTTPStatus.NOT_FOUND, "BRIDGE_NOT_FOUND", "Unknown endpoint."
                    )
                    return
                session_id = _stream_session_id(stream_name)
                self._serve_stream(session_id, query)
                return

            if path in {"/", "/index.html"}:
                # The native window and a normal local browser use the same
                # compiled application. Serving this local-only root installs
                # the private session cookie that authorizes the commands,
                # events, media and assets used by the interface.
                if not self._host_is_local() or not self._origin_is_local():
                    self._send_error_json(
                        HTTPStatus.FORBIDDEN,
                        "BRIDGE_FORBIDDEN",
                        "This request did not come from the local VyDrill service.",
                    )
                    return
                self._serve_index()
                return

            # Every other path is an interface asset. It requires the private
            # cookie installed by the root or the explicit session token.
            if not self._authorised(query):
                return
            self._serve_static(path)

        def do_POST(self) -> None:
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            if not self._authorised(query):
                return

            if not parts.path.startswith("/api/v1/"):
                self._send_error_json(
                    HTTPStatus.NOT_FOUND, "BRIDGE_NOT_FOUND", "Unknown endpoint."
                )
                return

            command = parts.path[len("/api/v1/") :]
            if not command or "/" in command:
                self._send_error_json(
                    HTTPStatus.NOT_FOUND, "BRIDGE_NOT_FOUND", "Unknown endpoint."
                )
                return

            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > 8 * 1024 * 1024:
                self._send_error_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    "BRIDGE_PAYLOAD_TOO_LARGE",
                    "The request payload is too large.",
                    close=True,
                )
                return

            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BRIDGE_INVALID_JSON",
                    "The request body is not valid JSON.",
                )
                return
            if not isinstance(payload, dict):
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BRIDGE_INVALID_JSON",
                    "The request body must be a JSON object.",
                )
                return

            # ``window.raise`` is a shell command rather than an engine one:
            # it brings this process's own window to the front. It is handled
            # here so the engine's command allowlist stays untouched.
            if command == "window.raise":
                raised = False
                if bridge.on_raise_window is not None:
                    raised = bridge.on_raise_window()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "protocol_version": 1,
                        "request_id": secrets.token_hex(8),
                        "type": "response",
                        "ok": True,
                        "payload": {"raised": raised},
                    },
                )
                return

            request = {
                "protocol_version": 1,
                "request_id": secrets.token_hex(8),
                "type": command,
                "payload": payload,
            }
            response = bridge.engine.handle_message(request)
            self._send_json(HTTPStatus.OK, response)

        # -- content ------------------------------------------------------

        def _serve_index(self) -> None:
            """Serve the production interface and authorize its browser session."""
            if bridge.static_dir is None:
                self._send_missing_ui()
                return

            if _uses_legacy_android_ui(self.headers.get("User-Agent")):
                index = bridge.static_dir / "legacy" / "index.html"
            else:
                index = bridge.static_dir / "index.html"
            if not index.is_file():
                # Never fall back to the modern bundle for an old WebView:
                # it cannot execute the bundle, and doing so would hide a
                # missing legacy build behind a blank application.
                self._send_missing_ui()
                return
            body = index.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Set-Cookie",
                f"{TOKEN_COOKIE}={quote(bridge.token, safe='')}; HttpOnly; SameSite=Strict; Path=/",
            )
            self.send_header("Content-Security-Policy", _content_security_policy(body))
            self.end_headers()
            self.wfile.write(body)

        def _serve_static(self, path: str) -> None:
            if bridge.static_dir is None:
                self._send_missing_ui()
                return

            relative = path.lstrip("/")
            if not relative:
                self._serve_index()
                return

            candidate = (bridge.static_dir / relative).resolve()
            try:
                candidate.relative_to(bridge.static_dir.resolve())
            except ValueError:
                self._send_error_json(
                    HTTPStatus.FORBIDDEN, "BRIDGE_FORBIDDEN", "Invalid asset path."
                )
                return
            if not candidate.is_file():
                self._send_error_json(
                    HTTPStatus.NOT_FOUND, "BRIDGE_NOT_FOUND", "Unknown asset."
                )
                return

            content_type = _STATIC_ASSET_MIME_TYPES.get(
                candidate.suffix.lower(), mimetypes.guess_type(candidate.name)[0]
            )
            body = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type", content_type or "application/octet-stream"
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_missing_ui(self) -> None:
            body = (
                b"<!doctype html><html><head><meta charset='utf-8'>"
                b"<title>VyDrill</title>"
                b"<style>body{font-family:system-ui,sans-serif;margin:3rem auto;max-width:40rem;"
                b"line-height:1.6;color:#202238}h1{color:#6355D9}code{background:#f0f1f8;"
                b"padding:.15rem .4rem;border-radius:.3rem}</style></head><body>"
                b"<h1>VyDrill</h1>"
                b"<p>The user interface has not been built yet.</p>"
                b"<p>Run <code>npm --prefix apps/desktop/frontend install && "
                b"npm --prefix apps/desktop/frontend run build</code> and start VyDrill again, "
                b"or point <code>VYDRILL_UI_DIR</code> at an existing build.</p>"
                b"</body></html>"
            )
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        # -- events --------------------------------------------------------

        def _serve_events(self, query: dict[str, list[str]]) -> None:
            if not self._authorised(query):
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            queue = bridge.broadcaster.subscribe()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                for message in _iter_events(queue):
                    if message is None:
                        # Keep-alive: a comment, so the UI ignores it.
                        self.wfile.write(b": keepalive\n\n")
                    else:
                        data = json.dumps(message)
                        self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                bridge.broadcaster.unsubscribe(queue)

        # -- streaming ----------------------------------------------------

        def _serve_stream(self, session_id: str, query: dict[str, list[str]]) -> None:
            """Serve the bytes of one streaming playback session.

            The bridge is the only component that touches the network on
            behalf of the player: it relays the source's own bytes — or the
            merged file from the cache — and honours the byte ranges the
            player asks for when the user seeks.
            """
            if not self._authorised(query):
                return

            service = bridge.stream_service
            if service is None:
                self._send_error_json(
                    HTTPStatus.NOT_FOUND,
                    "STREAM_UNAVAILABLE",
                    "Streaming is not available in this session.",
                )
                return

            session = service.get(session_id)
            if session is None:
                self._send_error_json(
                    HTTPStatus.NOT_FOUND,
                    "STREAM_NOT_FOUND",
                    "This stream session has expired. Open the video again.",
                )
                return

            if not session.ready:
                self._send_error_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "STREAM_NOT_READY",
                    "The stream is still being prepared.",
                )
                return

            if session.mode == "prepare" and session.local_path is not None:
                self._serve_local_media(session.local_path, session.content_type)
                return

            if session.mode == "live" and session.local_path is not None:
                self._serve_live_media(session)
                return

            self._serve_upstream_media(session)

        def _serve_live_media(self, session: Any) -> None:
            """Serve a stream that is still being written to the cache.

            The file grows while it is being read, so the response has no
            length: it is sent in chunks as the writer produces them. The
            player treats it as a live stream and starts playing straight
            away, rather than waiting for a file that is not finished yet.

            A range request is answered with **206 Partial Content** and a
            ``Content-Range`` header. Answering a range request with ``200``
            would tell the player that the bytes start at the beginning of
            the file, so a seek would restart the video from the top — the
            "the whole video glitches when I move the slider" bug. The
            complete length is unknown while the file grows, so it is
            reported as ``*``.
            """
            path = session.local_path
            if path is None:
                self._send_error_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "STREAM_NOT_READY",
                    "The stream is still being prepared.",
                )
                return

            # Give the writer a moment to produce its first bytes.
            deadline = time.time() + LIVE_START_TIMEOUT
            size = 0
            while True:
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                if size > 0 or time.time() >= deadline:
                    break
                time.sleep(0.1)

            if size <= 0:
                self._send_error_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "STREAM_NOT_READY",
                    "The stream did not start. Try another quality.",
                )
                return

            start = 0
            partial = False
            requested = self.headers.get("Range")
            if requested:
                wanted = _range_start(requested)
                if wanted is not None and wanted >= size:
                    if _writer_finished(session):
                        self._send_range_not_satisfiable(size)
                        return
                    # The position the player asked for has not been written
                    # yet. The writer is still running, so it may arrive.
                    if not _wait_for_size(path, wanted + 1, LIVE_SEEK_TIMEOUT):
                        self._send_range_not_satisfiable(size)
                        return
                    size = _file_size(path)
                if wanted is not None and wanted < size:
                    start = wanted
                    partial = True

            if partial:
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", session.content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{max(start, size - 1)}/*")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
            else:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", session.content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

            try:
                with path.open("rb") as handle:
                    handle.seek(start)
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            # Nothing new yet. Wait for the writer, unless it
                            # has finished and the file is complete.
                            if _writer_finished(session):
                                chunk = handle.read(65536)
                                if not chunk:
                                    break
                            else:
                                time.sleep(0.15)
                                continue
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self.wfile.write(chunk)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _send_range_not_satisfiable(self, size: int) -> None:
            """Tell the player that the range it asked for cannot be served."""
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def _serve_local_media(self, path: Path, content_type: str) -> None:
            """Serve a file from the cache, honouring byte ranges."""
            try:
                size = path.stat().st_size
            except OSError:
                self._send_error_json(
                    HTTPStatus.NOT_FOUND,
                    "STREAM_FILE_MISSING",
                    "The prepared stream file is gone.",
                )
                return

            requested = _parse_range(self.headers.get("Range"), size)
            if requested is None and self.headers.get("Range"):
                # A range was asked for and cannot be satisfied.
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if requested is None:
                start, end = 0, size - 1
                status = HTTPStatus.OK
            else:
                start, end = requested
                status = HTTPStatus.PARTIAL_CONTENT

            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()

            try:
                with path.open("rb") as handle:
                    handle.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = handle.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _serve_upstream_media(self, session: Any) -> None:
            """Relay the source's own bytes for a proxied stream."""
            url = getattr(session, "upstream_url", None)
            if not url:
                self._send_error_json(
                    HTTPStatus.BAD_GATEWAY,
                    "STREAM_UNAVAILABLE",
                    "The stream has no source address.",
                )
                return

            request = urllib.request.Request(url, method="GET")
            # The headers the source handed out with the format are replayed:
            # several sites refuse a request without their referer.
            for key, value in (getattr(session, "headers", None) or {}).items():
                try:
                    request.add_header(key, value)
                except Exception:  # pragma: no cover - defensive
                    continue
            requested_range = self.headers.get("Range")
            if requested_range:
                request.add_header("Range", requested_range)

            try:
                upstream = urllib.request.urlopen(
                    request,
                    timeout=30,
                    context=_upstream_ssl_context(),
                )
            except Exception as exc:
                self._send_error_json(
                    HTTPStatus.BAD_GATEWAY,
                    "STREAM_UPSTREAM_FAILED",
                    f"The source refused the stream: {exc}"[:300],
                )
                return

            with upstream:
                content_type = (
                    upstream.headers.get("Content-Type")
                    or getattr(session, "content_type", "video/mp4")
                )
                content_length = upstream.headers.get("Content-Length")
                content_range = upstream.headers.get("Content-Range")

                self.send_response(upstream.status)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                if content_range:
                    self.send_header("Content-Range", content_range)
                if content_length:
                    self.send_header("Content-Length", content_length)
                    self.end_headers()
                    self._relay_fixed(upstream, int(content_length))
                else:
                    # The source used chunked encoding. The length is unknown,
                    # so the same framing is passed on.
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self._relay_chunked(upstream)

        def _relay_fixed(self, upstream: Any, length: int) -> None:
            """Relay exactly ``length`` bytes from the upstream response."""
            remaining = length
            try:
                while remaining > 0:
                    chunk = upstream.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True
                return
            if remaining > 0:
                # The upstream ended early; the connection cannot be reused.
                self.close_connection = True

        def _relay_chunked(self, upstream: Any) -> None:
            """Relay a chunked upstream response, keeping the framing."""
            try:
                while True:
                    chunk = upstream.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                    self.wfile.write(chunk)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

    return BridgeHandler


def _stream_session_id(stream_name: str) -> str:
    """Return the session id from a playback path component.

    New clients include the media container in the URL so Android's media
    stack can select an extractor.  The extension is part of the address,
    not part of the session id, so it is removed before the lookup.  The
    extensionless form remains valid for clients created before the fix.
    """
    stem, separator, extension = stream_name.rpartition(".")
    if separator and extension.lower() in STREAM_MEDIA_EXTENSIONS:
        return stem
    return stream_name


#: A byte range request, as sent by a media player when the user seeks.
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

#: How long the bridge waits for the writer of a live stream to reach a
#: position the player asked for, in seconds.
LIVE_SEEK_TIMEOUT = 30.0


def _writer_finished(session: Any) -> bool:
    """Whether the process filling a live stream's file has finished.

    A session without a writer — one that was prepared the old way — counts
    as finished, because the file behind it will not grow any more.
    """
    process = getattr(session, "process", None)
    if process is None:
        return True
    try:
        return process.poll() is not None
    except Exception:  # pragma: no cover - defensive
        return True


def _file_size(path: Path) -> int:
    """Return the size of a file, or zero when it cannot be read."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _wait_for_size(path: Path, wanted: int, timeout: float) -> bool:
    """Wait until a growing file reaches a size.

    A live stream is written while it is served, so a seek to a position
    that has not been written yet has to wait for the writer to catch up.
    Returns whether the size was reached within the timeout.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if _file_size(path) >= wanted:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _range_start(header: str | None) -> int | None:
    """Return the first byte a range request asks for.

    The size of the resource is not known while a live stream is growing, so
    the position is returned on its own: the caller decides whether it can
    be served yet.
    """
    if not header:
        return None
    match = _RANGE_RE.match(header.strip())
    if not match:
        return None
    raw_start = match.group(1)
    if not raw_start:
        # A suffix range ("bytes=-500") asks for the end of the resource.
        return None
    try:
        return int(raw_start)
    except ValueError:  # pragma: no cover - the regex only matches digits
        return None


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Parse a ``Range`` header into an inclusive ``(start, end)`` pair.

    Returns ``None`` when the header is absent or cannot be satisfied. A
    suffix range (``bytes=-500``) is resolved against the total size.
    """
    if not header:
        return None
    match = _RANGE_RE.match(header.strip())
    if not match:
        return None
    raw_start, raw_end = match.group(1), match.group(2)
    if not raw_start and not raw_end:
        return None
    if not raw_start:
        length = int(raw_end)
        if length <= 0:
            return None
        start = max(0, size - length)
        end = size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else size - 1
    if size <= 0 or start >= size or start > end:
        return None
    return start, min(end, size - 1)


#: An inline ``<script>`` element without a ``src`` attribute.
_INLINE_SCRIPT_RE = re.compile(
    rb"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script\s*>",
    re.IGNORECASE | re.DOTALL,
)

#: A real ``src`` attribute on a script element.
#:
#: The legacy bundle's bootstrap script uses ``data-src`` to carry the URL
#: that its inline ``System.import`` call loads.  A substring check for
#: ``src`` mistakes that data attribute for the real one and leaves the
#: bootstrap outside the CSP hashes, which makes Chromium 37 render a blank
#: application.
_SCRIPT_SRC_ATTRIBUTE_RE = re.compile(
    rb"(?:^|\s)src(?:\s*=|\s|$)",
    re.IGNORECASE,
)


def _content_security_policy(index_html: bytes) -> str:
    """Build the Content-Security-Policy for the interface's index page.

    The page carries one small inline script — the one that applies the
    stored theme before the first paint. ``script-src 'self'`` alone would
    block it, and ``'unsafe-inline'`` would defeat the point of the policy,
    so the script is allowed by its SHA-256 hash instead: the browser runs
    exactly this script and nothing else.

    ``media-src`` allows ``blob:`` as well as the bridge's own addresses. A
    live stream is fed to the player through a media source, and the address
    of that source is a blob address; without it the browser refuses the
    media and the video never starts.
    """
    hashes = [
        f"'sha256-{_sha256_hash(body)}'"
        for attrs, body in _INLINE_SCRIPT_RE.findall(index_html)
        if not _SCRIPT_SRC_ATTRIBUTE_RE.search(attrs)
    ]
    script_src = " ".join(["'self'", *hashes])
    return (
        f"default-src 'self'; img-src 'self' data: https:; "
        f"style-src 'self' 'unsafe-inline'; connect-src 'self'; "
        f"media-src 'self' blob:; script-src {script_src}; font-src 'self' data:"
    )


def _sha256_hash(body: bytes) -> str:
    """Return the base64 SHA-256 digest CSP uses to whitelist a script."""
    return base64.b64encode(hashlib.sha256(body).digest()).decode("ascii")


def _iter_events(
    queue: Queue[dict[str, Any]],
) -> Iterator[dict[str, Any] | None]:
    """Yield queued events; ``None`` means "nothing happened, keep the stream alive"."""
    while True:
        try:
            yield queue.get(timeout=SSE_KEEPALIVE_SECONDS)
        except Exception:
            yield None
