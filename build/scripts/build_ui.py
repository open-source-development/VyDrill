#!/usr/bin/env python3
"""Build the VyDrill user interface and install it into the Python package.

The React frontend is compiled once and copied into
``apps/desktop/shell/vydrill_desktop/static`` so that the Python wheel ships
the interface. Nothing here is operating-system specific: the same script
runs on Linux, macOS and Windows.

Usage::

    python build/scripts/build_ui.py [--skip-install] [--skip-npm-install]

The script:

1. installs the frontend dependencies when they are missing,
2. runs ``npm run build``,
3. copies ``dist`` into the package's static directory,
4. writes ``vydrill-ui.json``, a manifest of every shipped asset with its
   size and SHA-256 digest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "apps" / "desktop" / "frontend"
STATIC_DIR = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"
MANIFEST_NAME = "vydrill-ui.json"


def _run(command: list[str], cwd: Path) -> None:
    """Run a command, failing loudly with its output."""
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, cwd=str(cwd), check=False)
    if result.returncode != 0:
        raise SystemExit(f"error: '{printable}' failed with code {result.returncode}")


def _npm() -> str:
    """Return the npm executable for this platform."""
    if os.name == "nt":
        return "npm.cmd"
    return "npm"


def ensure_dependencies(skip_install: bool) -> None:
    """Install the frontend dependencies when they are missing."""
    if (FRONTEND_DIR / "node_modules").is_dir():
        print("==> Frontend dependencies are present")
        return
    if skip_install:
        raise SystemExit(
            "error: the frontend dependencies are missing and --skip-npm-install was given."
        )
    command = [_npm(), "ci"] if (FRONTEND_DIR / "package-lock.json").is_file() else [_npm(), "install"]
    _run(command, FRONTEND_DIR)


def build_frontend() -> Path:
    """Compile the frontend and return the build directory."""
    _run([_npm(), "run", "build"], FRONTEND_DIR)
    dist = FRONTEND_DIR / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit(f"error: the frontend build did not produce {dist / 'index.html'}")
    return dist


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install_assets(dist: Path) -> None:
    """Copy the compiled interface into the package and write the manifest."""
    if STATIC_DIR.exists():
        shutil.rmtree(STATIC_DIR)
    shutil.copytree(dist, STATIC_DIR)

    files = []
    for path in sorted(STATIC_DIR.rglob("*")):
        if not path.is_file():
            continue
        files.append(
            {
                "path": path.relative_to(STATIC_DIR).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )

    version = _read_version()
    manifest = {
        "app": "VyDrill",
        "version": version,
        "built_at": datetime.now(UTC).isoformat(),
        "files": files,
    }
    (STATIC_DIR / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"==> Installed {len(files)} assets into {STATIC_DIR}")


def _read_version() -> str:
    """Read the distribution version from the root pyproject."""
    pyproject = REPO_ROOT / "pyproject.toml"
    try:
        for line in pyproject.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("version"):
                return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return "0.0.0"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-install",
        action="store_true",
        help="Do not copy the build into the Python package.",
    )
    parser.add_argument(
        "--skip-npm-install",
        action="store_true",
        help="Never run npm install/ci; fail if the dependencies are missing.",
    )
    args = parser.parse_args(argv)

    ensure_dependencies(args.skip_npm_install)
    dist = build_frontend()
    if not args.skip_install:
        install_assets(dist)
    return 0


if __name__ == "__main__":
    sys.exit(main())
