"""JavaScript runtime discovery for yt-dlp (architecture §10.4).

Several sites — YouTube above all — now answer with a *challenge* page that
has to be solved by a JavaScript engine before the real media formats can be
listed. yt-dlp supports four runtimes (``deno``, ``node``, ``quickjs`` and
``bun``) and uses the highest-priority one that is both enabled and
available.

VyDrill looks for a JavaScript runtime in this order:

1. a path configured by the user in Settings,
2. the engine that ships with the application (the installers are
   self-contained and bundle QuickJS-NG),
3. otherwise the first supported runtime found on ``PATH``, in yt-dlp's own
   priority order.

When no runtime is available the application still works — only the sites
that require a challenge solver are affected — and the diagnostics screen
explains what is missing.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .android import JS_RUNTIME_PATH_ENV, NATIVE_LIBRARY_DIR_ENV
from .text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS

#: The distribution that ships yt-dlp's JavaScript challenge solver.
#:
#: Several sites — YouTube above all — do not publish their streams to a
#: client that cannot execute their player JavaScript. yt-dlp ships a
#: vendored fallback, but the maintained solver lives in this separate
#: distribution, and it is the one the application expects to find.
CHALLENGE_SOLVER_PACKAGE = "yt-dlp-ejs"

#: The module the solver distribution installs.
CHALLENGE_SOLVER_MODULE = "yt_dlp_ejs"

#: Executable names for the runtimes yt-dlp understands, in yt-dlp's own
#: priority order (highest first).
RUNTIME_EXECUTABLES: tuple[str, ...] = ("deno", "node", "quickjs", "qjs", "bun")

#: Native executables packaged by the Android build.  Modern p4a builds keep
#: QuickJS as ``libquickjsbin.so`` in the ABI-specific native-library folder;
#: older builds exposed a ``quickjs`` (or ``qjs``) symlink in ``.bin``.
ANDROID_BUNDLED_RUNTIME_EXECUTABLES: tuple[str, ...] = (
    "libquickjsbin.so",
    "quickjs",
    "qjs",
)

#: Environment variable that points at the JavaScript runtime shipped with the
#: application.
#:
#: The installers are self-contained: they carry their own JavaScript engine
#: so that the sites which hide their media behind a challenge still work on a
#: machine that has no JavaScript runtime installed.  This variable overrides
#: the location of that engine, which is useful for testing.
BUNDLED_RUNTIME_ENV = "VYDRILL_JS_RUNTIME"

#: The folder inside the frozen bundle that holds the packaged runtime.
BUNDLED_RUNTIME_DIR = "jsruntime"

#: The file names the packaged runtime may be staged under.  The first one is
#: what the installers use; the others keep a hand-built bundle working.
BUNDLED_RUNTIME_NAMES: tuple[str, ...] = (
    "qjs",
    "qjs.exe",
    "quickjs",
    "quickjs.exe",
)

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
    "quickjs": "quickjs",
    "qjs": "quickjs",
    "bun": "bun",
}

#: How long the version probe may take.
PROBE_TIMEOUT_SECONDS = 10

#: How long a detected runtime is reused before it is looked for again.
#:
#: The application status is polled every few seconds.  Probing the runtime
#: each time starts a new QuickJS process on Android, which wastes battery and
#: makes the status request needlessly expensive.  The path and the relevant
#: environment are part of the cache key, so a changed setting is noticed at
#: once and an installed runtime is rediscovered after a short while.
RUNTIME_CACHE_SECONDS = 300.0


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


#: Cached detections, keyed by the requested path and runtime environment.
_RUNTIME_CACHE: dict[tuple[str, ...], tuple[float, JsRuntimeStatus | None]] = {}

#: Guards the cache and keeps two status requests from probing at once.
_RUNTIME_CACHE_LOCK = threading.Lock()


def _runtime_name_for(path: str) -> str | None:
    """Map an executable path to the runtime name yt-dlp expects."""
    stem = Path(path).stem.lower()
    if stem in RUNTIME_NAMES:
        return RUNTIME_NAMES[stem]
    if stem in ("quickjs-ng", "quickjs", "libquickjsbin", "libqjsbin"):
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
            encoding=TOOL_OUTPUT_ENCODING,
            errors=TOOL_OUTPUT_ERRORS,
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
    if name == "quickjs" and detected[0] == 0:
        # QuickJS-NG uses a 0.x version.  yt-dlp-ejs requires the modern NG
        # runtime, whose first supported release is 0.12.0.  The original
        # QuickJS project used calendar-style versions and is handled by the
        # normal minimum below.
        return detected >= (0, 12, 0)
    return detected >= minimum


def _configured_runtime(user_path: str) -> JsRuntimeStatus | None:
    """Resolve the runtime the user configured in Settings, if it is usable."""
    candidate = Path(user_path.strip()).expanduser()
    if candidate.is_dir():
        if os.environ.get("ANDROID_APP_PATH"):
            names = ANDROID_BUNDLED_RUNTIME_EXECUTABLES
        else:
            names = ("node",)
        candidate = next(
            (candidate / name for name in names if (candidate / name).is_file()),
            candidate / names[0],
        )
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


def _android_runtime_candidates() -> list[Path]:
    """Return the QuickJS executables packaged with the Android application.

    The exact path exported by the activity comes first.  The native-library
    directory and the legacy ``.bin`` folder are retained as fallbacks for
    embedded interpreters that do not start through ``VyDrillActivity``.
    """
    candidates: list[Path] = []

    exported = os.environ.get(JS_RUNTIME_PATH_ENV, "").strip()
    if exported:
        candidates.append(Path(exported).expanduser().absolute())

    native_dir = os.environ.get(NATIVE_LIBRARY_DIR_ENV, "").strip()
    if native_dir:
        candidates.append(
            Path(native_dir).expanduser().absolute() / "libquickjsbin.so"
        )

    android_app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
    if android_app_path:
        bin_dir = Path(android_app_path).expanduser().absolute() / ".bin"
        candidates.extend(bin_dir / name for name in ANDROID_BUNDLED_RUNTIME_EXECUTABLES)

    return candidates


def _bundle_root() -> Path | None:
    """The directory the frozen application lives in.

    ``None`` when the engine runs from source, which is the case during
    development and in the test suite.
    """
    if not getattr(sys, "frozen", False):
        return None
    try:
        return Path(sys.executable).resolve().parent
    except OSError:  # pragma: no cover - defensive
        return None


def _bundled_runtime_candidates() -> list[Path]:
    """Return the JavaScript runtimes that ship with the application.

    The installers bundle a JavaScript engine so that a machine without one
    can still open the sites that hide their media behind a challenge.  The
    engine lives next to the application executable, in ``jsruntime/``, where
    it keeps its executable bit and is easy to find.
    """
    candidates: list[Path] = []

    override = os.environ.get(BUNDLED_RUNTIME_ENV, "").strip()
    if override:
        path = Path(override).expanduser()
        candidates.append(path)
        candidates.extend(path / name for name in BUNDLED_RUNTIME_NAMES)

    root = _bundle_root()
    if root is not None:
        folder = root / BUNDLED_RUNTIME_DIR
        candidates.extend(folder / name for name in BUNDLED_RUNTIME_NAMES)

    return candidates


def _runtime_cache_key(user_path: str | None) -> tuple[str, ...]:
    """Return everything that can change which runtime is discovered."""
    return (
        (user_path or "").strip(),
        os.environ.get("PATH", ""),
        os.environ.get("ANDROID_APP_PATH", ""),
        os.environ.get(JS_RUNTIME_PATH_ENV, ""),
        os.environ.get(NATIVE_LIBRARY_DIR_ENV, ""),
        os.environ.get(BUNDLED_RUNTIME_ENV, ""),
    )


def clear_js_runtime_cache() -> None:
    """Forget every cached runtime detection."""
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE.clear()


def detect_js_runtime(user_path: str | None = None) -> JsRuntimeStatus | None:
    """Return the JavaScript runtime yt-dlp should use, or ``None``.

    A user-configured path wins. Otherwise the packaged Android runtime is
    used when present, followed by the first supported runtime on ``PATH`` in
    yt-dlp's priority order. A configured path that cannot be used is ignored,
    so a stale setting never stops the application from working.

    The result is briefly cached.  Reading the application status starts the
    runtime to ask for its version, and doing that on every status poll would
    start a new QuickJS process every few seconds on Android.
    """
    key = _runtime_cache_key(user_path)
    with _RUNTIME_CACHE_LOCK:
        cached = _RUNTIME_CACHE.get(key)
        if cached is not None and time.monotonic() - cached[0] <= RUNTIME_CACHE_SECONDS:
            return cached[1]
        status = _detect_js_runtime_uncached(user_path)
        _RUNTIME_CACHE[key] = (time.monotonic(), status)
        return status


def _detect_js_runtime_uncached(user_path: str | None = None) -> JsRuntimeStatus | None:
    """Discover the runtime without consulting the detection cache."""
    if user_path:
        configured = _configured_runtime(user_path)
        if configured is not None:
            return configured

    # The engine that ships with the application comes before anything on
    # PATH.  The installer is meant to work on a machine that has no
    # JavaScript runtime installed at all, and the packaged engine is the one
    # that was tested with the bundled challenge solver.
    for bundled in _bundled_runtime_candidates():
        if not bundled.is_file():
            continue
        name = _runtime_name_for(str(bundled))
        if name is None:
            continue
        version = _probe_version(str(bundled)) or "unknown"
        status = JsRuntimeStatus(
            name=name,
            path=str(bundled),
            version=version,
            supported=_is_supported(name, version),
        )
        if status.supported:
            return status

    android_app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
    if (
        android_app_path
        or os.environ.get(JS_RUNTIME_PATH_ENV, "").strip()
        or os.environ.get(NATIVE_LIBRARY_DIR_ENV, "").strip()
    ):
        # Probe the packaged runtime explicitly.  It is not on PATH under a
        # name that shutil.which() recognises, and a future interpreter may
        # start with a reset PATH.
        for bundled_runtime in _android_runtime_candidates():
            if not bundled_runtime.is_file():
                continue
            name = _runtime_name_for(str(bundled_runtime))
            if name is None:
                continue
            version = _probe_version(str(bundled_runtime)) or "unknown"
            status = JsRuntimeStatus(
                name=name,
                path=str(bundled_runtime),
                version=version,
                supported=_is_supported(name, version),
            )
            if status.supported:
                return status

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


def challenge_solver_health() -> dict[str, Any]:
    """Report whether yt-dlp's JavaScript challenge solver is installed.

    The solver is the JavaScript half of the pair: the *runtime* executes it,
    the *solver* decides what to execute. Without the solver distribution
    yt-dlp falls back to a vendored copy, which is enough for most sources
    but stops being enough whenever a site changes its player script. When
    that happens the site answers with nothing but a storyboard — a ladder of
    still images — and the download fails with the famously unhelpful
    "Only images are available for download".

    This check turns that failure into something the user can act on.
    """
    version: str | None = None
    available = False
    try:
        import importlib.metadata as metadata

        try:
            version = metadata.version(CHALLENGE_SOLVER_PACKAGE)
            available = True
        except metadata.PackageNotFoundError:
            available = False
    except ImportError:  # pragma: no cover - importlib.metadata is stdlib
        version = None

    if not available:
        # A distribution installed without metadata still counts as present.
        # This is the normal case in a frozen bundle: the installer does not
        # carry the ``.dist-info`` directory, but the package itself is there
        # and it knows its own version.
        try:
            import yt_dlp_ejs

            available = True
            version = getattr(yt_dlp_ejs, "version", None)
        except ImportError:
            available = False

    solver_hint = (
        "Reinstall VyDrill, or install it with: pip install "
        f"{CHALLENGE_SOLVER_PACKAGE}"
    )
    if getattr(sys, "frozen", False):
        solver_hint = (
            "This installation is incomplete — reinstall VyDrill. The package "
            f"({CHALLENGE_SOLVER_PACKAGE}) that carries the solver is missing."
        )

    return {
        "available": available,
        "package": CHALLENGE_SOLVER_PACKAGE,
        "version": version,
        "error": (
            None
            if available
            else (
                "The YouTube challenge solver is not installed. " + solver_hint
            )
        ),
    }


def js_runtimes_option(user_path: str | None = None) -> dict[str, dict[str, str]]:
    """Build the ``js_runtimes`` option yt-dlp expects.

    An empty dictionary means "leave yt-dlp's own default alone".

    yt-dlp enables **only Deno** by default, so on a machine that has Node.js
    but not Deno the solver is never reached and the site answers with
    storyboards instead of streams. Naming the runtime that is actually
    installed is what keeps that failure away.
    """
    status = detect_js_runtime(user_path)
    if status is None or not status.supported:
        return {}
    return {status.name: {"path": status.path}}


def js_runtime_health(user_path: str | None = None) -> dict[str, Any]:
    """Return a health report for the diagnostics screen."""
    status = detect_js_runtime(user_path)
    solver = challenge_solver_health()

    error: str | None = None
    if status is None:
        if getattr(sys, "frozen", False):
            error = (
                "No JavaScript runtime was found. This installation is "
                "incomplete — reinstall VyDrill. A JavaScript runtime is needed "
                "to list the formats of sites that hide their media behind a "
                "challenge (YouTube among them)."
            )
        else:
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
    elif not status.supported:
        error = (
            f"The detected {status.name} is too old for yt-dlp "
            f"({status.version})."
        )

    if error is None and not solver["available"]:
        # The runtime is there but the solver is not: this is the combination
        # that produces "Only images are available for download".
        error = solver["error"]

    return {
        "available": status.supported if status is not None else False,
        "name": status.name if status is not None else None,
        "path": status.path if status is not None else None,
        "version": status.version if status is not None else None,
        "error": error,
        # The solver is reported separately so the interface can say which of
        # the two halves is missing.
        "solver_available": solver["available"],
        "solver_package": solver["package"],
        "solver_version": solver["version"],
        "solver_error": solver["error"],
    }
