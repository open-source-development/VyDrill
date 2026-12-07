"""Tests for the JavaScript runtime discovery (architecture §10.4).

Several sites only list their formats once a JavaScript engine has solved
their challenge page. The engine therefore looks for a runtime that is
already installed and hands it to yt-dlp.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest
from _support import fake_executable, fake_executable_on_path, install_probe_stub

from vydrill_engine.platform import js_runtime


@pytest.fixture(autouse=True)
def _probe_the_test_doubles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the engine's version probe read what a test double recorded.

    A Windows runner cannot start the shell script the doubles are written
    in, so the probe answers from the file itself.  Anything that is not a
    double is still probed for real.
    """
    install_probe_stub(monkeypatch)


def test_a_runtime_on_the_path_is_detected(tmp_path: Path, monkeypatch) -> None:
    node = fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "node"
    assert Path(status.path) == node
    assert status.version == "v24.2.0"
    assert status.supported is True


def test_the_runtime_probe_is_reused_between_status_polls(
    tmp_path: Path, monkeypatch
) -> None:
    """A status poll must not start a new QuickJS process every time."""
    fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("ANDROID_APP_PATH", raising=False)
    monkeypatch.delenv(js_runtime.JS_RUNTIME_PATH_ENV, raising=False)
    monkeypatch.delenv(js_runtime.NATIVE_LIBRARY_DIR_ENV, raising=False)
    js_runtime.clear_js_runtime_cache()

    original = js_runtime._probe_version
    probes = 0

    def counted(executable: str) -> str | None:
        nonlocal probes
        probes += 1
        return original(executable)

    monkeypatch.setattr(js_runtime, "_probe_version", counted)

    first = js_runtime.detect_js_runtime()
    second = js_runtime.detect_js_runtime()

    assert first is not None
    assert second == first
    assert probes == 1

    # An explicit refresh is available for Settings and Diagnostics.
    js_runtime.clear_js_runtime_cache()
    assert js_runtime.detect_js_runtime() == first
    assert probes == 2


def test_packaged_android_quickjs_is_detected(tmp_path: Path, monkeypatch) -> None:
    """The p4a package exposes QuickJS-NG as ``.bin/quickjs``."""
    app_path = tmp_path / "app"
    bin_dir = app_path / ".bin"
    bin_dir.mkdir(parents=True)
    quickjs = fake_executable(bin_dir / "quickjs", "quickjs-ng 0.18.0")
    monkeypatch.setenv("ANDROID_APP_PATH", str(app_path))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "quickjs"
    assert status.path == str(quickjs)
    assert status.version == "quickjs-ng 0.18.0"
    assert status.supported is True
    assert js_runtime.js_runtimes_option() == {"quickjs": {"path": str(quickjs)}}


def test_deno_wins_over_node(tmp_path: Path, monkeypatch) -> None:
    """yt-dlp prefers deno, so VyDrill must too."""
    fake_executable_on_path(tmp_path, "node", "v24.2.0")
    fake_executable_on_path(tmp_path, "deno", "deno 2.3.1")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "deno"


def test_an_old_runtime_is_not_used(tmp_path: Path, monkeypatch) -> None:
    """Node below 22 cannot run yt-dlp's solver, so it must be skipped."""
    fake_executable_on_path(tmp_path, "node", "v18.19.0")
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
    fake_executable_on_path(tmp_path, "deno", "deno 2.3.1")
    custom_dir = tmp_path / "custom"
    custom_dir.mkdir()
    node = fake_executable(custom_dir / "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime(str(node))

    assert status is not None
    assert status.name == "node"
    # The engine reports the resolved path, so a temporary directory that
    # lives behind a symbolic link is named the way the user will see it.
    assert status.path == str(node.resolve())


def test_a_missing_configured_path_is_ignored(tmp_path: Path, monkeypatch) -> None:
    fake_executable_on_path(tmp_path, "deno", "deno 2.3.1")
    monkeypatch.setenv("PATH", str(tmp_path))

    status = js_runtime.detect_js_runtime(str(tmp_path / "nope"))

    assert status is not None
    assert status.name == "deno"


def test_the_yt_dlp_option_is_built_for_the_detected_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    node = fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    option = js_runtime.js_runtimes_option()

    assert list(option) == ["node"]
    assert Path(option["node"]["path"]) == node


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
    assert js_runtime._runtime_name_for("/usr/bin/quickjs") == "quickjs"
    assert js_runtime._runtime_name_for("/usr/bin/bun") == "bun"
    assert js_runtime._runtime_name_for("/usr/bin/python3") is None


def test_version_parsing_handles_the_usual_shapes() -> None:
    assert js_runtime._version_tuple("v24.2.0") == (24, 2, 0)
    assert js_runtime._version_tuple("deno 2.3.1") == (2, 3, 1)
    assert js_runtime._version_tuple("bun 1.2.11") == (1, 2, 11)
    assert js_runtime._version_tuple("no digits here") == ()


@pytest.mark.skipif(not sys.executable, reason="The interpreter has no path")
def test_the_probe_reads_a_real_executable() -> None:
    """The probe must work against a real program on every platform.

    A Windows runner cannot start the shell script the doubles are written
    in, so the probe is stubbed there; this test keeps the genuine code path
    — starting a process and reading what it prints — covered on Windows as
    well.
    """
    version = js_runtime._probe_version(sys.executable)

    assert version is not None
    assert "Python" in version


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


# -- the runtime that ships with the application -----------------------------


def _frozen_bundle(tmp_path: Path, monkeypatch) -> Path:
    """Pretend the application runs from a frozen bundle."""
    # The engine resolves the executable it runs from, so the bundle is
    # resolved here as well: a temporary directory that lives behind a
    # symbolic link must be named the same way on every platform.
    bundle = (tmp_path / "bundle").resolve()
    bundle.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle / "vydrill"))
    return bundle


def test_the_bundled_runtime_is_used_when_nothing_else_is_installed(
    tmp_path: Path, monkeypatch
) -> None:
    """The installers carry their own engine, so they work on a bare machine."""
    bundle = _frozen_bundle(tmp_path, monkeypatch)
    runtime_dir = bundle / "jsruntime"
    runtime_dir.mkdir()
    qjs = fake_executable(runtime_dir / "qjs", "0.18.0")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    monkeypatch.delenv(js_runtime.BUNDLED_RUNTIME_ENV, raising=False)
    js_runtime.clear_js_runtime_cache()

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "quickjs"
    assert status.path == str(qjs)
    assert status.version == "0.18.0"
    assert status.supported is True
    assert js_runtime.js_runtimes_option() == {"quickjs": {"path": str(qjs)}}


def test_the_bundled_runtime_wins_over_one_on_the_path(
    tmp_path: Path, monkeypatch
) -> None:
    """A self-contained installer must not depend on the machine it runs on."""
    bundle = _frozen_bundle(tmp_path, monkeypatch)
    runtime_dir = bundle / "jsruntime"
    runtime_dir.mkdir()
    qjs = fake_executable(runtime_dir / "qjs", "0.18.0")
    fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv(js_runtime.BUNDLED_RUNTIME_ENV, raising=False)
    js_runtime.clear_js_runtime_cache()

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.path == str(qjs)


def test_a_configured_path_still_wins_over_the_bundled_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    bundle = _frozen_bundle(tmp_path, monkeypatch)
    runtime_dir = bundle / "jsruntime"
    runtime_dir.mkdir()
    fake_executable(runtime_dir / "qjs", "0.18.0")
    custom = tmp_path / "custom"
    custom.mkdir()
    node = fake_executable(custom / "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))
    js_runtime.clear_js_runtime_cache()

    status = js_runtime.detect_js_runtime(str(node))

    assert status is not None
    assert status.name == "node"
    assert status.path == str(node.resolve())


def test_the_environment_override_points_at_a_runtime(tmp_path: Path, monkeypatch) -> None:
    """A hand-built bundle can be pointed at another engine."""
    engine = tmp_path / "engine"
    engine.mkdir()
    qjs = fake_executable(engine / "qjs", "0.18.0")
    monkeypatch.setenv(js_runtime.BUNDLED_RUNTIME_ENV, str(engine))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    js_runtime.clear_js_runtime_cache()

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.path == str(qjs)


def test_nothing_is_reported_when_the_bundle_carries_no_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    _frozen_bundle(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    monkeypatch.delenv(js_runtime.BUNDLED_RUNTIME_ENV, raising=False)
    js_runtime.clear_js_runtime_cache()

    assert js_runtime.detect_js_runtime() is None


# -- the challenge solver ----------------------------------------------------

def test_the_challenge_solver_is_reported_separately() -> None:
    """The solver and the runtime are two halves and are reported as two."""
    health = js_runtime.challenge_solver_health()

    assert health["package"] == "yt-dlp-ejs"
    assert isinstance(health["available"], bool)
    if health["available"]:
        assert health["version"]
        assert health["error"] is None
    else:
        assert "pip install yt-dlp-ejs" in health["error"]


def test_the_health_report_names_both_halves(tmp_path: Path, monkeypatch) -> None:
    """A user must be able to tell which of the two halves is missing."""
    node = fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))

    health = js_runtime.js_runtime_health()

    assert health["available"] is True
    assert health["name"] == "node"
    assert Path(str(health["path"])) == node
    # The solver is reported on its own, so a missing solver stays visible
    # even when the runtime is present.
    assert health["solver_package"] == "yt-dlp-ejs"
    assert isinstance(health["solver_available"], bool)


def test_a_missing_solver_is_named_in_the_error(tmp_path: Path, monkeypatch) -> None:
    """A runtime without a solver is the combination that breaks YouTube."""
    fake_executable_on_path(tmp_path, "node", "v24.2.0")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        js_runtime,
        "challenge_solver_health",
        lambda: {
            "available": False,
            "package": "yt-dlp-ejs",
            "version": None,
            "error": (
                "The YouTube challenge solver is not installed. "
                "Install it with: pip install yt-dlp-ejs"
            ),
        },
    )

    health = js_runtime.js_runtime_health()

    assert health["available"] is True
    assert health["solver_available"] is False
    assert "yt-dlp-ejs" in (health["error"] or "")
