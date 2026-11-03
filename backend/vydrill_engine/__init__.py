"""VyDrill media engine — From Stream to Storage.

This package implements the VyDrill backend engine. It runs as a sidecar
process launched by the Tauri desktop host and speaks the versioned
newline-delimited JSON protocol described in ``vydrill_engine.ipc.protocol``.
"""

__version__ = "0.1.0"
PROTOCOL_VERSION = 1
APP_NAME = "VyDrill"
APP_TAGLINE = "From Stream to Storage"

__all__ = ["APP_NAME", "APP_TAGLINE", "PROTOCOL_VERSION", "__version__"]
