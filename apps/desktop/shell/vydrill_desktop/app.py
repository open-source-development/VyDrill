"""Application entry point for the VyDrill desktop shell.

The shell owns the lifecycle:

1. compose the engine (database, adapters, queue, FFmpeg),
2. start the loopback bridge that serves the interface and the commands,
3. open the native desktop window,
4. shut everything down cleanly when the window closes.

The native window and a normal browser on this machine use the same bridge,
the same production frontend and the same engine. The plain loopback URL is
available to browser users, while the desktop window keeps its tokenized
opening URL.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from types import FrameType

from vydrill_engine.application.bootstrap import build_application
from vydrill_engine.ipc.server import IpcServer
from vydrill_engine.platform.paths import resolve_paths

from . import APP_NAME, APP_TAGLINE, __version__
from .assets import read_manifest, resolve_static_dir
from .bridge import BridgeServer
from .single_instance import (
    InstanceLock,
    acquire,
    holder_is_alive,
    published_bridge,
)
from .window import (
    WindowResult,
    close_window,
    open_in_browser,
    open_window,
    raise_window,
)

logger = logging.getLogger("vydrill.app")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vydrill",
        description=f"{APP_NAME} — {APP_TAGLINE}. A desktop media acquisition app.",
    )
    parser.add_argument(
        "--version", action="version", version=f"{APP_NAME} {__version__}"
    )
    parser.add_argument(
        "--no-window",
        action="store_true",
        help=(
            "Start the shared local service without opening the native window. "
            "The same full application remains available in a local browser."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Preferred port for the local service (0 = choose automatically).",
    )
    parser.add_argument(
        "--data-root",
        default=None,
        help="Override the folder that holds the database, logs and cache.",
    )
    parser.add_argument(
        "--config-root",
        default=None,
        help="Override the folder that holds configuration.",
    )
    parser.add_argument(
        "--portable",
        action="store_true",
        help="Store all application data beside the application.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print engine log lines to the terminal.",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def _raise_running_window(port: int, token: str) -> bool:
    """Ask an already-running instance to bring its window to the front.

    The request goes to the other instance's own bridge, over loopback, with
    that instance's token — the same channel the interface itself uses.
    """
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/window.raise",
        data=b"{}",
        headers={"Content-Type": "application/json", "X-VyDrill-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, OSError, ValueError):
        return False
    payload = body.get("payload") if isinstance(body, dict) else None
    return bool(isinstance(payload, dict) and payload.get("raised"))


def _bridge_is_alive(port: int) -> bool:
    """Whether the instance's local service still answers its health route."""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/v1/health", timeout=3
        ) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


#: What became of the instance that held the lock while this launch waited.
HOLDER_CLOSED = "closed"
HOLDER_RAISED = "raised"
HOLDER_UNREACHED = "unreached"


def _wait_for_the_holder(lock: InstanceLock, timeout: float = 20.0) -> str:
    """Wait for the copy that holds the lock to finish or show itself.

    A window that is closing keeps its lock until the engine has shut down,
    which takes a moment.  A new launch that arrives in that window used to
    find the lock, fail to raise the closing window and give up — the
    application appeared to stop before it had even opened.  Waiting for the
    lock to be released lets the new launch take over instead.

    A copy that is still *starting* publishes its bridge address as soon as
    it listens, so the wait also notices that case and brings that window to
    the front instead of waiting for the whole timeout.

    Returns ``HOLDER_CLOSED``, ``HOLDER_RAISED`` or ``HOLDER_UNREACHED``.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not lock.path.exists():
            return HOLDER_CLOSED
        if not holder_is_alive(lock):
            return HOLDER_CLOSED
        address = published_bridge(lock)
        if address is not None:
            port, token = address
            if _raise_running_window(port, token):
                return HOLDER_RAISED
        time.sleep(0.25)
    return HOLDER_UNREACHED


def _already_running(lock: InstanceLock) -> bool:
    """Handle a second copy of the application starting.

    The user gets the window they already had, brought to the front, rather
    than a second window in exactly the same place that hides the first one.

    Returns ``True`` when the existing instance was handled and this launch
    should exit. Returns ``False`` only when the holder is a windowless
    instance whose service no longer answers: such an invisible leftover
    would otherwise keep every future window launch from ever opening, so
    the caller takes the lock over and starts normally.
    """
    if lock.existing_no_window:
        print(
            f"{APP_NAME} is already running as a background service "
            "(started with --no-window).",
            flush=True,
        )
        if lock.existing_port is not None and _bridge_is_alive(lock.existing_port):
            print(
                f"The full application is available at "
                f"http://127.0.0.1:{lock.existing_port}/ in a local browser. "
                "Stop that service to run the windowed application.",
                flush=True,
            )
            return True
        print(
            "That service no longer answers, so this launch is taking over.",
            flush=True,
        )
        with contextlib.suppress(OSError):
            lock.path.unlink()
        return False

    print(
        f"{APP_NAME} is already running. Bringing its window to the front.",
        flush=True,
    )
    if (
        lock.existing_port is not None
        and lock.existing_token
        and _raise_running_window(lock.existing_port, lock.existing_token)
    ):
        return True

    # The window could not be reached.  The most common reason is that the
    # other copy is on its way out: it still holds the lock, but its window
    # is already gone.  Waiting for it to finish lets this launch continue
    # instead of stopping before anything appears on the screen.
    print(
        "The running window could not be reached — it may be closing.",
        flush=True,
    )
    outcome = _wait_for_the_holder(lock)
    if outcome == HOLDER_RAISED:
        print(
            "The running window has appeared, so it was brought to the front.",
            flush=True,
        )
        return True
    if outcome == HOLDER_CLOSED:
        print(
            "The previous copy has closed, so this launch is taking over.",
            flush=True,
        )
        return False

    print(
        "Could not reach the running window — it may be starting up. "
        "Look for it in the taskbar, or close it and start VyDrill again.",
        flush=True,
    )
    return True


def main(argv: list[str] | None = None) -> int:
    """Start VyDrill."""
    args = build_parser().parse_args(argv)
    _configure_logging(args.verbose)

    # Only one copy of the application may own the data root. Two copies
    # would open their windows in the same place and write to the same
    # database, which looks to the user like a frozen application.
    paths = resolve_paths(
        args.data_root,
        args.config_root,
        True if args.portable else None,
    )
    paths.ensure()
    lock = acquire(paths.data_root, no_window=args.no_window)
    if lock.is_held_by_another:
        if _already_running(lock):
            return 0
        # The holder was a windowless instance whose service is gone. Take
        # the lock over; the file left behind describes a process that cannot
        # serve the user any more.
        lock = acquire(paths.data_root, no_window=args.no_window)
        if lock.is_held_by_another:
            return 0

    application = build_application(
        data_root=str(paths.data_root),
        config_root=str(paths.config_root),
        portable=paths.portable,
    )

    engine = IpcServer(application)
    static_dir = resolve_static_dir()
    bridge = BridgeServer(
        engine,
        static_dir=static_dir,
        port=args.port,
        # The streaming service lets the bridge serve playback bytes.
        stream_service=application.stream,
        # A second copy of the application asks the running one to raise its
        # window rather than opening a second one on top of it.
        on_raise_window=raise_window,
    )

    # Engine events are published to the UI through the bridge.
    application.set_event_sink(bridge.publish_event)

    application.start()
    bridge.start()

    # Let a second copy of the application find this one and raise its
    # window instead of opening a second one on top of it.
    lock.publish_bridge(bridge.port, bridge.token)

    manifest = read_manifest(static_dir)
    logger.info(
        "vydrill ready: ui=%s bridge=%s",
        static_dir or "(not built)",
        bridge.clean_url,
    )
    if manifest.get("version"):
        logger.info("interface build: %s", manifest["version"])

    try:
        if args.no_window:
            # Flushed, so a supervising process can read the address even when
            # stdout is a pipe rather than a terminal.
            print(f"{APP_NAME} is running at {bridge.clean_url}", flush=True)
            print("Open that address in a local browser for the full application.", flush=True)
            print("Press Ctrl+C to stop.", flush=True)
            with contextlib.suppress(KeyboardInterrupt):
                threading.Event().wait()
            return 0

        # ``open_window`` blocks in the native toolkit's event loop. A signal
        # handler breaks out of it by raising ``KeyboardInterrupt``, which is the
        # only way to unblock it from another thread — so the interruption is
        # caught here rather than being printed as a traceback.
        try:
            result: WindowResult = open_window(
                bridge.url, title=f"{APP_NAME} — {APP_TAGLINE}"
            )
        except KeyboardInterrupt:
            logger.info("the window was closed; shutting down", extra={"component": "app"})
            return 0

        if not result.opened:
            # The native window could not be opened. The interface is still
            # completely usable: it is the same bridge, the same production
            # build and the same engine, so the application opens in the
            # machine's default browser instead.  Failing outright would
            # leave the user with nothing at all.
            print(
                f"{APP_NAME} could not open its desktop window.\n"
                f"{result.detail or 'The native web view is not available on this machine.'}",
                file=sys.stderr,
            )
            if open_in_browser(bridge.clean_url):
                print(
                    f"{APP_NAME} is running at {bridge.clean_url} in your browser.",
                    flush=True,
                )
                print("Close this window's terminal to stop the application.", flush=True)
                # The browser is the window now, so the application keeps
                # running until it is stopped rather than exiting at once.
                with contextlib.suppress(KeyboardInterrupt):
                    threading.Event().wait()
                return 0
            print(
                f"{APP_NAME} is running at {bridge.clean_url}. "
                "Open that address in a local browser to use the application.",
                flush=True,
            )

        return 0 if result.opened else 1
    finally:
        _shutdown(application, bridge)
        # Give the data root back, so the next launch is the only instance.
        lock.release()


def _shutdown(application: object, bridge: BridgeServer) -> None:
    """Stop the bridge and the engine, ignoring shutdown races."""
    try:
        bridge.stop()
    except Exception:  # pragma: no cover - defensive
        logger.exception("bridge shutdown failed", extra={"component": "app"})
    try:
        application.stop()  # type: ignore[attr-defined]
    except Exception:  # pragma: no cover - defensive
        logger.exception("engine shutdown failed", extra={"component": "app"})


def _handle_signal(signum: int, _frame: FrameType | None) -> None:  # pragma: no cover
    logger.info("received signal %s, shutting down", signum)
    # A native event loop cannot be interrupted by an exception: it is not
    # running Python code at the moment the signal arrives. The window is
    # closed through pywebview instead, which schedules the close on the
    # toolkit's own loop.
    if close_window():
        return
    # Headless, there is no window to close, so the wait has to be broken.
    raise KeyboardInterrupt


def run() -> None:
    """Console-script entry point."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _handle_signal)
    raise SystemExit(main())


if __name__ == "__main__":  # pragma: no cover
    run()
