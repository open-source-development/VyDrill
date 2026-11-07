"""JavaScript runtime discovery for yt-dlp (architecture §10.4).

Several sites — YouTube above all — now answer with a *challenge* page that
has to be solved by a JavaScript engine before the real media formats can be
listed. yt-dlp supports four runtimes (``deno``, ``node``, ``quickjs`` and
``bun``) and uses the highest-priority one that is both enabled and
available.

VyDrill never installs a runtime on its own. It looks for one that is
already on the machine and tells yt-dlp about it:

1. a path configured by the user in Settings,
2. otherwise the first supported runtime found on ``PATH``, in yt-dlp's own
   priority order.

When no runtime is available the application still works — only the sites
that require a challenge solver are affected — and the diagnostics screen
explains what is missing.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Executable names for the runtimes yt-dlp understands, in yt-dlp's own
#: priority order (highest first).
RUNTIME_EXECUTABLES: tuple[str, ...] = ("deno", "node", "qjs", "bun")

#: The smallest version of each runtime that yt-dlp accepts.
MINIMUM_VERSIONS: dict[str, tuple[int, ...]] = {
    "deno": (2, 3, 0),
    "node": (22, 0, 0),
    "quickjs": (2023, 12, 9),
    "bun": (1, 2, 11),
}

#: The name yt-dlp uses for each executable.
RUNTIME_NAMES: dict[str, str] = {
    "deno": "deno",
    "node": "node",
    "qjs": "quickjs",
    "bun": "bun",
}

#: How long the version probe may take.
PROBE_TIMEOUT_SECONDS = 10


@dataclass(slots=True)
class JsRuntimeStatus:
    """The JavaScript runtime that will be used, if any."""

    name: str
    path: str
    version: str
    supported: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "version": self.version,
            "supported": self.supported,
        }


def _runtime_name_for(path: str) -> str | None:
    """Map an executable path to the runtime name yt-dlp expects."""
    stem = Path(path).stem.lower()
    if stem in RUNTIME_NAMES:
        return RUNTIME_NAMES[stem]
    if stem in ("quickjs-ng", "quickjs"):
        return "quickjs"
    if stem in ("nodejs", "node"):
        return "node"
    return None


def _probe_version(executable: str) -> str | None:
    """Return the runtime's version string, or ``None`` when it cannot run."""
    try:
        result = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr or "").strip()
    if not output:
        return None
    return output.splitlines()[0].strip()


def _version_tuple(version: str) -> tuple[int, ...]:
    """Extract the leading numeric components of a version string.

    ``"v24.2.0"``, ``"deno 2.3.1"`` and ``"1.2.11 (aarch64)"`` all yield the
    numbers that matter for the minimum-version check.
    """
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _is_supported(name: str, version: str) -> bool:
    """Whether the detected version is new enough for yt-dlp."""
    minimum = MINIMUM_VERSIONS.get(name)
    if minimum is None:
        return True
    detected = _version_tuple(version)
    if not detected:
        # The version could not be parsed — do not block the runtime.
        return True
    return detected >= minimum


def _configured_runtime(user_path: str) -> JsRuntimeStatus | None:
    """Resolve the runtime the user configured in Settings, if it is usable."""
    candidate = Path(user_path.strip()).expanduser()
    if candidate.is_dir():
        candidate = candidate / "node"
    if not candidate.is_file():
        return None
    name = _runtime_name_for(str(candidate))
    if name is None:
        return None
    version = _probe_version(str(candidate)) or "unknown"
    return JsRuntimeStatus(
        name=name,
        path=str(candidate.resolve()),
        version=version,
        supported=_is_supported(name, version),
    )


def detect_js_runtime(user_path: str | None = None) -> JsRuntimeStatus | None:
    """Return the JavaScript runtime yt-dlp should use, or ``None``.

    A user-configured path wins. Otherwise the first supported runtime on
    ``PATH`` is used, in yt-dlp's priority order. A configured path that
    cannot be used is ignored, so a stale setting never stops the
    application from working.
    """
    if user_path:
        configured = _configured_runtime(user_path)
        if configured is not None:
            return configured

    for executable in RUNTIME_EXECUTABLES:
        found = shutil.which(executable)
        if not found:
            continue
        name = RUNTIME_NAMES[executable]
        version = _probe_version(found) or "unknown"
        status = JsRuntimeStatus(
            name=name,
            path=found,
            version=version,
            supported=_is_supported(name, version),
        )
        if status.supported:
            return status
    return None


def js_runtimes_option(user_path: str | None = None) -> dict[str, dict[str, str]]:
    """Build the ``js_runtimes`` option yt-dlp expects.

    An empty dictionary means "leave yt-dlp's own default alone".
    """
    status = detect_js_runtime(user_path)
    if status is None or not status.supported:
        return {}
    return {status.name: {"path": status.path}}


def js_runtime_health(user_path: str | None = None) -> dict[str, Any]:
    """Return a health report for the diagnostics screen."""
    status = detect_js_runtime(user_path)
    if status is None:
        error = (
            "No JavaScript runtime was found. Some sites (YouTube among "
            "them) need one to list their formats. Install Deno, Node.js "
            "22 or newer, Bun or QuickJS, or set a path in Settings."
        )
        if user_path and user_path.strip():
            error = (
                f"The configured JavaScript runtime '{user_path.strip()}' could not "
                f"be used. {error}"
            )
        return {
            "available": False,
            "name": None,
            "path": None,
            "version": None,
            "error": error,
        }
    return {
        "available": status.supported,
        "name": status.name,
        "path": status.path,
        "version": status.version,
        "error": (
            None
            if status.supported
            else f"The detected {status.name} is too old for yt-dlp "
            f"({status.version})."
        ),
    }
