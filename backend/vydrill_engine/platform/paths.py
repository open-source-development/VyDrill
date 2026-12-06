"""OS-appropriate application data locations (architecture §10.2).

User data lives outside the installed application directory by default. A
portable mode stores data beside the application when explicitly requested and
the folder is writable.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "VyDrill"

#: Environment variable that overrides the data root on every platform.
DATA_ROOT_ENV = "VYDRILL_DATA_ROOT"

#: Environment variable that overrides the configuration root on every platform.
CONFIG_ROOT_ENV = "VYDRILL_CONFIG_ROOT"

#: Environment variable that overrides the download staging directory.
DOWNLOAD_DIR_ENV = "VYDRILL_DOWNLOAD_DIR"


def detect_platform() -> str:
    """Return a coarse platform key.

    Android runs a Linux Python, so ``sys.platform`` alone cannot identify
    it.  python-for-android exports ``P4A_BOOTSTRAP`` and
    ``ANDROID_APP_PATH`` into the embedded interpreter; either one is enough
    to select the Android-specific storage and native-integration paths.
    """
    if os.environ.get("P4A_BOOTSTRAP", "").strip() or os.environ.get(
        "ANDROID_APP_PATH", ""
    ).strip():
        return "android"
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def detect_arch() -> str:
    """Return the architecture of the *running process*.

    ``os.uname().machine`` reports the **kernel's** architecture, which is
    not the same thing: a 32-bit build running on a 64-bit kernel would
    claim to be ``x86_64``.  The interpreter's pointer size tells the truth
    about the process, so it decides 32- versus 64-bit while the machine
    name only decides the CPU family.

    This matters for the 32-bit installers.  A wrongly reported
    ``linux-x86_64`` target made the engine look for bundled binaries in a
    directory that does not exist in the 32-bit bundle, and told the
    diagnostics screen that a 32-bit machine was a 64-bit one.

    Returns ``x86_64``, ``i386`` or ``arm64``.
    """
    machine = (
        os.uname().machine if hasattr(os, "uname") else os.environ.get("PROCESSOR_ARCHITECTURE", "")
    )
    machine = (machine or "").lower()

    # A pointer is 4 bytes in a 32-bit process and 8 bytes in a 64-bit one.
    bits = 64 if sys.maxsize > 2**32 else 32

    if machine in ("x86_64", "amd64"):
        return "x86_64" if bits == 64 else "i386"
    if machine in ("i386", "i486", "i586", "i686", "x86"):
        return "i386"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    if machine.startswith("arm"):
        return "arm"
    return machine or "unknown"


def target_triple() -> str:
    """Return the packaging target triple, e.g. ``linux-x86_64``."""
    return f"{detect_platform()}-{detect_arch()}"


def portable_mode() -> bool:
    """Whether the engine was launched in explicit portable mode.

    The desktop host sets ``VYDRILL_PORTABLE=1`` when the user has chosen to
    keep data beside the application.
    """
    return os.environ.get("VYDRILL_PORTABLE", "").strip().lower() in {"1", "true", "yes"}


def _env_root(name: str) -> Path | None:
    """Read an explicit root override from the environment.

    ``VYDRILL_DATA_ROOT`` and ``VYDRILL_CONFIG_ROOT`` override the operating
    system's standard locations on **every** platform. The XDG variables only
    exist on Linux, so without these overrides an automated run on Windows or
    macOS would write into the real user profile.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    try:
        return Path(value).expanduser().resolve()
    except OSError:  # pragma: no cover - defensive
        return None


def _default_data_root() -> Path:
    """Return the OS-standard application data directory."""
    plat = detect_platform()
    if plat == "android":
        # The activity always supplies VYDRILL_DATA_ROOT.  This fallback is
        # for a Python shell started without the custom activity.
        app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
        if app_path:
            return Path(app_path).resolve().parent / "vydrill"
        return Path.home() / ".vydrill"
    if plat == "windows":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
        return Path(base) / APP_DIR_NAME
    if plat == "macos":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    # Linux / BSD — XDG base directory spec.
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / APP_DIR_NAME


def _default_config_root() -> Path:
    plat = detect_platform()
    if plat == "android":
        app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
        if app_path:
            return Path(app_path).resolve().parent / "vydrill"
        return Path.home() / ".vydrill"
    if plat == "windows":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
        return Path(base) / APP_DIR_NAME
    if plat == "macos":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / APP_DIR_NAME


def default_download_dir() -> Path:
    """Return the operating system's own Downloads folder.

    Every desktop system keeps one, and it is where a person expects their
    downloads to land: ``~/Downloads`` on Linux and macOS, and
    ``%USERPROFILE%\\Downloads`` on Windows.

    On Linux the folder can be moved, and the XDG user-dirs file names where
    it went, so that file is read first. The folder is **not** created here:
    the job service creates it when it writes into it, and a folder that
    cannot be made is reported there, where the user can see it.
    """
    plat = detect_platform()
    if plat == "android":
        configured = os.environ.get(DOWNLOAD_DIR_ENV, "").strip()
        if configured:
            return Path(configured).expanduser().resolve()
        app_path = os.environ.get("ANDROID_APP_PATH", "").strip()
        if app_path:
            return Path(app_path).resolve().parent / "downloads"
        return Path.home() / "Downloads"
    if plat == "windows":
        profile = os.environ.get("USERPROFILE") or ""
        root = Path(profile) if profile else Path.home()
        return root / "Downloads"
    if plat == "linux":
        xdg_download = _xdg_download_dir()
        if xdg_download is not None:
            return xdg_download
    return Path.home() / "Downloads"


def _xdg_download_dir() -> Path | None:
    """Read ``XDG_DOWNLOAD_DIR`` from the XDG user-dirs file."""
    config = Path.home() / ".config" / "user-dirs.dirs"
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("XDG_DOWNLOAD_DIR"):
            continue
        _, separator, value = line.partition("=")
        if not separator:
            continue
        value = value.strip().strip('"')
        if not value:
            continue
        value = value.replace("$HOME", str(Path.home()), 1)
        path = Path(os.path.expandvars(value))
        if path.is_absolute():
            return path
    return None


@dataclass(slots=True)
class AppPaths:
    """Resolved filesystem locations for all VyDrill state.

    Attributes:
        data_root: Root for database, downloads, logs and cache.
        config_root: Root for settings and profiles.
        portable: Whether portable mode is active.
        app_dir: Directory of the running application (bundled resources).
    """

    data_root: Path
    config_root: Path
    portable: bool = False
    app_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.app_dir is None:
            self.app_dir = Path(sys.executable).resolve().parent

    # -- derived locations --------------------------------------------------

    @property
    def database(self) -> Path:
        return self.data_root / "vydrill.db"

    @property
    def downloads(self) -> Path:
        return self.data_root / "downloads"

    @property
    def temp(self) -> Path:
        return self.data_root / "tmp"

    @property
    def logs(self) -> Path:
        return self.data_root / "logs"

    @property
    def cache(self) -> Path:
        return self.data_root / "cache"

    @property
    def thumbnails(self) -> Path:
        return self.cache / "thumbnails"

    @property
    def settings_file(self) -> Path:
        return self.config_root / "settings.json"

    def ensure(self) -> None:
        """Create all managed directories. Safe to call repeatedly."""
        for path in (
            self.data_root,
            self.config_root,
            self.downloads,
            self.temp,
            self.logs,
            self.cache,
            self.thumbnails,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def is_writable(self) -> bool:
        """Whether the data root can actually be written to."""
        try:
            self.data_root.mkdir(parents=True, exist_ok=True)
            probe = self.data_root / ".write-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            return False
        return True


def resolve_paths(
    data_root: str | os.PathLike[str] | None = None,
    config_root: str | os.PathLike[str] | None = None,
    portable: bool | None = None,
) -> AppPaths:
    """Resolve application paths, honouring portable mode and overrides.

    The precedence is:

    1. the explicit argument,
    2. the ``VYDRILL_DATA_ROOT`` / ``VYDRILL_CONFIG_ROOT`` environment
       variables,
    3. portable mode (the application directory),
    4. the operating system's standard location.
    """
    is_portable = portable_mode() if portable is None else portable
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()

    env_data = _env_root(DATA_ROOT_ENV)
    env_config = _env_root(CONFIG_ROOT_ENV)

    if data_root:
        resolved_data = Path(data_root).resolve()
    elif env_data is not None:
        resolved_data = env_data
    elif is_portable:
        resolved_data = app_dir
    else:
        resolved_data = _default_data_root()

    if config_root:
        resolved_config = Path(config_root).resolve()
    elif env_config is not None:
        resolved_config = env_config
    elif is_portable:
        resolved_config = app_dir
    else:
        resolved_config = _default_config_root()

    return AppPaths(
        data_root=resolved_data,
        config_root=resolved_config,
        portable=is_portable,
        app_dir=app_dir,
    )
