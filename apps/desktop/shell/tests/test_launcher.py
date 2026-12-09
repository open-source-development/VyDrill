"""Tests for the one-file desktop launcher."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[4]


def _launcher_module() -> ModuleType:
    """Load the repository-root launcher without making it a package."""
    spec = importlib.util.spec_from_file_location("vydrill_launcher", ROOT / "launcher.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_stale_frontend_is_built_from_its_own_directory(monkeypatch, tmp_path: Path) -> None:
    """The frontend's package.json is not at the repository root.

    Running npm from the root fails with ENOENT, which used to make the
    desktop application stop executing whenever its compiled interface was
    older than the sources.
    """
    launcher = _launcher_module()
    frontend = tmp_path / "frontend"
    static = tmp_path / "static"
    frontend.mkdir()
    static.mkdir()

    monkeypatch.setattr(launcher, "FRONTEND_DIR", frontend)
    monkeypatch.setattr(launcher, "STATIC_DIR", static)
    monkeypatch.setattr(launcher, "interface_is_stale", lambda: True)
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: "/usr/bin/npm")

    calls: list[tuple[list[str], Path | None]] = []

    def fake_run(
        command: list[str],
        *,
        description: str,
        cwd: Path | None = None,
    ) -> int:
        del description
        calls.append((command, cwd))
        if command[-1].endswith("build_ui.py"):
            (static / "index.html").write_text("<!doctype html>", encoding="utf-8")
        return 0

    monkeypatch.setattr(launcher, "run", fake_run)

    assert launcher.check_interface() is True
    assert calls, "the stale interface should have been rebuilt"
    assert calls[0][0][:3] == ["/usr/bin/npm", "run", "build"]
    assert calls[0][1] == frontend


def test_a_project_copied_from_another_machine_is_repaired(
    monkeypatch, tmp_path: Path
) -> None:
    """A copied project keeps an editable link to the folder it came from.

    The launcher has to notice that the application cannot be imported and
    repair the link itself, instead of failing with "No module named
    vydrill_desktop" when the application is started.
    """
    launcher = _launcher_module()
    venv_dir = tmp_path / ".venv"
    python = venv_dir / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")

    monkeypatch.setattr(launcher, "VENV_DIR", venv_dir)
    monkeypatch.setattr(launcher, "venv_python", lambda: python)
    monkeypatch.setattr(launcher, "venv_is_usable", lambda: True)
    monkeypatch.setattr(launcher, "fingerprint", lambda: "abc")
    monkeypatch.setattr(
        launcher,
        "read_stamp",
        lambda: {"fingerprint": "abc", "root": str(launcher.ROOT)},
    )
    monkeypatch.setattr(launcher, "write_stamp", lambda: None)

    calls: list[list[str]] = []
    monkeypatch.setattr(
        launcher,
        "run",
        lambda command, **_kwargs: calls.append(command) or 0,
    )

    # The application cannot be imported at first; the repair fixes it.
    answers = iter([False, True])
    monkeypatch.setattr(launcher, "package_is_importable", lambda _python: next(answers))

    assert launcher.install(force=False) is True
    assert any("-e" in command for command in calls), calls


def test_the_install_stamp_records_the_project_root(
    monkeypatch, tmp_path: Path
) -> None:
    """The place the environment was made in is part of the record.

    A project that is copied to another folder keeps the editable link to
    the old one, so the stamp has to say where the environment belongs.
    """
    launcher = _launcher_module()
    stamp = tmp_path / "stamp.json"
    monkeypatch.setattr(launcher, "STAMP", stamp)

    launcher.write_stamp()

    recorded = json.loads(stamp.read_text(encoding="utf-8"))
    assert recorded["root"] == str(launcher.ROOT)


def test_a_missing_webview_runtime_is_reported(monkeypatch, tmp_path: Path, capsys) -> None:
    """A machine without the WebKitGTK typelib is told what to install.

    The typelib has its own package, and it is the half of the runtime that
    is usually missing.  Without it the window cannot open even though every
    shared library is already installed.
    """
    launcher = _launcher_module()
    monkeypatch.setattr(launcher, "venv_python", lambda: tmp_path / "python")
    monkeypatch.setattr(launcher.sys, "platform", "linux")

    class Completed:
        returncode = 0
        stdout = "MISSING Namespace WebKit2 not available\n"
        stderr = ""

    monkeypatch.setattr(launcher.subprocess, "run", lambda *_a, **_k: Completed())

    assert launcher.check_webview_runtime() is False
    printed = capsys.readouterr().out
    assert "gir1.2-webkit2-4.1" in printed


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the signal-forwarding test relies on POSIX signals",
)
def test_a_stopped_launcher_stops_the_application(tmp_path: Path) -> None:
    """The application must not survive its launcher.

    A leftover instance keeps the single-instance lock, so the next launch
    finds an invisible instance and never opens a window.
    """
    pid_file = tmp_path / "child.pid"

    # The helper is a separate process, so it can be stopped from here.
    helper = tmp_path / "helper.py"
    helper.write_text(
        _HELPER_SCRIPT.replace("__PID_FILE__", repr(str(pid_file))),
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [sys.executable, str(helper)],
        env={**os.environ, "VYDRILL_LAUNCHER": str(ROOT / "launcher.py")},
    )

    try:
        # Wait for the child to write its pid.
        deadline = time.monotonic() + 20
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert pid_file.exists(), "child did not write its pid in time"
        child_pid = int(pid_file.read_text().strip())
        assert child_pid > 0

        # The child is alive now.
        os.kill(child_pid, 0)

        # Stop the launcher (the helper, which called run_application).
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=20)

        # The child must be gone too.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
                time.sleep(0.1)
            except OSError:
                break
        else:
            pytest.fail(f"child {child_pid} survived its launcher")
    finally:
        with contextlib.suppress(OSError):
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


# Helper script run as a separate process so it can be stopped from the test
# and the child it started checked for survival.
_HELPER_SCRIPT = """
import importlib.util
import os
import sys
from pathlib import Path

launcher_path = Path(os.environ["VYDRILL_LAUNCHER"])
spec = importlib.util.spec_from_file_location("vydrill_launcher", launcher_path)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

command = [
    sys.executable,
    "-c",
    "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(300)",
    __PID_FILE__,
]
launcher.run_application(command)
"""
