"""Start the shared VyDrill engine inside the Android application.

The Android shell deliberately reuses the desktop engine, IPC allowlist and
protected loopback bridge.  The only mobile-specific piece is this lifecycle
wrapper: it owns the process, keeps port 5000 available for python-for-
android's WebView loader and shuts the engine down cleanly.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from vydrill_desktop.bridge import BridgeServer


def _configure_tls_trust() -> None:
    """Use the bundled Mozilla CA roots for every HTTPS component.

    Android does not expose its system trust store in the PEM layout expected
    by OpenSSL, and the bundled OpenSSL build has no compiled-in CA file.  A
    pinned certifi bundle gives CPython, yt-dlp and FFmpeg the same explicit
    trust roots on every supported Android release.
    """
    import certifi

    bundle = Path(certifi.where())
    if not bundle.is_file():
        raise RuntimeError(f"The bundled CA certificate file is missing: {bundle}")

    bundle_text = str(bundle)
    os.environ["SSL_CERT_FILE"] = bundle_text
    os.environ["SSL_CERT_DIR"] = str(bundle.parent)
    os.environ["CURL_CA_BUNDLE"] = bundle_text
    os.environ["REQUESTS_CA_BUNDLE"] = bundle_text

#: The python-for-android webview bootstrap always loads this port.
HOST = "127.0.0.1"
PORT = 5000

#: Environment variable shared with the Android startup watchdog.
READY_TIMEOUT_ENV = "VYDRILL_READY_TIMEOUT_SECONDS"


def _ready_timeout_from_environment() -> float:
    """Read the engine-health timeout supplied by the Android shell."""
    raw = os.environ.get(READY_TIMEOUT_ENV, "").strip()
    if not raw:
        return 90.0
    try:
        value = float(raw)
    except ValueError:
        return 90.0
    return max(10.0, min(600.0, value))


#: How long startup may take before the shell reports a failure.
READY_TIMEOUT_SECONDS = _ready_timeout_from_environment()

#: App-private file used to report Python startup state to the Android shell.
STARTUP_STATUS_ENV = "VYDRILL_STARTUP_STATUS"

#: Maximum exception text copied into the startup status file.
STARTUP_MESSAGE_LIMIT = 500

_lock = threading.RLock()
#: Serializes native foreground-service publications for download jobs.
_download_publish_lock = threading.Lock()
_application: Any | None = None
_bridge: BridgeServer | None = None

#: Active Android download jobs, keyed by their engine job id.
_download_jobs: dict[str, dict[str, Any]] = {}

#: The last state published to Android's download foreground service.
_download_service_signature: tuple[Any, ...] | None = None

#: Stops the Android foreground-service timeout monitor.
_download_timeout_stop = threading.Event()

#: The last Android data-sync timeout event already handled by this process.
_download_timeout_event_id = 0

#: Job states that need Android's download foreground service.
_ACTIVE_DOWNLOAD_STATES = frozenset(
    {"QUEUED", "DOWNLOADING", "PROCESSING", "VERIFYING"}
)


def _health_ok(timeout: float = 0.75) -> bool:
    """Return whether the public bridge health route is answering."""
    connection = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        connection.request("GET", "/api/v1/health")
        response = connection.getresponse()
        if response.status != 200:
            return False
        payload = json.loads(response.read().decode("utf-8"))
        return payload.get("ok") is True and payload.get("app") == "VyDrill"
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


def _wait_for_health(timeout: float = READY_TIMEOUT_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _health_ok():
            return True
        time.sleep(0.1)
    return False


def _write_startup_status(
    state: str,
    *,
    message: str = "",
    error_type: str = "",
) -> None:
    """Publish one startup state to the Android shell.

    The status file is app-private and written atomically so the Java side
    never reads a half-written JSON object.  A status-file failure must not
    hide the original startup result, so it is reported only on stderr.
    """
    configured = os.environ.get(STARTUP_STATUS_ENV, "").strip()
    if not configured:
        return
    path = Path(configured)
    payload = {
        "state": state,
        "message": message[:STARTUP_MESSAGE_LIMIT],
        "error_type": error_type[:120],
    }
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        print(f"Could not write the VyDrill startup status: {exc}", file=sys.stderr, flush=True)


def _cancel_downloads_after_native_timeout() -> None:
    """Cancel transfers whose Android foreground-service lifetime ended."""
    with _lock:
        application = _application
        job_ids = list(_download_jobs)
    for job_id in job_ids:
        try:
            worker_pool = getattr(application, "worker_pool", None)
            if worker_pool is not None:
                worker_pool.cancel(job_id)
            jobs = getattr(application, "jobs", None)
            if jobs is not None:
                jobs.cancel(job_id)
        except Exception as exc:
            print(
                f"Could not cancel the timed-out VyDrill download {job_id}: {exc}",
                file=sys.stderr,
                flush=True,
            )


def _observe_download_timeout_event(event_id: int) -> bool:
    """Handle one new Android data-sync timeout event.

    Android 15 can end more than one data-sync foreground-service lifetime in
    a process.  Event ids make each expiry distinct, so the monitor can
    cancel the affected transfers and remain alive for the next one.
    """
    global _download_timeout_event_id

    try:
        normalized = max(0, int(event_id))
    except (TypeError, ValueError):
        return False
    if normalized <= _download_timeout_event_id:
        return False
    _download_timeout_event_id = normalized
    _cancel_downloads_after_native_timeout()
    return True


def _monitor_download_service_timeout() -> None:
    """Watch Android's data-sync foreground-service timeout events.

    The wait is deliberately a lazy two seconds rather than a tight loop:
    a thread that wakes the interpreter twice a second for the whole
    application lifetime keeps a phone from ever settling into its idle
    state, and Android's own data-sync timeout leaves minutes of headroom
    that a two-second detection delay never exhausts.
    """
    while not _download_timeout_stop.wait(2.0):
        with _lock:
            active = any(
                str(item.get("state") or "").upper() in _ACTIVE_DOWNLOAD_STATES
                for item in _download_jobs.values()
            )
        if not active:
            continue
        try:
            from vydrill_engine.platform.android import download_timeout_event_id

            _observe_download_timeout_event(download_timeout_event_id())
        except Exception as exc:
            print(
                f"Could not check the Android download-service timeout: {exc}",
                file=sys.stderr,
                flush=True,
            )


def _publish_android_download_state(
    job_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Mirror the engine's job lifecycle into Android's download service.

    The engine keeps the transfer alive in its own worker thread.  Android
    additionally needs a foreground service while the app is in the
    background, and that service must begin while a job is queued (normally
    while the app is still visible) so a later background start is allowed.

    Only a successful native publication is remembered.  A transient refusal
    from Android must therefore be retried by the next lifecycle event
    instead of leaving the transfer without its foreground-service lifetime.
    """
    global _download_service_signature

    with _download_publish_lock:
        with _lock:
            record = _download_jobs.get(job_id)
            if event_type == "job.created":
                record = {
                    "title": str(payload.get("title") or "").strip(),
                    "state": "QUEUED",
                    "percent": 0.0,
                }
                _download_jobs[job_id] = record
            elif record is not None:
                if event_type == "job.started":
                    record["state"] = "DOWNLOADING"
                elif event_type == "job.state_changed":
                    state = str(payload.get("state") or "").upper()
                    record["state"] = state
                    if state in {"COMPLETED", "FAILED", "CANCELLED"}:
                        _download_jobs.pop(job_id, None)
                elif event_type == "job.progress":
                    with contextlib.suppress(TypeError, ValueError):
                        record["percent"] = max(
                            0.0,
                            min(100.0, float(payload.get("percent") or 0.0)),
                        )
                if event_type in {"job.completed", "job.failed", "job.cancelled"}:
                    _download_jobs.pop(job_id, None)

            active_records = [
                item
                for item in _download_jobs.values()
                if str(item.get("state") or "").upper() in _ACTIVE_DOWNLOAD_STATES
            ]
            count = len(active_records)
            percent = max(
                (float(item.get("percent") or 0.0) for item in active_records),
                default=0.0,
            )
            title = next(
                (
                    str(item.get("title") or "").strip()
                    for item in active_records
                    if str(item.get("title") or "").strip()
                ),
                "",
            )
            signature = (count, int(percent), title)
            if signature == _download_service_signature:
                return

        # The native endpoint exists only in the Android shell.  Importing it
        # lazily keeps the desktop entry point and its tests independent of it.
        if not os.environ.get("VYDRILL_NATIVE_URL", "").strip():
            with _lock:
                _download_service_signature = signature
            return
        try:
            from vydrill_engine.platform.android import set_download_active

            published = set_download_active(
                count > 0,
                count=count,
                title=title or None,
                percent=percent,
            )
        except Exception as exc:
            # The transfer belongs to the engine and must not be stopped merely
            # because Android could not publish a notification.
            print(
                f"Could not update the Android download service: {exc}",
                file=sys.stderr,
                flush=True,
            )
            return
        if published:
            with _lock:
                _download_service_signature = signature


def _publish_engine_event(
    bridge: BridgeServer,
    job_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Publish one engine event and mirror its download state to Android."""
    try:
        bridge.publish_event(job_id, event_type, payload)
    finally:
        _publish_android_download_state(job_id, event_type, payload)


def start_service(
    data_root: str,
    config_root: str,
    output_dir: str,
) -> str:
    """Start the engine and bridge and return the authorized WebView URL."""
    global _application, _bridge

    with _lock:
        if _bridge is not None:
            return _bridge.url

        # Configure trust before importing the engine: its HTTP and yt-dlp
        # modules may create their default SSL context during import.
        _configure_tls_trust()
        from vydrill_desktop.assets import resolve_static_dir
        from vydrill_desktop.bridge import BridgeServer
        from vydrill_engine.application.bootstrap import build_application
        from vydrill_engine.ipc.server import IpcServer

        static_dir = resolve_static_dir()
        if (
            static_dir is None
            or not (static_dir / "index.html").is_file()
            or not (static_dir / "legacy" / "index.html").is_file()
        ):
            raise RuntimeError(
                "The production VyDrill frontends are not packaged. "
                "Build and include vydrill_desktop/static with its legacy bundle."
            )

        Path(data_root).mkdir(parents=True, exist_ok=True)
        Path(config_root).mkdir(parents=True, exist_ok=True)
        Path(output_dir).mkdir(parents=True, exist_ok=True)

        application = build_application(
            data_root=data_root,
            config_root=config_root,
            portable=False,
        )
        bridge: BridgeServer | None = None
        try:
            # Android always writes into app-owned staging storage first and
            # exports the verified result through MediaStore or the SAF tree
            # selected by the user.
            application.settings_repo.set("output_dir", output_dir)

            engine = IpcServer(application)
            bridge = BridgeServer(
                engine,
                static_dir=static_dir,
                host=HOST,
                port=PORT,
                stream_service=application.stream,
            )
            application.set_event_sink(
                lambda job_id, event_type, payload: _publish_engine_event(
                    bridge,
                    job_id,
                    event_type,
                    payload,
                )
            )
            application.start()
            bridge.start()
            if not _wait_for_health():
                raise TimeoutError("The VyDrill bridge did not become healthy.")
        except BaseException:
            if bridge is not None:
                with contextlib.suppress(Exception):
                    bridge.stop()
            with contextlib.suppress(Exception):
                application.stop()
            raise

        _application = application
        _bridge = bridge
        return bridge.url


def stop_service() -> None:
    """Stop the bridge first and then the engine."""
    global _application, _bridge, _download_service_signature

    _download_timeout_stop.set()
    with _download_publish_lock:
        with _lock:
            bridge = _bridge
            application = _application
            _bridge = None
            _application = None
            _download_jobs.clear()
            _download_service_signature = None

        if os.environ.get("VYDRILL_NATIVE_URL", "").strip():
            try:
                from vydrill_engine.platform.android import set_download_active

                set_download_active(False, count=0)
            except Exception:
                pass

        try:
            if bridge is not None:
                bridge.stop()
        finally:
            if application is not None:
                application.stop()


def _android_roots() -> tuple[str, str, str]:
    """Read the app-owned roots supplied by ``VyDrillActivity``."""
    data_root = os.environ.get("VYDRILL_DATA_ROOT", "").strip()
    config_root = os.environ.get("VYDRILL_CONFIG_ROOT", "").strip()
    output_dir = os.environ.get("VYDRILL_DOWNLOAD_DIR", "").strip()
    if not data_root or not config_root or not output_dir:
        raise RuntimeError(
            "VYDRILL_DATA_ROOT, VYDRILL_CONFIG_ROOT and "
            "VYDRILL_DOWNLOAD_DIR are required."
        )
    return data_root, config_root, output_dir


def main() -> int:
    """Run the Android application service until the process is stopped."""
    _write_startup_status("starting")
    try:
        data_root, config_root, output_dir = _android_roots()
        url = start_service(data_root, config_root, output_dir)
    except Exception as exc:
        _write_startup_status(
            "error",
            message=str(exc) or type(exc).__name__,
            error_type=type(exc).__name__,
        )
        print(f"Could not start VyDrill: {exc}", file=sys.stderr, flush=True)
        return 1

    _write_startup_status("ready")
    print(f"VyDrill Android bridge ready at {url}", flush=True)
    _download_timeout_stop.clear()
    threading.Thread(
        target=_monitor_download_service_timeout,
        name="VyDrillDownloadTimeoutMonitor",
        daemon=True,
    ).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        stop_service()
    return 0


__all__ = ["main", "start_service", "stop_service"]
