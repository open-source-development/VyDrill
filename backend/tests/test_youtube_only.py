"""Tests for the YouTube-only engine configuration.

The YouTube player is a separate application built from the same engine.
When it asks for YouTube and nothing else, the other sources must not even
be composed: a link to any other site is then refused with a clear message
instead of being opened by an extractor the user never asked for.
"""

from __future__ import annotations

from pathlib import Path

from vydrill_engine.application.bootstrap import (
    YOUTUBE_ONLY_ENV,
    build_application,
    youtube_only_is_requested,
)


def test_youtube_only_is_requested_reads_the_environment(monkeypatch) -> None:
    """The marker must be read from the environment the shell sets."""
    monkeypatch.delenv(YOUTUBE_ONLY_ENV, raising=False)
    assert youtube_only_is_requested() is False

    monkeypatch.setenv(YOUTUBE_ONLY_ENV, "1")
    assert youtube_only_is_requested() is True

    monkeypatch.setenv(YOUTUBE_ONLY_ENV, "0")
    assert youtube_only_is_requested() is False

    monkeypatch.setenv(YOUTUBE_ONLY_ENV, "yes")
    assert youtube_only_is_requested() is True


def test_youtube_only_build_registers_the_youtube_source_only(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """The YouTube application must carry the YouTube adapter alone."""
    monkeypatch.setenv(YOUTUBE_ONLY_ENV, "1")
    application = build_application(
        data_root=str(tmp_path / "youtube"),
        config_root=str(tmp_path / "youtube"),
    )
    try:
        keys = [adapter.capabilities.key for adapter in application.registry.adapters]
        assert keys == ["youtube"]
    finally:
        application.stop()


def test_the_full_build_keeps_every_source(monkeypatch, tmp_path: Path) -> None:
    """The full application must keep the sources it has always had."""
    monkeypatch.delenv(YOUTUBE_ONLY_ENV, raising=False)
    application = build_application(
        data_root=str(tmp_path / "full"),
        config_root=str(tmp_path / "full"),
    )
    try:
        keys = [adapter.capabilities.key for adapter in application.registry.adapters]
        assert "youtube" in keys
        assert len(keys) > 1
    finally:
        application.stop()
