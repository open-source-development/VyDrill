"""The WebView2 loader that is put on ``Path`` must match the *process*.

pywebview ships the native ``WebView2Loader.dll`` for three architectures and
puts all three folders on ``Path``.  The CLR resolves the loader through that
variable, and the first folder that holds the file wins, so the folder of the
wrong architecture has to stay out of the way.

pywebview's own order (``win-arm64``, ``win-x64``, ``win-x86``) puts the
ARM64 loader first, which breaks an x64 process.  The fix orders the folders
by the architecture of the **running process** — not by the architecture of the
machine, which is what ``platform.machine()`` reports on Windows.

The build applies this patch to the pywebview copy inside the Wine prefix
before PyInstaller freezes it, so the patch is part of what the installer
ships.  These tests cover the patch itself: the code it writes has to pick the
x86 loader for a 32-bit process even on a machine that reports ``AMD64``.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

PATCH_SCRIPT = (
    Path(__file__).resolve().parents[4] / "build" / "scripts" / "patch_pywebview.py"
)


def _load_patch_module() -> ModuleType:
    """Import the patch script by path — it is a build tool, not a package."""
    spec = importlib.util.spec_from_file_location("patch_pywebview", PATCH_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


UPSTREAM_EDGE_CHROMIUM = '''\
import json
import logging
import os

import clr

clr.AddReference('System.Windows.Forms')

from webview.util import interop_dll_path

for platform in ('win-arm64', 'win-x64', 'win-x86'):
    os.environ['Path'] += ';' + interop_dll_path(platform)
'''


def _make_site_packages(tmp_path: Path, edge_chromium: str) -> Path:
    """Build the smallest tree ``patch_edgechromium`` will accept."""
    platforms = tmp_path / "webview" / "platforms"
    platforms.mkdir(parents=True)
    (platforms / "edgechromium.py").write_text(edge_chromium, encoding="utf-8")
    return tmp_path


def _patched_source(tmp_path: Path, edge_chromium: str) -> str:
    """Apply the patch to a copy of pywebview and return the new source."""
    module = _load_patch_module()
    site_packages = _make_site_packages(tmp_path, edge_chromium)
    module.patch_edgechromium(site_packages)
    return (site_packages / "webview" / "platforms" / "edgechromium.py").read_text(
        encoding="utf-8"
    )


def _extract_helpers(source: str) -> str:
    """Pull the two helper functions out of the patched module."""
    start = source.index("def _webview2_loader_platform():")
    end = source.index("for platform in _webview2_loader_platforms():")
    block = source[start:end]
    # The helpers import ``struct``/``sysconfig`` for themselves; the test
    # injects its own stand-ins instead.
    return re.sub(r"^[ \t]*import (?:struct|sysconfig)\n", "", block, flags=re.MULTILINE)


def _run_helpers(source: str, *, pointer_bytes: int, interpreter_tag: str) -> list[str]:
    """Run the patched helpers and return the folder order they produce."""
    namespace: dict[str, object] = {
        "struct": SimpleNamespace(calcsize=lambda _fmt: pointer_bytes),
        "sysconfig": SimpleNamespace(get_platform=lambda: interpreter_tag),
    }
    exec(compile(_extract_helpers(source), "<patched>", "exec"), namespace)  # noqa: S102
    return list(namespace["_webview2_loader_platforms"]())  # type: ignore[operator]


def test_the_patch_keeps_the_x86_loader_first_for_a_32_bit_process(tmp_path: Path) -> None:
    """A 32-bit process must not load the x64 loader.

    On a 64-bit Windows, a 32-bit interpreter reports ``AMD64`` from
    ``platform.machine()``.  Following that answer puts the x64 loader first
    and WebView2 fails with ``Bad format. (0x8007000B)``.
    """
    source = _patched_source(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    order = _run_helpers(source, pointer_bytes=4, interpreter_tag="win32")

    assert order[0] == "win-x86"


def test_the_patch_keeps_the_x64_loader_first_for_a_64_bit_process(tmp_path: Path) -> None:
    """The x64 build must not load the ARM64 loader."""
    source = _patched_source(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    order = _run_helpers(source, pointer_bytes=8, interpreter_tag="win-amd64")

    assert order[0] == "win-x64"


def test_the_patch_uses_the_arm64_loader_for_an_arm64_interpreter(
    tmp_path: Path,
) -> None:
    """A 64-bit ARM64 interpreter needs the ARM64 loader."""
    source = _patched_source(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    order = _run_helpers(source, pointer_bytes=8, interpreter_tag="win-arm64")

    assert order[0] == "win-arm64"


def test_the_patch_survives_a_bundle_that_ships_one_loader_only(
    tmp_path: Path,
) -> None:
    """A bundle carries only the loader of its own architecture.

    The build removes the other two loader folders, so the lookup has to
    tolerate a missing folder instead of raising ``FileNotFoundError`` and
    taking the whole application down before the window opens.
    """
    source = _patched_source(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    start = source.index("def _webview2_loader_platform():")
    loop = source.index("for platform in _webview2_loader_platforms():")
    block = source[start : source.index("\n\n", loop)]
    # The helpers import ``struct``/``sysconfig`` for themselves; the test
    # injects its own stand-ins instead.
    block = re.sub(
        r"^[ \t]*import (?:struct|sysconfig)\n", "", block, flags=re.MULTILINE
    )

    def fake_interop_dll_path(name: str) -> str:
        if name != "win-x86":
            raise FileNotFoundError(name)
        return r"C:\bundle\_internal\webview\lib\runtimes\win-x86\native"

    namespace: dict[str, object] = {
        "os": SimpleNamespace(environ={"Path": r"C:\Windows"}),
        "interop_dll_path": fake_interop_dll_path,
        "struct": SimpleNamespace(calcsize=lambda _fmt: 4),
        "sysconfig": SimpleNamespace(get_platform=lambda: "win32"),
    }
    exec(compile(block, "<patched>", "exec"), namespace)  # noqa: S102

    path = namespace["os"].environ["Path"]  # type: ignore[attr-defined]
    assert "win-x86" in path
    assert "win-x64" not in path
    assert "win-arm64" not in path


def _calls_platform_machine(source: str) -> bool:
    """Does the code call ``platform.machine()``?

    The prose in the docstrings mentions it on purpose, so the question is
    asked of the parsed code rather than of the text.
    """
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "machine"
        ):
            return True
    return False


def test_the_patch_does_not_ask_the_machine_for_the_architecture(tmp_path: Path) -> None:
    """The host architecture must not be consulted at all.

    ``platform.machine()`` is the wrong source on Windows: it answers "what
    is this machine", not "what is this process".
    """
    source = _patched_source(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    assert not _calls_platform_machine(source)


def test_the_patch_can_be_applied_to_an_already_patched_file(tmp_path: Path) -> None:
    """The Wine prefixes already carry an older patch.

    The patch has to be able to replace it, otherwise the build would keep
    shipping the old helper.
    """
    module = _load_patch_module()
    site_packages = _make_site_packages(tmp_path, UPSTREAM_EDGE_CHROMIUM)

    module.patch_edgechromium(site_packages)
    first = (site_packages / "webview" / "platforms" / "edgechromium.py").read_text(
        encoding="utf-8"
    )

    module.patch_edgechromium(site_packages)
    second = (site_packages / "webview" / "platforms" / "edgechromium.py").read_text(
        encoding="utf-8"
    )

    assert not _calls_platform_machine(second)
    # ``_webview2_loader_platform`` is a prefix of ``_webview2_loader_platforms``,
    # so the definition is counted with its line break.
    assert second.count("\ndef _webview2_loader_platform():\n") == 1

    order = _run_helpers(second, pointer_bytes=4, interpreter_tag="win32")
    assert order[0] == "win-x86"
    assert first != second


def test_the_patch_refuses_a_file_it_does_not_understand(tmp_path: Path) -> None:
    """A silent no-op would leave the bug in place, so it has to fail loudly."""
    module = _load_patch_module()
    site_packages = _make_site_packages(tmp_path, "import os\n")

    with pytest.raises(RuntimeError):
        module.patch_edgechromium(site_packages)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-v"]))
