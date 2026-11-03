"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from vydrill_engine.application.bootstrap import build_application
from vydrill_engine.persistence.db import Database


@pytest.fixture()
def temp_data_root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    return root


@pytest.fixture()
def database(tmp_path: Path) -> Database:
    db = Database(tmp_path / "test.db")
    yield db
    db.close()


@pytest.fixture()
def app(temp_data_root: Path):
    """A fully wired engine application with an isolated data directory."""
    application = build_application(
        data_root=str(temp_data_root),
        config_root=str(temp_data_root),
    )
    yield application
    application.stop()


@pytest.fixture()
def ffmpeg_available() -> bool:
    from vydrill_engine.platform.binaries import BinaryManager

    manager = BinaryManager()
    return manager.status("ffmpeg").found and manager.status("ffprobe").found


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests away from the developer's real VyDrill data directory."""
    monkeypatch.setenv("VYDRILL_PORTABLE", "")
    monkeypatch.delenv("VYDRILL_FFMPEG_DIR", raising=False)
