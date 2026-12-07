"""The macOS build script has to speak PyInstaller's language.

Two bugs hid in here for a long time, because the script can only run on a
macOS host and the test suite runs on Linux:

* The architecture was handed to PyInstaller as ``amd64``.  PyInstaller
  accepts only ``x86_64``, ``arm64`` and ``universal2`` and aborts the
  whole build with ``Unsupported target arch: amd64`` — the macOS artefacts
  could never have been produced.
* The JavaScript runtime was staged under the *FFmpeg* platform key, so
  the Apple Silicon build looked for its runtime in
  ``darwin_arm64-arm64/`` instead of the cached ``darwin-arm64/`` and
  silently re-downloaded it.

The bundle name was also inconsistent: the ``.app`` was called
``vydrill.app`` while every other product is called "VyDrill".
"""

from __future__ import annotations

import importlib.util
import struct
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _as_posix(p: str) -> str:
    """Normalise a filesystem path to POSIX separators for cross-platform assertions."""
    return Path(p).as_posix()


def _symlink_or_skip(link: Path, target: Path) -> None:
    """Create a symlink, or skip the test when the platform refuses.

    Windows only lets a process that is not elevated create a symlink when
    the machine is in Developer Mode, so the test is skipped there rather
    than failed — the layout it checks is a macOS one anyway.

    Some Windows environments answer with a directory junction instead of a
    real symlink.  A junction is followed by the file system but is not
    reported as a link, so the assertions that describe the link itself
    would not hold, and the test is skipped as well.
    """
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"symlinks are not available on this machine: {error}")
    if not link.is_symlink():
        pytest.skip("this platform creates junctions rather than symlinks")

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
def macos() -> ModuleType:
    return _load_module("build_macos", SCRIPTS / "build_macos.py")


@pytest.fixture(scope="module")
def bundle_audit() -> ModuleType:
    return _load_module("bundle_audit", SCRIPTS / "bundle_audit.py")


@pytest.fixture(scope="module")
def js_runtime() -> ModuleType:
    return _load_module("js_runtime_bundle", SCRIPTS / "js_runtime_bundle.py")


def _windows_dll(machine: int = 0x8664) -> bytes:
    """A minimal PE file — enough for ``file(1)`` to call it a DLL."""
    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)
    coff = struct.pack("<HHIIIHH", machine, 0, 0, 0, 0, 0xF0, 0x2102)
    if machine == 0x8664:
        optional = bytearray(0xF0)
        struct.pack_into("<H", optional, 0, 0x20B)
        struct.pack_into("<Q", optional, 24, 0x10000000)
    else:
        optional = bytearray(0xE0)
        struct.pack_into("<H", optional, 0, 0x10B)
        struct.pack_into("<I", optional, 28, 0x10000000)
    return bytes(dos) + b"PE\x00\x00" + coff + bytes(optional)


# --------------------------------------------------------------------------
# The architecture spelling PyInstaller expects
# --------------------------------------------------------------------------


def test_pyinstaller_rejects_the_amd64_spelling(macos: ModuleType):
    """The translation exists because PyInstaller really does reject it."""
    pyinstaller = REPO_ROOT / "build-venv" / "lib"
    accepted = None
    for candidate in pyinstaller.glob("python*/site-packages/PyInstaller/building/api.py"):
        accepted = candidate
        break
    if accepted is None:
        pytest.skip("PyInstaller is not installed in this checkout")

    source = accepted.read_text(encoding="utf-8")
    assert "'x86_64', 'arm64', 'universal2'" in source


def test_amd64_is_translated_to_x86_64(macos: ModuleType):
    assert macos._pyinstaller_target_arch("amd64") == "x86_64"


def test_arm64_is_passed_through(macos: ModuleType):
    assert macos._pyinstaller_target_arch("arm64") == "arm64"


def test_every_supported_architecture_is_translated(macos: ModuleType):
    """The CLI only offers amd64 and arm64; both have to be covered."""
    for arch in ("amd64", "arm64"):
        translated = macos._pyinstaller_target_arch(arch)
        assert translated in {"x86_64", "arm64"}


# --------------------------------------------------------------------------
# The JavaScript runtime cache
# --------------------------------------------------------------------------


def test_both_macos_architectures_use_the_darwin_platform_key(macos: ModuleType):
    assert macos._js_platform_key("amd64") == "darwin"
    assert macos._js_platform_key("arm64") == "darwin"


def test_the_macos_runtime_cache_keys_match_the_cached_folders(
    macos: ModuleType, js_runtime: ModuleType
):
    expected = {"amd64": "darwin-amd64", "arm64": "darwin-arm64"}
    for arch, folder in expected.items():
        key = js_runtime.cache_key(macos._js_platform_key(arch), arch)
        assert key == folder


def test_the_macos_runtime_cache_is_populated(
    macos: ModuleType, js_runtime: ModuleType
):
    """The runtime for both macOS architectures is already downloaded.

    The cache is a build-time download and is therefore not part of the
    repository. The test only asserts the files when the cache has actually
    been populated in this checkout; what it always checks is that the
    builder looks in exactly the place the cache is written to.
    """
    cache = REPO_ROOT / "build" / "runtime-cache" / "js"
    for arch in ("amd64", "arm64"):
        platform_key = macos._js_platform_key(arch)
        asset = js_runtime.asset_name(platform_key, arch)
        assert asset is not None, f"no published runtime for {platform_key}/{arch}"
        path = cache / js_runtime.cache_key(platform_key, arch) / asset
        if cache.is_dir():
            assert path.is_file(), f"missing runtime: {path}"


def test_the_ffmpeg_key_is_not_used_for_the_javascript_runtime(macos: ModuleType):
    """The two platforms have different vocabularies; mixing them breaks."""
    assert macos._ffmpeg_platform_key("arm64") == "darwin_arm64"
    assert macos._js_platform_key("arm64") == "darwin"


# --------------------------------------------------------------------------
# The bundle layout
# --------------------------------------------------------------------------


def _render_spec(macos: ModuleType, **overrides) -> str:
    kwargs = {
        "entry_point": "entry.py",
        "pathex": ["/repo"],
        "binaries": [],
        "datas": [],
        "hiddenimports": [],
        "excludes": [],
        "app_name": "vydrill",
        "bundle_name": macos.APP_NAME,
        "bundle_identifier": macos.BUNDLE_IDENTIFIER,
        "version": "1.0.0",
        "target_arch": "'arm64'",
        "codesign_identity": "None",
        "entitlements_file": "None",
        "icon": "'icon.icns'",
        "runtime_hooks": [],
    }
    kwargs.update(overrides)
    return macos.MACOS_SPEC.format(**kwargs)


def test_the_bundle_is_called_vydrill_and_the_executable_vydrill(macos: ModuleType):
    spec = _render_spec(macos)

    assert "name='VyDrill.app'" in spec
    assert "'CFBundleExecutable': 'vydrill'" in spec
    assert "'CFBundleName': 'VyDrill'" in spec
    assert "'CFBundleDisplayName': 'VyDrill'" in spec


def test_the_spec_does_not_carry_a_lower_case_app_bundle(macos: ModuleType):
    spec = _render_spec(macos)

    assert "name='vydrill.app'" not in spec


def test_the_spec_renders_with_the_translated_architecture(macos: ModuleType):
    spec = _render_spec(macos, target_arch="'x86_64'")

    assert "target_arch='x86_64'" in spec
    assert "target_arch='amd64'" not in spec


# --------------------------------------------------------------------------
# The bundled FFmpeg has to match the target CPU
# --------------------------------------------------------------------------


def _macho(cpu: int) -> bytes:
    header = bytearray(32)
    header[0:4] = b"\xcf\xfa\xed\xfe"
    header[4:8] = cpu.to_bytes(4, "little")
    return bytes(header)


def test_the_cached_ffmpeg_matches_its_folder(macos: ModuleType):
    """The cache holds the x86_64 build in ``darwin`` and arm64 in ``darwin_arm64``."""
    cache = REPO_ROOT / "build" / "runtime-cache"
    expected = {"darwin": "x86_64", "darwin_arm64": "arm64"}
    for folder, wanted in expected.items():
        ffmpeg = cache / folder / "ffmpeg"
        if not ffmpeg.is_file():
            pytest.skip(f"the macOS FFmpeg cache is not present: {folder}")
        assert macos._macho_cpu_type(ffmpeg) == wanted


def test_a_wrong_ffmpeg_is_rejected(macos: ModuleType, tmp_path: Path):
    """An Intel FFmpeg cannot run on Apple Silicon."""
    (tmp_path / "ffmpeg").write_bytes(_macho(0x01000007))
    (tmp_path / "ffprobe").write_bytes(_macho(0x01000007))

    assert macos._ffmpeg_matches_target(tmp_path, "arm64") is False
    assert macos._ffmpeg_matches_target(tmp_path, "amd64") is True


def test_the_source_directory_is_architecture_checked(
    macos: ModuleType, tmp_path: Path, monkeypatch
):
    """An Intel Mac building the arm64 bundle must not hand over x86_64."""
    (tmp_path / "ffmpeg").write_bytes(_macho(0x01000007))
    (tmp_path / "ffprobe").write_bytes(_macho(0x01000007))

    monkeypatch.setenv("VYDRILL_FFMPEG_DIR", str(tmp_path))
    monkeypatch.setattr(
        macos,
        "REPO_ROOT",
        tmp_path / "repo",
        raising=False,
    )

    source = macos._get_ffmpeg_source_dir("darwin_arm64", "arm64")
    assert source is None


def test_the_source_directory_is_used_when_it_matches(
    macos: ModuleType, tmp_path: Path, monkeypatch
):
    (tmp_path / "ffmpeg").write_bytes(_macho(0x0100000C))
    (tmp_path / "ffprobe").write_bytes(_macho(0x0100000C))

    monkeypatch.setenv("VYDRILL_FFMPEG_DIR", str(tmp_path))
    monkeypatch.setattr(
        macos,
        "REPO_ROOT",
        tmp_path / "repo",
        raising=False,
    )

    source = macos._get_ffmpeg_source_dir("darwin_arm64", "arm64")
    assert source == tmp_path


# --------------------------------------------------------------------------
# The Windows-only pywebview payload has to go
# --------------------------------------------------------------------------


def _fake_bundle(tmp_path: Path) -> Path:
    """A bundle that carries the Windows pywebview payload."""
    app = tmp_path / "VyDrill.app"
    lib = app / "Contents" / "Resources" / "webview" / "lib"
    native = lib / "runtimes" / "win-x64" / "native"
    native.mkdir(parents=True)
    (native / "WebView2Loader.dll").write_bytes(_windows_dll())
    (lib / "Microsoft.Web.WebView2.Core.dll").write_bytes(_windows_dll())
    (lib / "pywebview-android.jar").write_bytes(b"PK\x03\x04" + b"\x00" * 60)

    js = app / "Contents" / "Resources" / "webview" / "js"
    js.mkdir(parents=True)
    (js / "api.js").write_text("// polyfill", encoding="utf-8")
    return app


def test_the_windows_pywebview_payload_is_removed(macos: ModuleType, tmp_path: Path):
    """The WebView2 assemblies cannot be loaded on macOS."""
    app = _fake_bundle(tmp_path)

    macos._prune_windows_only_webview_libs(app)

    lib = app / "Contents" / "Resources" / "webview" / "lib"
    assert not lib.exists()


def test_the_webview_polyfills_stay(macos: ModuleType, tmp_path: Path):
    """``webview/js`` holds the polyfills the Cocoa backend loads."""
    app = _fake_bundle(tmp_path)

    macos._prune_windows_only_webview_libs(app)

    js = app / "Contents" / "Resources" / "webview" / "js"
    assert (js / "api.js").is_file()


def test_the_prune_makes_the_bundle_platform_pure(
    macos: ModuleType, bundle_audit: ModuleType, tmp_path: Path
):
    """Without the prune the macOS purity gate would fail the build."""
    app = _fake_bundle(tmp_path)

    with pytest.raises(SystemExit):
        bundle_audit.assert_platform_purity(app, "macos", arch="arm64")

    macos._prune_windows_only_webview_libs(app)

    bundle_audit.assert_platform_purity(app, "macos", arch="arm64")


def test_the_prune_is_harmless_without_the_payload(macos: ModuleType, tmp_path: Path):
    app = tmp_path / "VyDrill.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)

    macos._prune_windows_only_webview_libs(app)  # must not raise


def test_the_prune_removes_the_cross_linked_symlink(macos: ModuleType, tmp_path: Path):
    """PyInstaller cross-links the folders; a dangling link must not remain."""
    app = tmp_path / "VyDrill.app"
    resources = app / "Contents" / "Resources" / "webview"
    frameworks = app / "Contents" / "Frameworks" / "webview"
    resources.mkdir(parents=True)
    frameworks.mkdir(parents=True)

    lib = resources / "lib"
    lib.mkdir()
    (lib / "WebView2Loader.dll").write_bytes(_windows_dll())
    _symlink_or_skip(frameworks / "lib", lib)

    macos._prune_windows_only_webview_libs(app)

    assert not lib.exists()
    # The link is gone as well — a dangling symlink would still be part of
    # the signed bundle.
    assert not (frameworks / "lib").is_symlink()
    assert not (frameworks / "lib").exists()


def test_the_prune_handles_the_whole_folder_cross_link(
    macos: ModuleType, tmp_path: Path
):
    """PyInstaller cross-links the whole ``webview`` folder.

    That is the layout the real bundle has: ``Contents/Frameworks/webview``
    is a symlink to ``Contents/Resources/webview``.  The payload has to be
    removed from the real folder, and the symlink has to stay valid.
    """
    app = tmp_path / "VyDrill.app"
    resources = app / "Contents" / "Resources" / "webview"
    frameworks = app / "Contents" / "Frameworks"
    resources.mkdir(parents=True)
    frameworks.mkdir(parents=True)

    lib = resources / "lib"
    lib.mkdir()
    (lib / "WebView2Loader.dll").write_bytes(_windows_dll())
    js = resources / "js"
    js.mkdir()
    (js / "api.js").write_text("// polyfill", encoding="utf-8")

    _symlink_or_skip(frameworks / "webview", resources)

    macos._prune_windows_only_webview_libs(app)

    assert not lib.exists()
    # The cross-link itself is still there and still resolves.
    link = frameworks / "webview"
    assert link.is_symlink()
    assert (link / "js" / "api.js").is_file()
    assert not (link / "lib").exists()


# --------------------------------------------------------------------------
# The host has to match the target architecture
# --------------------------------------------------------------------------


def test_the_host_architecture_is_reported(macos: ModuleType):
    assert macos._host_python_arch() in ("amd64", "arm64")


def test_a_mismatched_host_stops_the_build(macos: ModuleType, monkeypatch):
    """An x86_64 interpreter cannot produce a loadable arm64 bundle."""
    monkeypatch.setattr(macos, "_host_python_arch", lambda: "amd64")

    with pytest.raises(SystemExit) as excinfo:
        macos._build_bundle("1.0.0", "arm64", None)

    message = str(excinfo.value)
    assert "arm64" in message
    assert "amd64" in message


def test_a_matching_host_is_accepted(macos: ModuleType, monkeypatch):
    """The guard must not block the normal case."""
    monkeypatch.setattr(macos, "_host_python_arch", lambda: "arm64")
    monkeypatch.setattr(macos, "_prepare_icon", lambda: None)
    monkeypatch.setattr(macos, "_collect_datas_and_binaries", lambda _arch: ([], []))
    monkeypatch.setattr(macos.js_runtime_bundle, "assert_challenge_solver", lambda: None)

    calls: list[list[str]] = []

    def fake_run(command, check=True, env=None, capture=False):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)

    # PyInstaller is not really run here: the fake _run does nothing, so the
    # expected bundle never appears and the build stops *after* the guard.
    with pytest.raises(SystemExit) as excinfo:
        macos._build_bundle("1.0.0", "arm64", None)

    assert "cannot build the macOS" not in str(excinfo.value)
    assert any("PyInstaller" in call for call in calls)


def test_the_target_architecture_spelling(macos: ModuleType):
    assert macos._target_arch_machine("amd64") == "x86_64"
    assert macos._target_arch_machine("arm64") == "arm64"


# --------------------------------------------------------------------------
# Code signing
# --------------------------------------------------------------------------


def test_a_macho_binary_is_recognised(macos: ModuleType, tmp_path: Path):
    binary = tmp_path / "thing"
    binary.write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)

    assert macos._is_macho(binary) is True


def _fat_macho(*cpus: int) -> bytes:
    """A universal binary header carrying one slice per CPU type."""
    header = bytearray(8 + 20 * len(cpus))
    header[0:4] = b"\xca\xfe\xba\xbe"
    header[4:8] = len(cpus).to_bytes(4, "big")
    for index, cpu in enumerate(cpus):
        offset = 8 + 20 * index
        header[offset : offset + 4] = cpu.to_bytes(4, "big")
    return bytes(header)


def test_a_universal_binary_is_recognised(macos: ModuleType, tmp_path: Path):
    """``codesign`` signs every slice of a universal binary.

    Leaving it out of the signing pass would leave an unsigned executable
    in the bundle — a reason for the notary service to reject it.
    """
    binary = tmp_path / "fat"
    binary.write_bytes(_fat_macho(0x01000007, 0x0100000C))

    assert macos._is_macho(binary) is True


def test_a_universal_binary_carries_both_architectures(
    macos: ModuleType, tmp_path: Path
):
    binary = tmp_path / "fat"
    binary.write_bytes(_fat_macho(0x01000007, 0x0100000C))

    assert macos._macho_architectures(binary) == {"x86_64", "arm64"}
    # There is no single CPU type for a universal binary.
    assert macos._macho_cpu_type(binary) is None


def test_a_universal_ffmpeg_runs_on_both_targets(
    macos: ModuleType, tmp_path: Path
):
    """A universal FFmpeg is not a defect for either architecture."""
    (tmp_path / "ffmpeg").write_bytes(_fat_macho(0x01000007, 0x0100000C))
    (tmp_path / "ffprobe").write_bytes(_fat_macho(0x01000007, 0x0100000C))

    assert macos._ffmpeg_matches_target(tmp_path, "arm64") is True
    assert macos._ffmpeg_matches_target(tmp_path, "amd64") is True


def test_a_universal_binary_without_the_target_is_rejected(
    macos: ModuleType, tmp_path: Path
):
    (tmp_path / "ffmpeg").write_bytes(_fat_macho(0x01000007, 0x00000007))
    (tmp_path / "ffprobe").write_bytes(_fat_macho(0x01000007, 0x00000007))

    assert macos._ffmpeg_matches_target(tmp_path, "arm64") is False


def test_an_elf_binary_is_not_a_macho_binary(macos: ModuleType, tmp_path: Path):
    binary = tmp_path / "elf"
    binary.write_bytes(b"\x7fELF" + b"\x00" * 60)

    assert macos._is_macho(binary) is False


# --------------------------------------------------------------------------
# The signing order
# --------------------------------------------------------------------------


def _sign_calls(macos: ModuleType, monkeypatch, tmp_path: Path) -> list[list[str]]:
    """Run ``_sign_app`` against a bundle and return the codesign calls."""
    calls: list[list[str]] = []

    def fake_run(command, check=True, env=None, capture=False):
        calls.append(list(command))
        if command[:2] == ["codesign", "--display"]:
            # A real ``codesign --display --entitlements -`` prints the
            # entitlements it found, so the fake prints the ones the build
            # asked for.
            return subprocess.CompletedProcess(
                command,
                0,
                macos.ENTITLEMENTS.replace(
                    '<?xml version="1.0" encoding="UTF-8"?>', ""
                ),
                "",
            )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)

    app = tmp_path / "VyDrill.app"
    macos_dir = app / "Contents" / "MacOS"
    resources = app / "Contents" / "Resources"
    macos_dir.mkdir(parents=True)
    resources.mkdir(parents=True)

    (macos_dir / "vydrill").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)
    (macos_dir / "jsruntime").mkdir()
    (macos_dir / "jsruntime" / "qjs").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)
    (resources / "ffmpeg").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)

    entitlements = tmp_path / "vydrill.entitlements"
    entitlements.write_text(macos.ENTITLEMENTS, encoding="utf-8")

    macos._sign_app(app, "Developer ID Application: Test (TEAM)", entitlements)
    return calls


def test_every_nested_binary_is_signed(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """The binaries outside ``Contents/MacOS`` are signed as well."""
    calls = _sign_calls(macos, monkeypatch, tmp_path)

    signed = {_as_posix(call[-1]) for call in calls if call[0] == "codesign"}
    assert any(path.endswith("jsruntime/qjs") for path in signed)
    assert any(path.endswith("Resources/ffmpeg") for path in signed)
    assert any(path.endswith("MacOS/vydrill") for path in signed)


def test_a_universal_binary_is_signed(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """``codesign`` signs every slice of a universal binary.

    A wheel that ships a universal2 ``.dylib`` would otherwise leave an
    unsigned executable in the bundle, and the notary service rejects it.
    """
    calls: list[list[str]] = []

    def fake_run(command, check=True, env=None, capture=False):
        calls.append(list(command))
        if command[:2] == ["codesign", "--display"]:
            return subprocess.CompletedProcess(
                command,
                0,
                macos.ENTITLEMENTS.replace(
                    '<?xml version="1.0" encoding="UTF-8"?>', ""
                ),
                "",
            )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)

    app = tmp_path / "VyDrill.app"
    macos_dir = app / "Contents" / "MacOS"
    resources = app / "Contents" / "Resources"
    macos_dir.mkdir(parents=True)
    resources.mkdir(parents=True)

    (macos_dir / "vydrill").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)
    (resources / "universal.dylib").write_bytes(
        _fat_macho(0x01000007, 0x0100000C)
    )

    entitlements = tmp_path / "vydrill.entitlements"
    entitlements.write_text(macos.ENTITLEMENTS, encoding="utf-8")

    macos._sign_app(app, "Developer ID Application: Test (TEAM)", entitlements)

    signed = {_as_posix(call[-1]) for call in calls if call[0] == "codesign"}
    assert any(path.endswith("Resources/universal.dylib") for path in signed)


def test_the_outer_bundle_is_not_signed_with_deep(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """``--deep`` would re-sign the nested code and drop its entitlements."""
    calls = _sign_calls(macos, monkeypatch, tmp_path)

    outer = [
        call
        for call in calls
        if call[0] == "codesign"
        and call[1] != "--verify"
        and call[-1].endswith("VyDrill.app")
    ]
    assert len(outer) == 1
    assert "--deep" not in outer[0]
    assert "--options" in outer[0]
    assert "runtime" in outer[0]


def test_the_verification_still_uses_deep(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """The deep *verification* is what notices an unsigned nested binary."""
    calls = _sign_calls(macos, monkeypatch, tmp_path)

    verified = [
        call
        for call in calls
        if call[:2] == ["codesign", "--verify"]
    ]
    assert len(verified) == 1
    assert "--deep" in verified[0]
    assert "--strict" in verified[0]


def test_a_missing_entitlement_stops_the_build(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """A bundle without the JIT entitlement dies at startup, so the build stops."""

    def fake_run(command, check=True, env=None, capture=False):
        if command[:2] == ["codesign", "--display"]:
            return subprocess.CompletedProcess(command, 0, "<plist></plist>", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)

    app = tmp_path / "VyDrill.app"
    macos_dir = app / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True)
    (macos_dir / "vydrill").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 28)

    entitlements = tmp_path / "vydrill.entitlements"
    entitlements.write_text(macos.ENTITLEMENTS, encoding="utf-8")

    with pytest.raises(SystemExit):
        macos._sign_app(app, "Developer ID Application: Test (TEAM)", entitlements)


# --------------------------------------------------------------------------
# Notarization
# --------------------------------------------------------------------------


def _record_calls(macos: ModuleType, monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(command, check=True, env=None, capture=False):
        calls.append(list(command))
        if command[:3] == ["xcrun", "notarytool", "submit"]:
            return subprocess.CompletedProcess(command, 0, "  status: Accepted\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)
    return calls


def test_the_app_is_submitted_to_notarytool_as_a_zip(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    calls = _record_calls(macos, monkeypatch)
    app = tmp_path / "VyDrill.app"
    app.mkdir()

    macos._notarize(app, "profile", None, None, None)

    assert any(call[:3] == ["xcrun", "notarytool", "submit"] for call in calls)
    submitted = next(call for call in calls if call[:3] == ["xcrun", "notarytool", "submit"])
    assert submitted[3].endswith(".zip")
    assert any(call[0] == "ditto" for call in calls)


def test_the_disk_image_is_submitted_to_notarytool_as_it_is(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """A ``.dmg`` is a valid notarization container; zipping it is wrong."""
    calls = _record_calls(macos, monkeypatch)
    dmg = tmp_path / "vydrill-1.0.0-macos-arm64.dmg"
    dmg.write_bytes(b"koly")

    macos._notarize(dmg, "profile", None, None, None)

    submitted = next(call for call in calls if call[:3] == ["xcrun", "notarytool", "submit"])
    assert submitted[3].endswith(".dmg")
    assert not any(call[0] == "ditto" for call in calls)


def test_the_ticket_is_stapled_onto_the_artefact(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    calls = _record_calls(macos, monkeypatch)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    macos._notarize(dmg, "profile", None, None, None)

    stapled = [call for call in calls if call[:3] == ["xcrun", "stapler", "staple"]]
    assert len(stapled) == 1
    assert stapled[0][3].endswith(".dmg")


def test_a_failed_notarization_stops_the_build(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    def fake_run(command, check=True, env=None, capture=False):
        if command[:3] == ["xcrun", "notarytool", "submit"]:
            return subprocess.CompletedProcess(command, 1, "", "rejected")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    with pytest.raises(SystemExit):
        macos._notarize(dmg, "profile", None, None, None)


def test_a_rejected_submission_stops_the_build(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """``notarytool`` can report a rejection with an exit code of zero."""

    def fake_run(command, check=True, env=None, capture=False):
        if command[:3] == ["xcrun", "notarytool", "submit"]:
            return subprocess.CompletedProcess(command, 0, "  status: Invalid\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    with pytest.raises(SystemExit):
        macos._notarize(dmg, "profile", None, None, None)


def test_an_inconclusive_submission_stops_the_build(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """Without an explicit "Accepted" the build stops rather than shipping."""

    def fake_run(command, check=True, env=None, capture=False):
        if command[:3] == ["xcrun", "notarytool", "submit"]:
            return subprocess.CompletedProcess(command, 0, "something else\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    with pytest.raises(SystemExit):
        macos._notarize(dmg, "profile", None, None, None)


def test_a_accepted_submission_continues(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    def fake_run(command, check=True, env=None, capture=False):
        if command[:3] == ["xcrun", "notarytool", "submit"]:
            return subprocess.CompletedProcess(command, 0, "  status: Accepted\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(macos, "_run", fake_run)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    # No exception: the ticket is stapled and the artefact is validated.
    macos._notarize(dmg, "profile", None, None, None)


def test_the_signature_is_verified_after_stapling(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """Stapling must not break the signature — and the build checks it."""
    calls = _record_calls(macos, monkeypatch)
    app = tmp_path / "VyDrill.app"
    app.mkdir()

    macos._notarize(app, "profile", None, None, None)

    verified = [
        call
        for call in calls
        if call[:2] == ["codesign", "--verify"] and call[-1].endswith(".app")
    ]
    assert len(verified) == 1
    assert "--deep" in verified[0]
    assert "--strict" in verified[0]


def test_a_disk_image_is_not_verified_as_an_app(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """``codesign --verify --deep`` is for app bundles, not for disk images."""
    calls = _record_calls(macos, monkeypatch)
    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    macos._notarize(dmg, "profile", None, None, None)

    assert not [call for call in calls if call[:2] == ["codesign", "--verify"]]


def test_the_disk_image_is_notarized_by_the_build(
    macos: ModuleType, monkeypatch, tmp_path: Path
):
    """The ``.dmg`` is what users download, so it needs a ticket of its own."""
    notarized: list[str] = []

    monkeypatch.setattr(macos, "_require_macos", lambda: None)
    monkeypatch.setattr(macos, "_read_version", lambda: "1.0.0")
    monkeypatch.setattr(macos, "_build_bundle", lambda *_a: tmp_path / "VyDrill.app")
    monkeypatch.setattr(macos, "_sign_app", lambda *_a: None)
    monkeypatch.setattr(macos, "_build_tar_xz", lambda *_a: tmp_path / "a.tar.xz")

    dmg = tmp_path / "thing.dmg"
    dmg.write_bytes(b"koly")

    def fake_build_dmg(version, target_arch, app, sign_identity):
        return dmg

    def fake_notarize(target, *a):
        notarized.append(target.name)

    monkeypatch.setattr(macos, "_build_dmg", fake_build_dmg)
    monkeypatch.setattr(macos, "_notarize", fake_notarize)

    macos.main(["--arch", "arm64"])

    assert "VyDrill.app" in notarized
    assert "thing.dmg" in notarized
