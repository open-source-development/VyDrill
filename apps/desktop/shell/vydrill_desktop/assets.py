"""Locating the compiled user interface assets.

The React frontend is built once (``npm run build``) and the result is
shipped inside the Python distribution, so an installed VyDrill needs no
Node.js toolchain. When running from a source checkout the build output is
read from ``apps/desktop/frontend/dist`` instead.

Four layouts are supported, in order:

1. an explicit override (``VYDRILL_UI_DIR``) — used by tests and by users who
   keep the interface somewhere else;
2. the packaged asset directory (``vydrill_desktop/static``) — the normal
   layout of an installed wheel;
3. a portable folder: a ``vydrill-ui`` directory next to the application, which
   is how the zipapp delivery is laid out;
4. the frontend build output inside a source checkout.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: Environment variable that overrides asset discovery.
UI_DIR_ENV = "VYDRILL_UI_DIR"

#: Name of the marker file written next to the assets.
MANIFEST_NAME = "vydrill-ui.json"

#: Directory name used by the portable (zipapp) layout.
PORTABLE_UI_DIRNAME = "vydrill-ui"


def _package_static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def _portable_dirs() -> list[Path]:
    """Portable asset directories next to the running application.

    The zipapp delivery keeps the compiled interface in a ``vydrill-ui``
    folder next to ``vydrill.pyz``. The folder is located relative to the
    path the application was started from, so the bundle works no matter
    which working directory it is launched in.
    """
    import sys

    candidates: list[Path] = []

    # The script that was started — ``python /path/to/vydrill.pyz``.
    argv = getattr(sys, "argv", None) or []
    if argv and argv[0]:
        candidates.append(Path(argv[0]).resolve().parent / PORTABLE_UI_DIRNAME)

    # Inside a zipapp ``__main__.__file__`` is ``/path/to/vydrill.pyz/__main__.py``.
    main_module = sys.modules.get("__main__")
    main_file = getattr(main_module, "__file__", "") or ""
    if main_file:
        main_path = Path(main_file).resolve()
        candidates.append(main_path.parent.parent / PORTABLE_UI_DIRNAME)
        candidates.append(main_path.parent / PORTABLE_UI_DIRNAME)

    # The interpreter that runs the application (frozen builds).
    executable = getattr(sys, "executable", "")
    if executable:
        candidates.append(Path(executable).resolve().parent / PORTABLE_UI_DIRNAME)

    # The working directory — the documented way to start the bundle.
    candidates.append(Path.cwd() / PORTABLE_UI_DIRNAME)
    return candidates


def _repo_dist_dirs() -> list[Path]:
    """Frontend build directories in a source checkout, outermost first."""
    module_path = Path(__file__).resolve()
    candidates: list[Path] = []
    for parent in module_path.parents:
        candidate = parent / "apps" / "desktop" / "frontend" / "dist"
        if candidate.is_dir():
            candidates.append(candidate)
        if parent.name in {"VyDrill", "vydrill"}:
            break
    return candidates


def _usable(candidate: Path) -> bool:
    return (candidate / "index.html").is_file()


def resolve_static_dir() -> Path | None:
    """Return the directory holding the built UI, or ``None`` if absent."""
    override = os.environ.get(UI_DIR_ENV)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_dir():
            return candidate

    packaged = _package_static_dir()
    if _usable(packaged):
        return packaged

    for candidate in _portable_dirs():
        if _usable(candidate):
            return candidate

    for candidate in _repo_dist_dirs():
        if _usable(candidate):
            return candidate
    return None


def read_manifest(static_dir: Path | None) -> dict:
    """Return the build manifest written by the frontend build."""
    if static_dir is None:
        return {}
    manifest_path = static_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
