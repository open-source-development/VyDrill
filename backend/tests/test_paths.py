"""Tests for the application path resolution.

Path resolution decides where the database, the downloads, the logs and the
configuration live. Getting it wrong writes a user's media into the wrong
folder — or, worse, an automated run writes into the developer's real
profile — so the rules are pinned down here.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from vydrill_engine.platform import paths
from vydrill_engine.platform.paths import (
    CONFIG_ROOT_ENV,
    DATA_ROOT_ENV,
    default_download_dir,
    detect_arch,
    detect_platform,
    portable_mode,
    resolve_paths,
    target_triple,
)


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every override so each test starts from the defaults."""
    monkeypatch.delenv(DATA_ROOT_ENV, raising=False)
    monkeypatch.delenv(CONFIG_ROOT_ENV, raising=False)
    monkeypatch.delenv("VYDRILL_PORTABLE", raising=False)
    monkeypatch.delenv("P4A_BOOTSTRAP", raising=False)
    monkeypatch.delenv("ANDROID_APP_PATH", raising=False)
    monkeypatch.delenv("VYDRILL_DOWNLOAD_DIR", raising=False)


def test_explicit_arguments_win_over_everything(tmp_path: Path) -> None:
    """An explicit path is the strongest instruction."""
    env_data = tmp_path / "env-data"
    env_config = tmp_path / "env-config"
    os.environ[DATA_ROOT_ENV] = str(env_data)
    os.environ[CONFIG_ROOT_ENV] = str(env_config)

    paths = resolve_paths(data_root=tmp_path / "arg-data", config_root=tmp_path / "arg-config")

    assert paths.data_root == (tmp_path / "arg-data").resolve()
    assert paths.config_root == (tmp_path / "arg-config").resolve()


def test_environment_overrides_are_honoured(tmp_path: Path) -> None:
    """The environment overrides work on every operating system.

    The XDG variables exist only on Linux, so an automated run on Windows or
    macOS would otherwise write into the real user profile.
    """
    os.environ[DATA_ROOT_ENV] = str(tmp_path / "data")
    os.environ[CONFIG_ROOT_ENV] = str(tmp_path / "config")

    paths = resolve_paths()

    assert paths.data_root == (tmp_path / "data").resolve()
    assert paths.config_root == (tmp_path / "config").resolve()


def test_environment_override_beats_portable_mode(tmp_path: Path) -> None:
    """Portable mode is a default, not an override of an explicit request."""
    os.environ["VYDRILL_PORTABLE"] = "1"
    os.environ[DATA_ROOT_ENV] = str(tmp_path / "data")
    os.environ[CONFIG_ROOT_ENV] = str(tmp_path / "config")

    paths = resolve_paths()

    assert paths.data_root == (tmp_path / "data").resolve()
    assert paths.config_root == (tmp_path / "config").resolve()
    assert paths.portable is True


def test_portable_mode_uses_the_application_directory(tmp_path: Path, monkeypatch) -> None:
    """Without an override, portable mode keeps the data beside the app."""
    monkeypatch.chdir(tmp_path)
    os.environ["VYDRILL_PORTABLE"] = "1"

    paths = resolve_paths()

    assert paths.data_root == tmp_path.resolve()
    assert paths.config_root == tmp_path.resolve()
    assert paths.portable is True


def test_standard_mode_uses_an_absolute_path_outside_the_working_directory(
    tmp_path: Path, monkeypatch
) -> None:
    """The standard location is absolute, never relative to the app."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "home" / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home" / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home" / ".config"))

    paths = resolve_paths()

    assert paths.data_root.is_absolute()
    assert paths.config_root.is_absolute()
    assert paths.data_root != tmp_path.resolve()
    assert paths.portable is False


def test_derived_locations_live_below_the_data_root(tmp_path: Path) -> None:
    """Every managed file belongs to a managed directory."""
    paths = resolve_paths(data_root=tmp_path, config_root=tmp_path)

    assert paths.database == tmp_path.resolve() / "vydrill.db"
    assert paths.downloads == tmp_path.resolve() / "downloads"
    assert paths.logs == tmp_path.resolve() / "logs"
    assert paths.temp == tmp_path.resolve() / "tmp"
    assert paths.cache == tmp_path.resolve() / "cache"
    assert paths.thumbnails == tmp_path.resolve() / "cache" / "thumbnails"


def test_ensure_creates_every_managed_directory(tmp_path: Path) -> None:
    """`ensure` is idempotent and creates the whole tree."""
    paths = resolve_paths(data_root=tmp_path / "data", config_root=tmp_path / "config")

    paths.ensure()
    paths.ensure()  # calling it twice must not fail

    assert paths.downloads.is_dir()
    assert paths.logs.is_dir()
    assert paths.temp.is_dir()
    assert paths.cache.is_dir()
    assert paths.thumbnails.is_dir()


def test_portable_mode_reads_several_spellings() -> None:
    """The portable flag accepts the usual truthy spellings."""
    for value in ("1", "true", "TRUE", "yes"):
        os.environ["VYDRILL_PORTABLE"] = value
        assert portable_mode() is True

    for value in ("0", "false", "no", ""):
        os.environ["VYDRILL_PORTABLE"] = value
        assert portable_mode() is False


def test_platform_detection_is_coarse_and_stable() -> None:
    """The platform key is one of the supported operating-system families."""
    assert detect_platform() in {"windows", "macos", "linux", "android"}
    assert detect_arch() in {"x86_64", "i386", "arm64"} or detect_arch() != ""
    assert target_triple() == f"{detect_platform()}-{detect_arch()}"


def test_the_architecture_describes_the_process_not_the_kernel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 32-bit build on a 64-bit kernel must not claim to be 64-bit.

    ``os.uname().machine`` reports the kernel, not the process.  The 32-bit
    installers run on 64-bit kernels all the time, and a wrong answer made
    the engine look for bundled binaries in a folder that does not exist in
    the 32-bit bundle.
    """
    real_maxsize = sys.maxsize
    monkeypatch.setattr(paths.sys, "maxsize", 2**31 - 1, raising=False)
    monkeypatch.setattr(
        paths.os, "uname", lambda: type("U", (), {"machine": "x86_64"})(), raising=False
    )
    assert detect_arch() == "i386"

    monkeypatch.setattr(paths.sys, "maxsize", real_maxsize, raising=False)
    assert detect_arch() == "x86_64"


# -- the downloads folder -----------------------------------------------------


def test_the_downloads_folder_is_the_one_the_system_keeps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person should not have to name a destination before every download.

    The folder the operating system already keeps its downloads in is the
    obvious one, and it is inside the user's own home.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))

    folder = default_download_dir()

    assert folder.is_absolute()
    assert folder.name == "Downloads"
    assert home in folder.parents or folder.parent == home


def test_the_downloads_folder_follows_the_xdg_user_dirs_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Linux the folder can be moved, and the XDG file says where to."""
    home = tmp_path / "home"
    config = home / ".config"
    config.mkdir(parents=True)
    (config / "user-dirs.dirs").write_text(
        'XDG_DOWNLOAD_DIR="$HOME/Videos"\n', encoding="utf-8"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))

    folder = default_download_dir()

    # Only the Linux layout reads that file, so the assertion is limited to
    # the platform that has one.
    if detect_platform() == "linux":
        assert folder == home / "Videos"
