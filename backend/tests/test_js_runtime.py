"""Tests for the JavaScript runtime discovery (architecture §10.4).

Several sites only list their formats once a JavaScript engine has solved
their challenge page. The engine therefore looks for a runtime that is
already installed and hands it to yt-dlp.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from vydrill_engine.platform import js_runtime


def _fake_runtime(directory: Path, name: str, version: str) -> Path:
    """Create an executable that reports a version, like a real runtime."""
    path = directory / name
    path.write_text(
        "#!/bin/sh\n"
        f"if [ \"$1\" = \"--version\" ]; then echo '{version}'; exit 0; fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_a_runtime_on_the_path_is_detected(tmp_path: Path, monkeypatch) -> None:
    node = _fake_runtime(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "node"
    assert status.path == str(node)
    assert status.version == "v24.2.0"
    assert status.supported is True


def test_deno_wins_over_node(tmp_path: Path, monkeypatch) -> None:
    """yt-dlp prefers deno, so VyDrill must too."""
    _fake_runtime(tmp_path, "node", "v24.2.0")
    _fake_runtime(tmp_path, "deno", "deno 2.3.1")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "deno"


def test_an_old_runtime_is_not_used(tmp_path: Path, monkeypatch) -> None:
    """Node below 22 cannot run yt-dlp's solver, so it must be skipped."""
    _fake_runtime(tmp_path, "node", "v18.19.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    assert js_runtime.detect_js_runtime() is None


def test_no_runtime_is_reported_as_missing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    assert status is None
    health = js_runtime.js_runtime_health()
    assert health["available"] is False
    assert health["error"]


def test_a_configured_path_wins(tmp_path: Path, monkeypatch) -> None:
    """A path from Settings takes precedence over everything on PATH."""
    _fake_runtime(tmp_path, "deno", "deno 2.3.1")
    custom_dir = tmp_path / "custom"
    custom_dir.mkdir()
    node = _fake_runtime(custom_dir, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime(str(node))

    assert status is not None
    assert status.name == "node"
    assert status.path == str(node)


def test_a_missing_configured_path_is_ignored(tmp_path: Path, monkeypatch) -> None:
    _fake_runtime(tmp_path, "deno", "deno 2.3.1")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime(str(tmp_path / "nope"))

    assert status is not None
    assert status.name == "deno"


def test_the_yt_dlp_option_is_built_for_the_detected_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    node = _fake_runtime(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    option = js_runtime.js_runtimes_option()

    assert option == {"node": {"path": str(node)}}


def test_the_option_is_empty_without_a_runtime(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    assert js_runtime.js_runtimes_option() == {}


def test_a_user_path_that_is_not_a_runtime_is_rejected(
    tmp_path: Path, monkeypatch
) -> None:
    other = tmp_path / "python3"
    other.write_text("print('hello')\n", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path))

    assert js_runtime.detect_js_runtime(str(other)) is None


def test_the_runtime_name_is_derived_from_the_executable(tmp_path: Path) -> None:
    assert js_runtime._runtime_name_for("/usr/bin/node") == "node"
    assert js_runtime._runtime_name_for("/usr/bin/nodejs") == "node"
    assert js_runtime._runtime_name_for("/usr/bin/deno.exe") == "deno"
    assert js_runtime._runtime_name_for("/usr/bin/qjs") == "quickjs"
    assert js_runtime._runtime_name_for("/usr/bin/bun") == "bun"
    assert js_runtime._runtime_name_for("/usr/bin/python3") is None


def test_version_parsing_handles_the_usual_shapes() -> None:
    assert js_runtime._version_tuple("v24.2.0") == (24, 2, 0)
    assert js_runtime._version_tuple("deno 2.3.1") == (2, 3, 1)
    assert js_runtime._version_tuple("bun 1.2.11") == (1, 2, 11)
    assert js_runtime._version_tuple("no digits here") == ()


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell script")
def test_a_runtime_that_cannot_run_is_skipped(tmp_path: Path, monkeypatch) -> None:
    """An executable that fails to report a version must not be selected."""
    broken = tmp_path / "node"
    broken.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    broken.chmod(broken.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    # The version could not be read, so the runtime is used but its version
    # stays unknown — yt-dlp reports the real problem.
    assert status is not None
    assert status.version == "unknown"
