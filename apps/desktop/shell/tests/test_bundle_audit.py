"""A shipped bundle must contain only binaries the target can load.

Two defects slipped through the installer builds:

* the Linux bundles carried pywebview's whole ``webview/lib`` folder — the
  WebView2 managed assemblies, the WebView2 loader for all three Windows
  runtimes and the Android jar.  None of it is reachable on Linux, and the
  x64/arm64 loaders are 64-bit PE files, so a 32-bit Linux artefact ended up
  carrying 64-bit Windows binaries.
* the Windows i386 bundle carried ``clr_loader/ffi/dlls/amd64/ClrLoader.dll``
  next to the ``x86`` one it actually loads, because ``load_netfx()`` picks
  the folder with ``sys.maxsize > 2**32``.

These tests cover the pruning and the audit that keep both out.
"""

from __future__ import annotations

import importlib.util
import struct
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = REPO_ROOT / "build" / "scripts"


def _load_module(name: str, path: Path) -> ModuleType:
    """Import a build script by path — it is a build tool, not a package."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    return _load_module("bundle_audit", SCRIPTS / "bundle_audit.py")


@pytest.fixture(scope="module")
def build_installers() -> ModuleType:
    return _load_module("build_installers", SCRIPTS / "build_installers.py")


@pytest.fixture(scope="module")
def build_windows() -> ModuleType:
    return _load_module("build_windows", SCRIPTS / "build_windows.py")


# --------------------------------------------------------------------------
# Synthetic binaries
# --------------------------------------------------------------------------
# ``file(1)`` is what the audit uses, so the fixtures have to be files that
# ``file`` classifies correctly.  Real PE and ELF files are large and not
# available on every machine, so minimal headers are generated instead.


def _elf(bits: int) -> bytes:
    """A minimal ELF header that ``file`` reports as 32- or 64-bit x86."""
    header = bytearray(64)
    header[0:4] = b"\x7fELF"
    header[4] = 2 if bits == 64 else 1  # EI_CLASS
    header[5] = 1  # EI_DATA: little endian
    header[6] = 1  # EI_VERSION
    struct.pack_into("<H", header, 16, 3)  # e_type: ET_DYN
    struct.pack_into("<H", header, 18, 62 if bits == 64 else 3)  # e_machine
    return bytes(header)


def _pe(machine: int, bits: int) -> bytes:
    """A minimal PE header that ``file`` reports as PE32 or PE32+."""
    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)  # e_lfanew

    optional_size = 224 if bits == 32 else 240
    # Machine, sections, timestamp, symbol table, symbols, optional size,
    # characteristics (IMAGE_FILE_EXECUTABLE | IMAGE_FILE_DLL).
    coff = struct.pack(
        "<HHIIIHH", machine, 1, 0, 0, 0, optional_size, 0x2000 | 0x0002
    )

    optional = bytearray(optional_size)
    struct.pack_into("<H", optional, 0, 0x10B if bits == 32 else 0x20B)
    struct.pack_into("<H", optional, 68, 3)  # subsystem: console

    return bytes(dos) + b"PE\0\0" + coff + bytes(optional)


def _macho(cpu: int, bits: int = 64) -> bytes:
    """A minimal Mach-O header that ``file`` reports as 64-bit x86_64/arm64.

    ``file`` reads the magic and the CPU type out of the header; that is
    enough for it to classify the file, and the audit never loads it.
    """
    header = bytearray(32)
    header[0:4] = b"\xcf\xfa\xed\xfe"  # MH_MAGIC_64 (little endian)
    struct.pack_into("<I", header, 4, cpu)  # cputype
    struct.pack_into("<I", header, 8, bits)  # cpusubtype
    struct.pack_into("<I", header, 12, 2)  # MH_EXECUTE
    return bytes(header)


MACHO_X86_64 = _macho(0x01000007)
MACHO_ARM64 = _macho(0x0100000C)
MACHO_I386 = _macho(7, bits=32)

ELF64 = _elf(64)
ELF32 = _elf(32)
PE64 = _pe(0x8664, 64)
PE32 = _pe(0x014C, 32)


def _write(root: Path, rel: str, data: bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    # An extension-less file in a real bundle is an executable and carries
    # the executable bit; the audit's pre-filter relies on that.
    if not path.suffix:
        path.chmod(0o755)
    return path


# --------------------------------------------------------------------------
# bundle_audit
# --------------------------------------------------------------------------


def test_a_pe_file_in_a_linux_bundle_is_reported(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dll", PE64)

    found = audit.find_foreign_platform_binaries(root, "linux")

    assert [rel for rel, _ in found] == ["_internal/thing.dll"]


def test_an_elf_file_in_a_windows_bundle_is_reported(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.so", ELF64)

    found = audit.find_foreign_platform_binaries(root, "windows")

    assert [rel for rel, _ in found] == ["_internal/thing.so"]


def test_a_native_binary_of_the_right_platform_is_not_reported(
    audit: ModuleType, tmp_path: Path
):
    linux = tmp_path / "linux"
    _write(linux, "_internal/thing.so", ELF64)

    windows = tmp_path / "windows"
    _write(windows, "vydrill.exe", PE64)

    assert audit.find_foreign_platform_binaries(linux, "linux") == []
    assert audit.find_foreign_platform_binaries(windows, "windows") == []


def test_a_known_good_extern_binary_can_be_allowed(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "webview2/x86/dual_engine_adapter_x64.dll", PE64)

    found = audit.find_foreign_platform_binaries(
        root, "windows", allow=("webview2/x86/dual_engine_adapter_x64.dll",)
    )

    assert found == []


def test_a_64bit_binary_is_reported_in_an_i386_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.so", ELF64)
    _write(root, "_internal/other.so", ELF32)

    found = audit.find_foreign_architecture_binaries(root, "i386")

    assert [rel for rel, _ in found] == ["_internal/thing.so"]


def test_an_amd64_bundle_has_no_foreign_architecture(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.so", ELF64)

    assert audit.find_foreign_architecture_binaries(root, "amd64") == []


def test_the_purity_gate_rejects_a_defective_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dll", PE64)

    with pytest.raises(SystemExit) as excinfo:
        audit.assert_platform_purity(root, "linux")

    assert "_internal/thing.dll" in str(excinfo.value)


def test_the_purity_gate_accepts_a_clean_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.so", ELF32)
    _write(root, "vydrill", ELF32)

    audit.assert_platform_purity(root, "linux", arch="i386")


# --------------------------------------------------------------------------
# macOS: Mach-O binaries
# --------------------------------------------------------------------------


def test_a_macho_binary_is_reported_in_a_linux_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dylib", MACHO_X86_64)

    found = audit.find_foreign_platform_binaries(root, "linux")

    assert [rel for rel, _ in found] == ["_internal/thing.dylib"]


def test_a_macho_binary_is_reported_in_a_windows_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dylib", MACHO_X86_64)

    found = audit.find_foreign_platform_binaries(root, "windows")

    assert [rel for rel, _ in found] == ["_internal/thing.dylib"]


def test_a_pe_binary_is_reported_in_a_macos_bundle(audit: ModuleType, tmp_path: Path):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dll", PE64)

    found = audit.find_foreign_platform_binaries(root, "macos")

    assert [rel for rel, _ in found] == ["_internal/thing.dll"]


def test_a_macho_binary_of_the_wrong_cpu_type_is_reported(
    audit: ModuleType, tmp_path: Path
):
    root = tmp_path / "bundle"
    _write(root, "Contents/MacOS/vydrill", MACHO_X86_64)

    found = audit.find_foreign_architecture_binaries(root, "arm64")

    assert [rel for rel, _ in found] == ["Contents/MacOS/vydrill"]


def test_a_macho_binary_of_the_right_cpu_type_is_not_reported(
    audit: ModuleType, tmp_path: Path
):
    root = tmp_path / "bundle"
    _write(root, "Contents/MacOS/vydrill", MACHO_ARM64)

    assert audit.find_foreign_architecture_binaries(root, "arm64") == []
    assert audit.find_foreign_architecture_binaries(root, "amd64") != []


def test_the_macho_architectures_are_read_from_the_header(
    audit: ModuleType, tmp_path: Path
):
    path = tmp_path / "thing"
    path.write_bytes(MACHO_ARM64)

    assert audit.macho_architectures(path) == {"arm64"}
    assert audit.is_macho_binary(path) is True


def test_the_macos_purity_gate_rejects_a_defective_bundle(
    audit: ModuleType, tmp_path: Path
):
    root = tmp_path / "bundle"
    _write(root, "_internal/thing.dll", PE64)

    with pytest.raises(SystemExit) as excinfo:
        audit.assert_platform_purity(root, "macos", arch="arm64")

    assert "_internal/thing.dll" in str(excinfo.value)


def test_the_macos_purity_gate_accepts_a_clean_bundle(
    audit: ModuleType, tmp_path: Path
):
    root = tmp_path / "bundle"
    _write(root, "Contents/MacOS/vydrill", MACHO_ARM64)
    _write(root, "Contents/MacOS/jsruntime/qjs", MACHO_ARM64)

    audit.assert_platform_purity(root, "macos", arch="arm64")


# --------------------------------------------------------------------------
# The Linux prune
# --------------------------------------------------------------------------


def test_the_linux_prune_removes_the_windows_webview_payload(
    build_installers: ModuleType, tmp_path: Path
):
    internal = tmp_path / "_internal"
    _write(internal, "webview/lib/Microsoft.Web.WebView2.Core.dll", PE32)
    _write(internal, "webview/lib/WebBrowserInterop.x64.dll", PE32)
    _write(internal, "webview/lib/pywebview-android.jar", b"PK\x03\x04")
    _write(internal, "webview/lib/runtimes/win-x64/native/WebView2Loader.dll", PE64)
    _write(internal, "webview/lib/runtimes/win-x86/native/WebView2Loader.dll", PE32)
    _write(internal, "webview/lib/runtimes/win-arm64/native/WebView2Loader.dll", PE64)

    build_installers._prune_windows_only_webview_libs(internal)

    assert not (internal / "webview" / "lib").exists()


def test_the_linux_prune_keeps_the_javascript_assets(
    build_installers: ModuleType, tmp_path: Path
):
    internal = tmp_path / "_internal"
    _write(internal, "webview/lib/runtimes/win-x64/native/WebView2Loader.dll", PE64)
    _write(internal, "webview/js/lib/polyfill.js", b"// polyfill\n")
    _write(internal, "webview/js/api.js", b"// api\n")

    build_installers._prune_windows_only_webview_libs(internal)

    assert (internal / "webview" / "js" / "lib" / "polyfill.js").is_file()
    assert (internal / "webview" / "js" / "api.js").is_file()


def test_the_linux_prune_is_a_noop_without_the_folder(
    build_installers: ModuleType, tmp_path: Path
):
    internal = tmp_path / "_internal"
    internal.mkdir()

    build_installers._prune_windows_only_webview_libs(internal)

    assert internal.is_dir()


def test_the_linux_bundle_passes_the_purity_gate_after_the_prune(
    build_installers: ModuleType, audit: ModuleType, tmp_path: Path
):
    internal = tmp_path / "_internal"
    _write(internal, "webview/lib/runtimes/win-x64/native/WebView2Loader.dll", PE64)
    _write(internal, "webview/lib/runtimes/win-arm64/native/WebView2Loader.dll", PE64)
    _write(internal, "webview/js/lib/polyfill.js", b"// polyfill\n")
    _write(internal, "libthing.so", ELF32)
    _write(tmp_path, "vydrill", ELF32)

    build_installers._prune_windows_only_webview_libs(internal)

    audit.assert_platform_purity(tmp_path, "linux", arch="i386")


# --------------------------------------------------------------------------
# The Windows prune
# --------------------------------------------------------------------------


def _make_windows_bundle(root: Path) -> None:
    _write(root, "_internal/webview/lib/runtimes/win-x64/native/WebView2Loader.dll", PE64)
    _write(root, "_internal/webview/lib/runtimes/win-x86/native/WebView2Loader.dll", PE32)
    _write(root, "_internal/webview/lib/runtimes/win-arm64/native/WebView2Loader.dll", PE64)
    _write(root, "_internal/webview/lib/Microsoft.Web.WebView2.Core.dll", PE32)
    _write(root, "_internal/clr_loader/ffi/dlls/amd64/ClrLoader.dll", PE64)
    _write(root, "_internal/clr_loader/ffi/dlls/x86/ClrLoader.dll", PE32)
    _write(root, "_internal/some_file.bak", b"backup\n")


def test_the_i386_bundle_drops_the_amd64_clr_loader(
    build_windows: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)

    build_windows._prune_bundle(tmp_path, "i386")

    dlls = tmp_path / "_internal" / "clr_loader" / "ffi" / "dlls"
    assert not (dlls / "amd64").exists()
    assert (dlls / "x86" / "ClrLoader.dll").is_file()


def test_the_amd64_bundle_drops_the_x86_clr_loader(
    build_windows: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)

    build_windows._prune_bundle(tmp_path, "amd64")

    dlls = tmp_path / "_internal" / "clr_loader" / "ffi" / "dlls"
    assert not (dlls / "x86").exists()
    assert (dlls / "amd64" / "ClrLoader.dll").is_file()


def test_the_prune_keeps_the_loader_of_the_bundle_own_architecture(
    build_windows: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)

    build_windows._prune_bundle(tmp_path, "i386")

    runtimes = tmp_path / "_internal" / "webview" / "lib" / "runtimes"
    assert [p.name for p in sorted(runtimes.iterdir())] == ["win-x86"]
    assert (runtimes / "win-x86" / "native" / "WebView2Loader.dll").is_file()


def test_the_prune_keeps_the_webview2_managed_assemblies(
    build_windows: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)

    build_windows._prune_bundle(tmp_path, "i386")

    assert (
        tmp_path
        / "_internal"
        / "webview"
        / "lib"
        / "Microsoft.Web.WebView2.Core.dll"
    ).is_file()


def test_the_prune_removes_the_build_backups(
    build_windows: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)

    build_windows._prune_bundle(tmp_path, "i386")

    assert not list(tmp_path.rglob("*.bak"))


def test_the_i386_bundle_passes_the_purity_gate_after_the_prune(
    build_windows: ModuleType, audit: ModuleType, tmp_path: Path
):
    _make_windows_bundle(tmp_path)
    _write(tmp_path, "vydrill.exe", PE32)

    build_windows._prune_bundle(tmp_path, "i386")

    audit.assert_platform_purity(
        tmp_path,
        "windows",
        arch="i386",
        allow=("webview2/x86/dual_engine_adapter_x64.dll",),
    )
