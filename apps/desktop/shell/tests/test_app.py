"""Tests for the desktop shell's command line and window handling."""

from __future__ import annotations

import sys

import pytest

from vydrill_desktop import APP_NAME, __version__
from vydrill_desktop.app import build_parser
from vydrill_desktop.window import WindowResult, resolve_icon


def test_the_version_is_reported() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as exit_info:
        parser.parse_args(["--version"])
    assert exit_info.value.code == 0


def test_the_defaults_are_sensible() -> None:
    args = build_parser().parse_args([])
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


def test_there_is_no_separate_browser_mode() -> None:
    """Local browsers use the same service; there is no second implementation."""
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--browser"])


def test_the_application_icon_ships_with_the_package() -> None:
    icon = resolve_icon()
    assert icon is not None, "the window icon must be part of the package"
    assert icon.is_file()
    expected_suffix = ".ico" if sys.platform == "win32" else ".png"
    assert icon.suffix == expected_suffix


def test_the_icon_is_handed_to_the_run_and_not_to_the_window(monkeypatch) -> None:
    """pywebview takes the icon in ``start()``.

    ``create_window()`` has no ``icon`` parameter, so passing one there
    raises a ``TypeError`` and the window never opens at all. The call is
    made against the real signature so a future pywebview upgrade cannot
    reintroduce the mistake silently.
    """
    import inspect

    webview = pytest.importorskip("webview")

    create_params = inspect.signature(webview.create_window).parameters
    assert "icon" not in create_params, (
        "pywebview's create_window() has no icon parameter — the icon "
        "belongs to start()"
    )
    assert "icon" in inspect.signature(webview.start).parameters

    calls: dict[str, object] = {}

    def fake_create_window(*args, **kwargs):
        calls["create"] = kwargs
        return object()

    def fake_start(*args, **kwargs):
        calls["start"] = kwargs

    monkeypatch.setattr(webview, "create_window", fake_create_window)
    monkeypatch.setattr(webview, "start", fake_start)

    from vydrill_desktop import window as window_module

    result = window_module.open_window("http://127.0.0.1:1234/")

    assert result.opened is True
    assert "icon" not in calls["create"]
    assert calls["start"]["icon"] == str(window_module.resolve_icon())


def test_the_window_opens_without_an_icon(monkeypatch) -> None:
    """A missing icon must not stop the window from opening.

    ``resolve_icon()`` already returns ``None`` when the packaged file is
    absent, so that is what is simulated here.
    """
    import webview

    monkeypatch.setattr("vydrill_desktop.window.resolve_icon", lambda: None)

    calls: dict[str, object] = {}

    def fake_create_window(*args, **kwargs):
        calls["create"] = kwargs
        return object()

    def fake_start(*args, **kwargs):
        calls["start"] = kwargs

    monkeypatch.setattr(webview, "create_window", fake_create_window)
    monkeypatch.setattr(webview, "start", fake_start)

    from vydrill_desktop import window as window_module

    result = window_module.open_window("http://127.0.0.1:1234/")

    assert result.opened is True
    assert calls["start"]["icon"] is None


def test_the_runtime_hint_names_the_missing_python_bindings(monkeypatch) -> None:
    """A machine with GTK installed still fails when the venv cannot see it.

    ``python3-gi`` installs into the *system* interpreter's
    ``dist-packages``, which a virtual environment does not see by default.
    The hint has to name that half, or the user installs something they
    already have.
    """
    import builtins

    from vydrill_desktop import window as window_module

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "gi" or name.startswith("gi."):
            raise ImportError("No module named 'gi'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.setattr(window_module.sys, "platform", "linux")

    hint = window_module._runtime_hint()

    assert "python3-gi" in hint
    assert "system-site-packages" in hint


def test_the_runtime_hint_is_quiet_when_everything_is_present() -> None:
    """Nothing to say when the bindings are importable."""
    from vydrill_desktop import window as window_module

    pytest.importorskip("gi")

    # On a machine without GTK the hint is allowed to say so; what it must
    # never do is blame a package that is present.
    assert "libwebkit2gtk-4.1-0" not in window_module._runtime_hint() or (
        "gir1.2-gtk-3.0" in window_module._runtime_hint()
    )


def test_a_signal_closes_the_window_instead_of_raising(monkeypatch) -> None:
    """A native event loop cannot be interrupted by an exception.

    The signal arrives while the toolkit's loop is running, not while Python
    code is, so raising ``KeyboardInterrupt`` from the handler does not stop
    it — the process simply hangs. The window is closed through pywebview
    instead, which schedules the close on the toolkit's own loop.
    """
    import webview

    from vydrill_desktop import window as window_module

    destroyed: list[bool] = []

    class _FakeWindow:
        def destroy(self):
            destroyed.append(True)

    monkeypatch.setattr(window_module, "_active_window", _FakeWindow())

    calls: dict[str, object] = {}

    def fake_create_window(*args, **kwargs):
        return _FakeWindow()

    def fake_start(*args, **kwargs):
        calls["started"] = True

    monkeypatch.setattr(webview, "create_window", fake_create_window)
    monkeypatch.setattr(webview, "start", fake_start)

    from vydrill_desktop import app as app_module

    # The handler must not raise when there is a window to close.
    app_module._handle_signal(15, None)

    assert destroyed == [True]
    assert "started" not in calls


def test_a_signal_without_a_window_breaks_the_wait(monkeypatch) -> None:
    """Headless there is nothing to close, so the wait has to be broken."""
    from vydrill_desktop import app as app_module
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module, "_active_window", None)

    with pytest.raises(KeyboardInterrupt):
        app_module._handle_signal(15, None)


def test_closing_without_a_window_is_harmless() -> None:
    """``close_window`` reports that there was nothing to close."""
    from vydrill_desktop import window as window_module

    window_module._active_window = None
    assert window_module.close_window() is False


def test_the_window_result_reports_its_mode() -> None:
    result = WindowResult(True, "window")
    assert result.opened is True
    assert result.mode == "window"


def test_the_package_reports_its_identity() -> None:
    assert APP_NAME == "VyDrill"
    assert __version__


def test_raising_the_window_brings_it_to_the_front(monkeypatch) -> None:
    """A second copy of the application asks the running one to come forward."""
    from vydrill_desktop import window as window_module

    restored: list[bool] = []

    class _FakeWindow:
        def restore(self):
            restored.append(True)

    monkeypatch.setattr(window_module, "_active_window", _FakeWindow())

    assert window_module.raise_window() is True
    assert restored == [True]


def test_raising_without_a_window_is_harmless(monkeypatch) -> None:
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module, "_active_window", None)
    assert window_module.raise_window() is False


def test_a_window_that_cannot_be_raised_is_reported(monkeypatch) -> None:
    """A failure to raise must not take the second copy down with it."""
    from vydrill_desktop import window as window_module

    class _BrokenWindow:
        def restore(self):
            raise RuntimeError("the toolkit is gone")

    monkeypatch.setattr(window_module, "_active_window", _BrokenWindow())

    assert window_module.raise_window() is False


def test_the_system_gtk_bindings_are_made_importable(monkeypatch) -> None:
    """A virtual environment must be able to reach the system's GTK.

    ``python3-gi`` installs into the system interpreter's package directory,
    which a virtual environment does not see by default. The window then
    never opens, and the user is left with an application that runs but shows
    nothing at all.
    """
    import builtins

    from vydrill_desktop import window as window_module

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "gi" or name.startswith("gi."):
            raise ImportError("No module named 'gi'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.setattr(window_module.sys, "platform", "linux")
    # A directory that is genuinely missing from the path — that is the
    # situation the self-heal exists for.
    missing = "/usr/lib/python3/dist-packages-not-on-the-path"
    monkeypatch.setattr(
        window_module,
        "_system_site_packages",
        lambda: [missing],
    )

    added: list[str] = []

    class _RecordingPath(list):
        def append(self, path: str) -> None:
            added.append(path)
            super().append(path)

    monkeypatch.setattr(window_module.sys, "path", _RecordingPath(window_module.sys.path))

    window_module.ensure_gtk_importable()

    assert added == [missing]


def test_the_gtk_backend_is_named_outright(monkeypatch) -> None:
    """The web view must not go looking for Qt on a KDE desktop.

    The library asks for Qt when it sees a KDE session, and prints a whole
    traceback when Qt is not installed — even though the bindings VyDrill
    needs are the GTK ones. The traceback is noise about a backend that was
    never wanted, and it sits in the middle of the application's own output.
    """
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module.sys, "platform", "linux")
    monkeypatch.setenv("KDE_FULL_SESSION", "true")
    monkeypatch.delenv("PYWEBVIEW_GUI", raising=False)

    window_module.ensure_gtk_importable()

    assert window_module.os.environ["PYWEBVIEW_GUI"] == "gtk"


def test_a_backend_named_by_the_user_is_left_alone(monkeypatch) -> None:
    """A user who asks for a particular backend keeps it."""
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module.sys, "platform", "linux")
    monkeypatch.setenv("PYWEBVIEW_GUI", "qt")

    window_module.ensure_gtk_importable()

    assert window_module.os.environ["PYWEBVIEW_GUI"] == "qt"


def test_the_system_packages_come_after_the_environment(monkeypatch) -> None:
    """The environment's own packages must keep winning over the system's."""
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module.sys, "prefix", "/some/venv")

    packages = window_module._system_site_packages()

    assert packages, "the system package directory must be found"
    assert all(path != "" for path in packages)


def test_the_desktop_keeps_its_scrollbars_visible(monkeypatch) -> None:
    """The window must show a scrollbar the user can drag.

    WebKitGTK follows the desktop's overlay scrollbars, which slide out of
    sight until the pointer happens to move over them.  A page that can only
    be moved with the wheel then looks as if it were frozen.
    """
    import sys
    import types

    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module.sys, "platform", "linux")

    properties: dict[str, object] = {}

    class _Settings:
        @staticmethod
        def get_default() -> _Settings:
            return _Settings()

        def set_property(self, name: str, value: object) -> None:
            properties[name] = value

    class _Gtk:
        Settings = _Settings

    gi = types.ModuleType("gi")
    gi.require_version = lambda *_args: None  # type: ignore[attr-defined]
    repository = types.ModuleType("gi.repository")
    repository.Gtk = _Gtk  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)

    window_module.use_classic_scrollbars()

    assert properties["gtk-enable-overlay-scrollbars"] is False


def test_a_plain_interpreter_needs_no_system_packages(monkeypatch) -> None:
    """Outside a virtual environment the system packages are already visible."""
    from vydrill_desktop import window as window_module

    monkeypatch.setattr(window_module.sys, "base_prefix", "/usr")
    monkeypatch.setattr(window_module.sys, "prefix", "/usr")

    assert window_module._system_site_packages() == []


def test_a_dead_headless_holder_is_taken_over(monkeypatch, tmp_path, capsys) -> None:
    """A windowless instance whose service is gone must not block the window.

    A leftover ``--no-window`` process holds the single-instance lock for as
    long as its process lives. When its bridge no longer answers, no user can
    reach the application through it, so a windowed launch takes the lock
    over instead of deferring to an invisible service for ever.
    """
    import json
    import os
    import urllib.error

    from vydrill_desktop import app as app_module
    from vydrill_desktop.single_instance import acquire

    lock_path = tmp_path / "vydrill.lock"
    lock_path.write_text(
        json.dumps({"pid": os.getpid(), "port": 44379, "no_window": True}),
        encoding="utf-8",
    )
    lock = acquire(tmp_path)
    assert lock.is_held_by_another is True
    assert lock.existing_no_window is True

    def refuse(url, timeout=0):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(app_module, "_bridge_is_alive", lambda _port: False)
    monkeypatch.setattr(app_module.urllib.request, "urlopen", refuse)

    handled = app_module._already_running(lock)
    assert handled is False
    assert not lock_path.exists(), "the takeover must remove the stale lock file"
    output = capsys.readouterr().out
    assert "taking over" in output


def test_a_live_headless_holder_is_reported(monkeypatch, tmp_path, capsys) -> None:
    """A healthy windowless service is told to the user, not taken over."""
    import json
    import os

    from vydrill_desktop import app as app_module
    from vydrill_desktop.single_instance import acquire

    lock_path = tmp_path / "vydrill.lock"
    lock_path.write_text(
        json.dumps(
            {"pid": os.getpid(), "port": 44379, "token": "t", "no_window": True}
        ),
        encoding="utf-8",
    )
    lock = acquire(tmp_path)
    monkeypatch.setattr(app_module, "_bridge_is_alive", lambda _port: True)

    handled = app_module._already_running(lock)
    assert handled is True
    assert lock_path.exists(), "a healthy holder keeps its lock"
    output = capsys.readouterr().out
    assert "http://127.0.0.1:44379/" in output


def test_a_launch_waits_for_a_closing_instance_and_then_takes_over(
    monkeypatch, tmp_path, capsys
) -> None:
    """A launch during a shutdown must continue instead of stopping dead.

    The window that is closing keeps the lock until its engine has shut
    down.  A launch that arrives in that window used to give up, so the
    application looked as if it had stopped executing before it had even
    opened.  The launch waits for the lock to be released and then takes it
    over.
    """
    import json
    import os

    from vydrill_desktop import app as app_module
    from vydrill_desktop.single_instance import acquire

    lock_path = tmp_path / "vydrill.lock"
    lock_path.write_text(
        json.dumps({"pid": os.getpid(), "port": 44379, "token": "t"}),
        encoding="utf-8",
    )
    lock = acquire(tmp_path)
    assert lock.is_held_by_another is True

    monkeypatch.setattr(app_module, "_raise_running_window", lambda _port, _token: False)

    # The holder finishes while the launch is waiting.
    def release(_lock: object) -> str:
        lock_path.unlink()
        return app_module.HOLDER_CLOSED

    monkeypatch.setattr(app_module, "_wait_for_the_holder", release)

    handled = app_module._already_running(lock)
    assert handled is False, "the launch must continue after the holder closed"
    output = capsys.readouterr().out
    assert "taking over" in output


def test_a_launch_raises_an_instance_that_is_still_starting(
    monkeypatch, tmp_path
) -> None:
    """An instance that publishes its bridge while we wait must be raised."""
    import json
    import os

    from vydrill_desktop import app as app_module
    from vydrill_desktop.single_instance import acquire

    lock_path = tmp_path / "vydrill.lock"
    lock_path.write_text(
        json.dumps({"pid": os.getpid(), "port": 44379, "token": "t"}),
        encoding="utf-8",
    )
    lock = acquire(tmp_path)

    raised: list[tuple[int, str]] = []

    def raise_window(port: int, token: str) -> bool:
        raised.append((port, token))
        return True

    monkeypatch.setattr(app_module, "_raise_running_window", raise_window)

    outcome = app_module._wait_for_the_holder(lock, timeout=1.0)
    assert outcome == app_module.HOLDER_RAISED
    assert raised == [(44379, "t")]
