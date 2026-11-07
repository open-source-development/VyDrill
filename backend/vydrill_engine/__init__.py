"""VyDrill media engine — From Stream to Storage.

This package implements the VyDrill backend engine. It is transport
agnostic: :meth:`vydrill_engine.ipc.server.IpcServer.handle_message` is the
single dispatch point, and every host — the desktop shell's loopback bridge
or the standalone newline-delimited-JSON sidecar — drives it through that
one entry point.
"""

__version__ = "1.0.0"
PROTOCOL_VERSION = 1
APP_NAME = "VyDrill"
APP_TAGLINE = "From Stream to Storage"

__all__ = ["APP_NAME", "APP_TAGLINE", "PROTOCOL_VERSION", "__version__"]
