"""Tests for locating the compiled user interface."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from vydrill_desktop import assets


def _make_ui(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "index.html").write_text("<!doctype html><title>VyDrill</title>", encoding="utf-8")
    return directory


def test_the_environment_override_wins(tmp_path: Path, monkeypatch) -> None:
    """An explicit folder always takes precedence."""
    override = _make_ui(tmp_path / "custom")
    monkeypatch.setenv(assets.UI_DIR_ENV, str(override))
    assert assets.resolve_static_dir() == override


def test_a_missing_override_is_ignored(tmp_path: Path, monkeypatch) -> None:
    """A stale override must not break the application."""
    monkeypatch.setenv(assets.UI_DIR_ENV, str(tmp_path / "missing"))
    monkeypatch.setattr(assets, "_package_static_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(assets, "_portable_dirs", lambda: [])
    monkeypatch.setattr(assets, "_repo_dist_dirs", lambda: [])
    assert assets.resolve_static_dir() is None


def test_the_portable_folder_is_found_next_to_the_application(
    tmp_path: Path, monkeypatch
) -> None:
    """The zipapp delivery keeps the interface next to the application."""
    portable = _make_ui(tmp_path / assets.PORTABLE_UI_DIRNAME)
    executable = tmp_path / "vydrill.pyz"
    executable.write_bytes(b"")
    monkeypatch.setattr(assets, "_package_static_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(assets, "_repo_dist_dirs", lambda: [])
    monkeypatch.setattr("sys.executable", str(executable))
    assert assets.resolve_static_dir() == portable


def test_the_portable_folder_is_found_next_to_the_started_script(
    tmp_path: Path, monkeypatch
) -> None:
    """``python /somewhere/vydrill.pyz`` must find the interface beside it.

    ``sys.executable`` is the *interpreter* in that case, so the location of
    the started script is what identifies the portable folder.
    """
    bundle = tmp_path / "bundle"
    portable = _make_ui(bundle / assets.PORTABLE_UI_DIRNAME)
    script = bundle / "vydrill.pyz"
    script.write_bytes(b"")

    monkeypatch.setattr(assets, "_package_static_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(assets, "_repo_dist_dirs", lambda: [])
    monkeypatch.setattr("sys.executable", "/usr/bin/python3")
    monkeypatch.setattr("sys.argv", [str(script)])
    monkeypatch.chdir(tmp_path)

    assert assets.resolve_static_dir() == portable


def test_the_portable_folder_is_found_next_to_the_zipapp_main(
    tmp_path: Path, monkeypatch
) -> None:
    """Inside a zipapp ``__main__.__file__`` points inside the archive."""
    bundle = tmp_path / "bundle"
    portable = _make_ui(bundle / assets.PORTABLE_UI_DIRNAME)
    archive = bundle / "vydrill.pyz"
    archive.write_bytes(b"")

    monkeypatch.setattr(assets, "_package_static_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(assets, "_repo_dist_dirs", lambda: [])
    monkeypatch.setattr("sys.executable", "/usr/bin/python3")
    monkeypatch.setattr("sys.argv", ["vydrill.pyz"])
    monkeypatch.setattr(
        sys.modules["__main__"], "__file__", str(archive / "__main__.py"), raising=False
    )
    monkeypatch.chdir(tmp_path)

    assert assets.resolve_static_dir() == portable


def test_the_packaged_assets_are_used_when_present(tmp_path: Path, monkeypatch) -> None:
    packaged = _make_ui(tmp_path / "static")
    monkeypatch.setattr(assets, "_package_static_dir", lambda: packaged)
    monkeypatch.delenv(assets.UI_DIR_ENV, raising=False)
    assert assets.resolve_static_dir() == packaged


def test_nothing_is_found_without_a_build(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(assets.UI_DIR_ENV, raising=False)
    monkeypatch.setattr(assets, "_package_static_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(assets, "_portable_dirs", lambda: [])
    monkeypatch.setattr(assets, "_repo_dist_dirs", lambda: [])
    assert assets.resolve_static_dir() is None


def test_the_manifest_is_read_when_present(tmp_path: Path) -> None:
    directory = _make_ui(tmp_path / "static")
    (directory / assets.MANIFEST_NAME).write_text(
        '{"app": "VyDrill", "version": "1.0.0"}', encoding="utf-8"
    )
    manifest = assets.read_manifest(directory)
    assert manifest["version"] == "1.0.0"


def test_a_missing_or_broken_manifest_is_ignored(tmp_path: Path) -> None:
    directory = _make_ui(tmp_path / "static")
    assert assets.read_manifest(directory) == {}
    assert assets.read_manifest(None) == {}

    (directory / assets.MANIFEST_NAME).write_text("{not json", encoding="utf-8")
    assert assets.read_manifest(directory) == {}


@pytest.mark.parametrize("name", ["index.html"])
def test_a_ui_directory_needs_an_index_file(tmp_path: Path, name: str) -> None:
    directory = tmp_path / "static"
    directory.mkdir()
    (directory / "something-else.txt").write_text("x", encoding="utf-8")
    assert not assets._usable(directory)
