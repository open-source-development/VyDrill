"""Tests for the shell script that starts the application.

`run.sh` is the first thing a user runs, so the two ways it can fail have to
say what is wrong instead of leaving a raw error from the interpreter behind:
the script was separated from the project it belongs to, or the machine has
no graphical display for the desktop window to open on.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
RUN_SCRIPT = ROOT / "run.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="run.sh is the POSIX launcher; Windows uses run.bat",
)


def _fake_python(directory: Path) -> str:
    """A stand-in for the interpreter, so the script never starts the app.

    The script only ever asks the interpreter two things: whether it is new
    enough, and which file it should run. Both are answered here.

    The directory that is returned is the environment root, so that
    ``$VIRTUAL_ENV/bin/python`` points at the stand-in.
    """
    directory.mkdir(parents=True, exist_ok=True)
    python = directory / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then exit 0; fi\n'
        'echo "LAUNCHER_CALLED $*"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    python.chmod(0o755)
    return str(directory)


def _run(script: Path, environment: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run the script with a POSIX shell, whatever the script's own mode is."""
    assert shutil.which("sh"), "this test needs a POSIX shell"
    return subprocess.run(
        ["sh", str(script)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=str(cwd),
        env=environment,
    )


def test_the_script_is_executable_and_carries_a_shebang() -> None:
    """A clone must be able to start the program with `./run.sh`."""
    assert RUN_SCRIPT.is_file(), "run.sh is missing from the project root"
    assert os.access(RUN_SCRIPT, os.X_OK), "run.sh is not executable"
    first_line = RUN_SCRIPT.read_text(encoding="utf-8").splitlines()[0]
    assert first_line.startswith("#!"), "run.sh has no shebang"
    assert "sh" in first_line, f"unexpected shebang: {first_line}"


def test_the_script_finds_the_project_from_any_folder(tmp_path: Path) -> None:
    """The script resolves the project from its own path, not from the cwd."""
    environment = dict(os.environ)
    environment["VIRTUAL_ENV"] = _fake_python(tmp_path / "env")
    environment["DISPLAY"] = ":99"

    result = _run(RUN_SCRIPT, environment, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"LAUNCHER_CALLED {ROOT / 'launcher.py'}" in result.stdout


def test_a_separated_script_says_where_the_project_is(tmp_path: Path) -> None:
    """A copy of the script on its own must say so, not fail in Python."""
    lonely = tmp_path / "run.sh"
    shutil.copy2(RUN_SCRIPT, lonely)
    environment = dict(os.environ)
    environment["VIRTUAL_ENV"] = _fake_python(tmp_path / "env")

    result = _run(lonely, environment, tmp_path)

    assert result.returncode == 1
    assert "launcher.py not found" in result.stderr
    assert "project root" in result.stderr


@pytest.mark.skipif(sys.platform != "linux", reason="the check is for Linux")
def test_a_machine_without_a_display_is_told_to_use_the_browser(
    tmp_path: Path,
) -> None:
    """A headless machine cannot open a window and must be told what to do."""
    environment = dict(os.environ)
    environment["VIRTUAL_ENV"] = _fake_python(tmp_path / "env")
    environment.pop("DISPLAY", None)
    environment.pop("WAYLAND_DISPLAY", None)

    result = _run(RUN_SCRIPT, environment, tmp_path)

    assert result.returncode == 1
    assert "No graphical display" in result.stderr
    assert "--browser" in result.stderr
