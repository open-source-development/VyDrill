"""Tests for the Android Chromium 37 bundle validation."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest


def _load_build_script() -> ModuleType:
    repo_root = Path(__file__).resolve().parents[2]
    path = repo_root / "build/scripts/build_ui.py"
    spec = importlib.util.spec_from_file_location("vydrill_build_ui", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_ui = _load_build_script()


def _write_bundle(root: Path, *, html: str | None = None, css: str = "body{color:red}") -> Path:
    assets = root / "assets"
    assets.mkdir(parents=True)
    (assets / "polyfills.js").write_text(
        "globalThis;URLSearchParams;Promise;",
        encoding="utf-8",
    )
    payload = json.dumps(css)
    (assets / "entry.js").write_text(
        f"System.register([]);x.textContent={payload};",
        encoding="utf-8",
    )
    if html is None:
        html = """<!doctype html>
<html><body>
<script id="vite-legacy-polyfill" src="/legacy/assets/polyfills.js"></script>
<script id="vite-legacy-entry" data-src="/legacy/assets/entry.js">System.import(document.getElementById('vite-legacy-entry').getAttribute('data-src'))</script>
</body></html>
"""
    (root / "index.html").write_text(html, encoding="utf-8")
    return root


def test_a_complete_legacy_bundle_passes_validation(tmp_path: Path) -> None:
    root = _write_bundle(tmp_path / "legacy")

    summary = build_ui.validate_legacy_bundle(root)

    assert summary["scripts"] == 2
    assert summary["stylesheets"] == 1


def test_a_legacy_bundle_without_its_polyfills_is_rejected(tmp_path: Path) -> None:
    root = _write_bundle(tmp_path / "legacy")
    html = (root / "index.html").read_text(encoding="utf-8")
    html = html.replace(' id="vite-legacy-polyfill"', ' id="missing-polyfill"')
    (root / "index.html").write_text(html, encoding="utf-8")

    with pytest.raises(build_ui.LegacyBundleError, match="missing its polyfill"):
        build_ui.validate_legacy_bundle(root)


def test_a_crossorigin_legacy_asset_is_rejected(tmp_path: Path) -> None:
    root = _write_bundle(tmp_path / "legacy")
    html = (root / "index.html").read_text(encoding="utf-8")
    html = html.replace(
        'src="/legacy/assets/polyfills.js"',
        'crossorigin src="/legacy/assets/polyfills.js"',
    )
    (root / "index.html").write_text(html, encoding="utf-8")

    with pytest.raises(build_ui.LegacyBundleError, match="crossorigin"):
        build_ui.validate_legacy_bundle(root)


def test_a_malformed_legacy_bootstrap_is_rejected(tmp_path: Path) -> None:
    root = _write_bundle(tmp_path / "legacy")
    html = (root / "index.html").read_text(encoding="utf-8")
    html = html.replace("System.import(", "import(")
    (root / "index.html").write_text(html, encoding="utf-8")

    with pytest.raises(build_ui.LegacyBundleError, match="bootstrap is malformed"):
        build_ui.validate_legacy_bundle(root)


def test_modern_css_in_the_legacy_bundle_is_rejected(tmp_path: Path) -> None:
    root = _write_bundle(
        tmp_path / "legacy",
        css="body{color:color-mix(in srgb,red,blue);height:50dvh}",
    )

    with pytest.raises(build_ui.LegacyBundleError, match="modern value"):
        build_ui.validate_legacy_bundle(root)
