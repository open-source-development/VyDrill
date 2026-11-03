"""Platform adapter: OS-specific paths, binary resolution, process signals.

All OS branching lives here so that business logic stays portable
(architecture §9.1 "Platform adapter" row).
"""

from .binaries import BinaryManager, BinaryStatus
from .paths import AppPaths, detect_platform, portable_mode

__all__ = [
    "AppPaths",
    "BinaryManager",
    "BinaryStatus",
    "detect_platform",
    "portable_mode",
]
