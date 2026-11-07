"""Tests for the desktop shell's command line and window handling."""

from __future__ import annotations

import pytest

from vydrill_desktop import APP_NAME, __version__
from vydrill_desktop.app import build_parser
from vydrill_desktop.window import WindowResult, open_in_browser


def test_the_version_is_reported() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as exit_info:
        parser.parse_args(["--version"])
    assert exit_info.value.code == 0


def test_the_defaults_are_sensible() -> None:
    args = build_parser().parse_args([])
    assert args.browser is False
    assert args.no_window is False
    assert args.port == 0
    assert args.portable is False


def test_the_headless_flags_are_parsed() -> None:
    args = build_parser().parse_args(["--no-window", "--port", "8123", "--verbose"])
    assert args.no_window is True
    assert args.port == 8123
    assert args.verbose is True


def test_the_data_roots_can_be_overridden() -> None:
    args = build_parser().parse_args(
        ["--data-root", "/tmp/data", "--config-root", "/tmp/config", "--portable"]
    )
    assert args.data_root == "/tmp/data"
    assert args.config_root == "/tmp/config"
    assert args.portable is True


def test_the_browser_fallback_reports_its_outcome(monkeypatch) -> None:
    """The application must always start, even without a native web view."""
    opened: list[str] = []

    monkeypatch.setattr("webbrowser.open", lambda _url: opened.append(_url) or True)
    result = open_in_browser("http://127.0.0.1:1234/?token=abc")

    assert isinstance(result, WindowResult)
    assert result.opened is True
    assert result.mode == "browser"
    assert opened == ["http://127.0.0.1:1234/?token=abc"]


def test_the_browser_fallback_reports_a_failure(monkeypatch) -> None:
    monkeypatch.setattr("webbrowser.open", lambda _url: False)
    result = open_in_browser("http://127.0.0.1:1234/")
    assert result.opened is False
    assert result.detail


def test_the_package_reports_its_identity() -> None:
    assert APP_NAME == "VyDrill"
    assert __version__
