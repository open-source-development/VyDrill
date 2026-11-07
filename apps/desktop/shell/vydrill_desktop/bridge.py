"""The local bridge between the desktop shell and the media engine.

The bridge is a **loopback-only** HTTP server that exposes exactly three
things:

``GET  /``                 the compiled user interface
``POST /api/v1/<command>`` one engine command
``GET  /api/v1/events``    a server-sent-event stream of engine events

Security model (architecture §16):

* the server binds to ``127.0.0.1`` on a random, OS-assigned port;
* every request must present the per-session token, which is generated when
  the application starts and handed to the UI in the opening URL;
* the ``Host`` and ``Origin`` headers are checked, which blocks DNS
  rebinding and cross-site requests from a page in the user's browser;
* no CORS headers are sent, so a browser on another origin cannot read any
  response;
* static file serving is confined to the UI asset directory.

The bridge never executes a command supplied by the request body: it hands
the command name to the engine's allowlist, which rejects anything it does
not know.
"""

from __future__ import annotations

import contextlib
import json
import logging
import mimetypes
import os
import secrets
import threading
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import APP_NAME, __version__
from .assets import resolve_static_dir

logger = logging.getLogger("vydrill.bridge")

#: Header used to carry the session token.
TOKEN_HEADER = "X-VyDrill-Token"

#: Query parameter used to carry the session token (for EventSource, which
#: cannot set request headers).
TOKEN_PARAM = "token"

#: Environment variable that overrides the generated session token.
TOKEN_ENV = "VYDRILL_BRIDGE_TOKEN"

#: How many events may queue for one slow client before it is disconnected.
EVENT_QUEUE_LIMIT = 512

#: Keep-alive interval for the event stream, in seconds.
SSE_KEEPALIVE_SECONDS = 15.0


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
    ) -> None:
        self.engine = engine
        self.static_dir = static_dir if static_dir is not None else resolve_static_dir()
        self.host = host
        self._requested_port = port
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
            return bool(query_token) and secrets.compare_digest(query_token, bridge.token)

        def _authorised(self, query: dict[str, list[str]]) -> bool:
            if not self._host_is_local() or not self._origin_is_local():
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "BRIDGE_FORBIDDEN",
                    "This request did not come from the VyDrill window.",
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
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "app": APP_NAME, "version": __version__},
                )
                return

            if path == "/api/v1/events":
                self._serve_events(query)
                return

            if not self._authorised(query):
                return

            if path in {"/", "/index.html"}:
                self._serve_index()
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
            if bridge.static_dir is None:
                self._send_missing_ui()
                return
            index = bridge.static_dir / "index.html"
            if not index.is_file():
                self._send_missing_ui()
                return
            body = index.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data: https:; "
                "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
                "script-src 'self'; font-src 'self' data:",
            )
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

            content_type, _ = mimetypes.guess_type(candidate.name)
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

    return BridgeHandler


def _iter_events(
    queue: Queue[dict[str, Any]],
) -> Iterator[dict[str, Any] | None]:
    """Yield queued events; ``None`` means "nothing happened, keep the stream alive"."""
    while True:
        try:
            yield queue.get(timeout=SSE_KEEPALIVE_SECONDS)
        except Exception:
            yield None
