#!/usr/bin/env python3
"""Build the VyDrill user interface and install it into the Python package.

The React frontend is compiled once and copied into
``apps/desktop/shell/vydrill_desktop/static`` so that the Python wheel ships
the interface. Nothing here is operating-system specific: the same script
runs on Linux, macOS and Windows.

Usage::

    python build/scripts/build_ui.py [--skip-install] [--skip-npm-install]
                                     [--app-mode full|youtube]
                                     [--install-dir PATH]

The script:

1. installs the frontend dependencies when they are missing,
2. runs ``npm run build`` for current browsers,
3. runs ``npm run build:legacy`` for Android's Chromium 37 WebView,
4. copies both builds into the package's static directory,
5. writes ``vydrill-ui.json``, a manifest of every shipped asset with its
   size and SHA-256 digest.

The YouTube player is built from the same sources with
``--app-mode youtube``.  That build carries its own branding, opens on the
player and is written into a directory of its own, so the full application
is never affected by it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "apps" / "desktop" / "frontend"
STATIC_DIR = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"
MANIFEST_NAME = "vydrill-ui.json"

#: The applications the interface can be built as.
APP_MODES = ("full", "youtube")


def _run(command: list[str], cwd: Path, environment: dict[str, str] | None = None) -> None:
    """Run a command, failing loudly with its output."""
    printable = " ".join(command)
    print(f"==> {printable}", flush=True)
    result = subprocess.run(command, cwd=str(cwd), check=False, env=environment)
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


class LegacyBundleError(RuntimeError):
    """Raised when the Android compatibility bundle cannot run on Chromium 37."""


class _LegacyPageParser(HTMLParser):
    """Collect the scripts and credential attributes from the legacy page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[dict[str, object]] = []
        self.crossorigin: list[tuple[str, str]] = []
        self._script: dict[str, object] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value or "" for name, value in attrs}
        if "crossorigin" in attributes:
            self.crossorigin.append((tag, attributes.get("crossorigin", "")))

        if tag.lower() == "script":
            self._script = {"attributes": attributes, "body": []}

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            body = self._script["body"]
            assert isinstance(body, list)
            body.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._script is not None:
            body = self._script["body"]
            assert isinstance(body, list)
            self._script["body"] = "".join(body)
            self.scripts.append(self._script)
            self._script = None


#: The bootstrap that plugin-legacy emits for its SystemJS entry chunk.
_LEGACY_BOOTSTRAP_RE = re.compile(
    r"System\.import\(\s*document\.getElementById\((['\"])vite-legacy-entry\1\)"
    r"\.getAttribute\((['\"])data-src\2\)\s*\)"
)

#: A stylesheet assigned by Vite's JavaScript runtime.
_CSS_ASSIGNMENT_RE = re.compile(
    r"(?:\.textContent|\[\s*['\"]textContent['\"]\s*\])\s*=\s*"
    r"(\"(?:\\.|[^\"\\])*\")"
)

#: Modern CSS features that Chromium 37 cannot parse or apply.
_LEGACY_UNSUPPORTED_PROPERTIES = frozenset(
    {
        "-webkit-backdrop-filter",
        "aspect-ratio",
        "backdrop-filter",
        "column-gap",
        "container",
        "container-name",
        "container-type",
        "gap",
        "row-gap",
        "text-wrap",
    }
)

_LEGACY_MODERN_VALUE_RE = re.compile(
    r"(?:"
    r"color-mix\s*\(|oklch\s*\(|oklab\s*\(|light-dark\s*\(|hwb\s*\(|"
    r"var\s*\(|(?:^|\W)(?:min|max|clamp)\s*\(|"
    r"\d+(?:\.\d+)?(?:dvh|svh|lvh|lh)\b|fit-content"
    r")",
    re.IGNORECASE,
)


def _bundle_asset(root: Path, url: str) -> Path:
    """Resolve one URL from the legacy page to a file inside the bundle."""
    parsed = urlsplit(url)
    if parsed.scheme or parsed.netloc:
        raise LegacyBundleError(f"The legacy page refers to an external asset: {url}")
    path = unquote(parsed.path)
    if path.startswith("/legacy/"):
        path = path[len("/legacy/") :]
    elif path.startswith("/"):
        path = path[1:]
    candidate = (root / path).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise LegacyBundleError(f"The legacy page refers outside its bundle: {url}") from exc
    return candidate


def _legacy_css_payloads(legacy_dist: Path) -> list[str]:
    """Return the stylesheets embedded in the legacy JavaScript chunks."""
    payloads: list[str] = []
    for path in sorted((legacy_dist / "assets").glob("*.js")):
        source = path.read_text(encoding="utf-8")
        for match in _CSS_ASSIGNMENT_RE.finditer(source):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if (
                isinstance(payload, str)
                and len(payload) > 5
                and "{" in payload
                and "}" in payload
                and re.search(r"(?:^|})\s*[^{}]+\{", payload)
            ):
                payloads.append(payload)
    return payloads


def _validate_legacy_css(payloads: list[str]) -> None:
    """Reject modern CSS that Chromium 37 would silently discard."""
    if not payloads:
        raise LegacyBundleError("The legacy bundle does not contain an embedded stylesheet.")

    css = "\n".join(payloads)
    unsupported_at_rules = {
        "@container": r"(?<!\\)\@container(?:\s|\()",
        "@layer": r"(?<!\\)\@layer(?:\s|\()",
        "@property": r"(?<!\\)\@property(?:\s|\()",
        "@supports": r"(?<!\\)\@supports(?:\s|\()",
    }
    for name, pattern in unsupported_at_rules.items():
        if re.search(pattern, css, re.IGNORECASE):
            raise LegacyBundleError(
                f"The legacy stylesheet still contains the unsupported {name} rule."
            )

    if re.search(r":(?:is|where)\s*\(", css, re.IGNORECASE):
        raise LegacyBundleError(
            "The legacy stylesheet still contains an :is() or :where() selector."
        )
    if re.search(r"(?<![-\w])--[\w-]+\s*:", css):
        raise LegacyBundleError(
            "The legacy stylesheet still contains CSS custom properties."
        )
    if re.search(r"@media[^{}]*\(\s*(?:width|height)\s*(?:>=|<=)", css, re.IGNORECASE):
        raise LegacyBundleError(
            "The legacy stylesheet still contains a modern media-range condition."
        )

    declarations = re.finditer(r"([-A-Za-z_][-\w]*)\s*:\s*([^;{}]+)", css)
    for declaration in declarations:
        prop = declaration.group(1).lower()
        value = declaration.group(2)
        if prop in _LEGACY_UNSUPPORTED_PROPERTIES:
            raise LegacyBundleError(
                f"The legacy stylesheet still contains the unsupported {prop} property."
            )
        if prop == "display" and value.strip().lower() in {"grid", "inline-grid"}:
            raise LegacyBundleError(
                "The legacy stylesheet still contains a CSS grid container."
            )
        if _LEGACY_MODERN_VALUE_RE.search(value):
            raise LegacyBundleError(
                f"The legacy stylesheet still contains a modern value for {prop}: {value.strip()}"
            )

    # Tailwind names utilities such as ``max-h-[55dvh]``.  The escaped
    # class name is harmless; only a declaration value using the unit is
    # unsupported.  The declaration scan above covers that distinction.


def validate_legacy_bundle(legacy_dist: Path) -> dict[str, int]:
    """Validate the Android bundle before it is copied into the package.

    A successful Vite build is not enough: plugin-legacy has changed how it
    emits its bootstrap over time, and Chromium 37 fails silently when an
    asset is fetched without its session cookie or when its stylesheet uses
    syntax it cannot parse.  These checks turn both failures into a clear
    build error.
    """
    index_path = legacy_dist / "index.html"
    if not index_path.is_file():
        raise LegacyBundleError(f"The legacy frontend has no index page: {index_path}")

    html = index_path.read_text(encoding="utf-8")
    parser = _LegacyPageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        raise LegacyBundleError(f"The legacy index page is malformed: {exc}") from exc

    if parser.crossorigin:
        tag, value = parser.crossorigin[0]
        raise LegacyBundleError(
            f"The legacy page still has a crossorigin attribute on <{tag}> ({value!r})."
        )

    for script in parser.scripts:
        attributes = script["attributes"]
        assert isinstance(attributes, dict)
        if attributes.get("type", "").lower() == "module":
            raise LegacyBundleError(
                "The legacy page still loads an ES module; Chromium 37 cannot execute it."
            )

    by_id = {
        str(script["attributes"].get("id", "")): script
        for script in parser.scripts
        if isinstance(script["attributes"], dict)
    }
    polyfill = by_id.get("vite-legacy-polyfill")
    entry = by_id.get("vite-legacy-entry")
    if polyfill is None:
        raise LegacyBundleError("The legacy page is missing its polyfill script.")
    if entry is None:
        raise LegacyBundleError("The legacy page is missing its SystemJS entry script.")

    polyfill_attributes = polyfill["attributes"]
    entry_attributes = entry["attributes"]
    assert isinstance(polyfill_attributes, dict)
    assert isinstance(entry_attributes, dict)
    polyfill_url = polyfill_attributes.get("src", "")
    entry_url = entry_attributes.get("data-src", "")
    if not polyfill_url:
        raise LegacyBundleError("The legacy polyfill script has no source URL.")
    if not entry_url:
        raise LegacyBundleError("The legacy entry script has no data-src URL.")

    polyfill_path = _bundle_asset(legacy_dist, polyfill_url)
    entry_path = _bundle_asset(legacy_dist, entry_url)
    for path, description in (
        (polyfill_path, "polyfill"),
        (entry_path, "entry"),
    ):
        if not path.is_file() or path.stat().st_size == 0:
            raise LegacyBundleError(
                f"The legacy {description} bundle is missing or empty: {path}"
            )

    polyfill_source = polyfill_path.read_text(encoding="utf-8")
    for marker in ("globalThis", "URLSearchParams"):
        if marker not in polyfill_source:
            raise LegacyBundleError(
                f"The legacy polyfill bundle is missing the {marker} polyfill."
            )

    entry_source = entry_path.read_text(encoding="utf-8")
    if "System.register" not in entry_source:
        raise LegacyBundleError(
            "The legacy entry is not a SystemJS chunk and cannot be bootstrapped."
        )

    bootstrap = str(entry.get("body", ""))
    if _LEGACY_BOOTSTRAP_RE.search(bootstrap) is None:
        raise LegacyBundleError(
            "The legacy SystemJS bootstrap is malformed; the entry chunk will not load."
        )

    script_positions = {
        id(script): index for index, script in enumerate(parser.scripts)
    }
    if script_positions[id(polyfill)] > script_positions[id(entry)]:
        raise LegacyBundleError(
            "The legacy polyfill script must be loaded before the entry script."
        )

    payloads = _legacy_css_payloads(legacy_dist)
    _validate_legacy_css(payloads)
    return {
        "scripts": len(parser.scripts),
        "stylesheets": len(payloads),
        "polyfill_bytes": polyfill_path.stat().st_size,
        "entry_bytes": entry_path.stat().st_size,
    }


def build_frontend(app_mode: str = "full") -> tuple[Path, Path]:
    """Compile the modern and Android-legacy frontends.

    The legacy bundle is a separate build because Chromium 37 in Android
    5 cannot execute the modern JavaScript or understand its CSS. Both are
    shipped: the bridge selects the legacy entry only for an old Android
    WebView and every current browser receives the modern one.

    The YouTube player is compiled into directories of its own so that the
    full application's bundle is never overwritten by it.
    """
    environment = dict(os.environ)
    if app_mode == "youtube":
        environment["VITE_APP_MODE"] = "youtube"
        environment["VYDRILL_MODERN_OUT_DIR"] = "dist-youtube"
        environment["VYDRILL_LEGACY_OUT_DIR"] = "dist-legacy-youtube"

    _run([_npm(), "run", "build"], FRONTEND_DIR, environment=environment)
    dist = FRONTEND_DIR / environment.get("VYDRILL_MODERN_OUT_DIR", "dist")
    if not (dist / "index.html").is_file():
        raise SystemExit(f"error: the frontend build did not produce {dist / 'index.html'}")

    _run([_npm(), "run", "build:legacy"], FRONTEND_DIR, environment=environment)
    legacy_dist = FRONTEND_DIR / environment.get("VYDRILL_LEGACY_OUT_DIR", "dist-legacy")
    if not (legacy_dist / "index.html").is_file():
        raise SystemExit(
            f"error: the legacy frontend build did not produce {legacy_dist / 'index.html'}"
        )
    try:
        summary = validate_legacy_bundle(legacy_dist)
    except LegacyBundleError as exc:
        raise SystemExit(f"error: the legacy frontend bundle is invalid: {exc}") from exc
    print(
        "==> Validated the Chromium 37 bundle "
        f"({summary['scripts']} scripts, {summary['stylesheets']} stylesheet)",
        flush=True,
    )
    return dist, legacy_dist


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install_assets(
    dist: Path,
    legacy_dist: Path,
    install_dir: Path | None = None,
    app_mode: str = "full",
) -> None:
    """Copy both compiled interfaces into the package and write the manifest."""
    target = install_dir or STATIC_DIR
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(dist, target)
    shutil.copytree(legacy_dist, target / "legacy")

    files = []
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        files.append(
            {
                "path": path.relative_to(target).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )

    version = _read_version()
    manifest = {
        "app": "VyDrill YouTube" if app_mode == "youtube" else "VyDrill",
        "mode": app_mode,
        "version": version,
        "built_at": datetime.now(UTC).isoformat(),
        "files": files,
    }
    (target / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"==> Installed {len(files)} assets into {target}")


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
    parser.add_argument(
        "--app-mode",
        choices=APP_MODES,
        default="full",
        help="Build the full application or the YouTube-only player.",
    )
    parser.add_argument(
        "--install-dir",
        type=Path,
        default=None,
        help=(
            "Write the compiled interface here instead of the Python "
            "package's static directory."
        ),
    )
    args = parser.parse_args(argv)

    ensure_dependencies(args.skip_npm_install)
    dist, legacy_dist = build_frontend(args.app_mode)
    if not args.skip_install:
        install_assets(dist, legacy_dist, args.install_dir, args.app_mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
