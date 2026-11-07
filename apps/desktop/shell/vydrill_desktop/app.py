"""Application entry point for the VyDrill desktop shell.

The shell owns the lifecycle:

1. compose the engine (database, adapters, queue, FFmpeg),
2. start the loopback bridge that serves the interface and the commands,
3. open a native desktop window (or the browser as a fallback),
4. shut everything down cleanly when the window closes.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import signal
import sys
import threading
from types import FrameType

from vydrill_engine.application.bootstrap import build_application
from vydrill_engine.ipc.server import IpcServer

from . import APP_NAME, APP_TAGLINE, __version__
from .assets import read_manifest, resolve_static_dir
from .bridge import BridgeServer
from .window import WindowResult, open_in_browser, open_window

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
        "--browser",
        action="store_true",
        help="Open the interface in the default browser instead of a native window.",
    )
    parser.add_argument(
        "--no-window",
        action="store_true",
        help="Start the local service without opening any interface (for tests).",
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


def main(argv: list[str] | None = None) -> int:
    """Start VyDrill."""
    args = build_parser().parse_args(argv)
    _configure_logging(args.verbose)

    application = build_application(
        data_root=args.data_root,
        config_root=args.config_root,
        portable=True if args.portable else None,
    )

    engine = IpcServer(application)
    static_dir = resolve_static_dir()
    bridge = BridgeServer(engine, static_dir=static_dir, port=args.port)

    # Engine events are published to the UI through the bridge.
    application.set_event_sink(bridge.publish_event)

    application.start()
    bridge.start()

    manifest = read_manifest(static_dir)
    logger.info(
        "vydrill ready: ui=%s bridge=%s",
        static_dir or "(not built)",
        bridge.clean_url,
    )
    if manifest.get("version"):
        logger.info("interface build: %s", manifest["version"])

    if args.no_window:
        # Flushed, so a supervising process can read the address even when
        # stdout is a pipe rather than a terminal.
        print(f"{APP_NAME} is running at {bridge.url}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            _shutdown(application, bridge)
        return 0

    result: WindowResult
    if args.browser:
        result = open_in_browser(bridge.url)
    else:
        result = open_window(bridge.url, title=f"{APP_NAME} — {APP_TAGLINE}")

    if not result.opened:
        print(
            "VyDrill could not open an interface automatically.\n"
            f"Open this address manually: {bridge.clean_url}\n"
            f"(session token: {bridge.token})",
            file=sys.stderr,
        )

    _shutdown(application, bridge)
    return 0 if result.opened else 1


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
    raise KeyboardInterrupt


def run() -> None:
    """Console-script entry point."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _handle_signal)
    raise SystemExit(main())


if __name__ == "__main__":  # pragma: no cover
    run()
