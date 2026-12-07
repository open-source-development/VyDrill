"""Native file dialogs and "reveal in file manager" (architecture §9.1).

The desktop shell has to offer real file and folder pickers. Every operating
system ships a way to do that without an extra dependency, so VyDrill drives
the system tools directly:

* **macOS** — ``osascript`` (built in, no installation required)
* **Windows** — PowerShell with the .NET folder/file dialogs (built in)
* **Linux** — ``zenity`` when it is installed, otherwise Tk's file dialogs
  from the standard library

All commands are fixed templates. User input is only ever passed as an
argument in an argument list — never as part of a shell command string.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .text_output import TOOL_OUTPUT_ENCODING, TOOL_OUTPUT_ERRORS

#: Dialog kinds understood by :func:`select_file`.
FILE_FILTERS: dict[str, list[tuple[str, str]]] = {
    "media": [
        ("Media files", "*.mp4 *.mkv *.webm *.mov *.avi *.mpg *.flv *.m4v *.mp3 *.m4a *.aac *.wav *.flac *.opus *.ogg *.wma"),
        ("All files", "*"),
    ],
    "video": [
        ("Video files", "*.mp4 *.mkv *.webm *.mov *.avi *.mpg *.flv *.m4v"),
        ("All files", "*"),
    ],
    "audio": [
        ("Audio files", "*.mp3 *.m4a *.aac *.wav *.flac *.opus *.ogg *.wma"),
        ("All files", "*"),
    ],
    "all": [("All files", "*")],
}


def select_directory(title: str = "Choose a folder") -> str | None:
    """Open a native folder picker. Returns the chosen path, or ``None``."""
    from .paths import detect_platform

    if detect_platform() == "android":
        from .android import select_directory as select_android_directory

        return select_android_directory(title)
    if sys.platform == "darwin":
        return _macos_choose_folder(title)
    if sys.platform == "win32":
        return _windows_choose_folder(title)
    return _linux_choose_folder(title)


def select_file(title: str = "Choose a file", kind: str = "media") -> str | None:
    """Open a native file picker. Returns the chosen path, or ``None``."""
    from .paths import detect_platform

    filters = FILE_FILTERS.get(kind, FILE_FILTERS["all"])
    if detect_platform() == "android":
        from .android import select_file as select_android_file

        return select_android_file(kind, title)
    if sys.platform == "darwin":
        return _macos_choose_file(title, filters)
    if sys.platform == "win32":
        return _windows_choose_file(title, filters)
    return _linux_choose_file(title, filters)


def reveal_in_folder(path: str) -> bool:
    """Show a file — or open a folder — in the file manager.

    A file is shown with itself selected, inside the folder that holds it.
    A folder is simply opened: that is what the user means by "open the
    folder the downloads went into".
    """
    from .paths import detect_platform

    if detect_platform() == "android":
        from .android import reveal_file

        return reveal_file(path)
    target = Path(path).expanduser()
    if not target.exists():
        return False

    if target.is_dir():
        folder = target
        selected: str | None = None
    else:
        folder = target.parent
        selected = os.path.normpath(str(target))

    try:
        if sys.platform == "darwin":
            command = ["open", str(folder)] if selected is None else ["open", "-R", selected]
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        if sys.platform == "win32":
            if selected is None:
                command = ["explorer", os.path.normpath(str(folder))]
            else:
                command = ["explorer", f"/select,{selected}"]
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen(
                [opener, str(folder)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
    except (OSError, subprocess.SubprocessError):
        return False
    return False


# -- macOS -------------------------------------------------------------------


def _macos_choose_folder(title: str) -> str | None:
    script = f'POSIX path of (choose folder with prompt "{_escape(title)}")'
    return _run_capture(["osascript", "-e", script])


def _macos_choose_file(title: str, _filters: list[tuple[str, str]]) -> str | None:
    """Choose a file on macOS.

    The AppleScript picker does not offer a file-type filter, so the filters
    are accepted for a uniform interface but not used here.
    """
    script = f'POSIX path of (choose file with prompt "{_escape(title)}")'
    return _run_capture(["osascript", "-e", script])


# -- Windows -----------------------------------------------------------------


def _windows_choose_folder(title: str) -> str | None:
    script = f"""
Add-Type -AssemblyName System.Windows.Forms | Out-Null
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '{_escape(title)}'
$dialog.ShowNewFolderButton = $true
if ($dialog.ShowDialog() -eq 'OK') {{ $dialog.SelectedPath }}
"""
    return _run_capture(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])


def _windows_choose_file(title: str, filters: list[tuple[str, str]]) -> str | None:
    pattern = ";".join(pattern for _, pattern in filters if pattern != "*") or "*"
    script = f"""
Add-Type -AssemblyName System.Windows.Forms | Out-Null
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Title = '{_escape(title)}'
$dialog.Filter = '{_escape(pattern)}'
if ($dialog.ShowDialog() -eq 'OK') {{ $dialog.FileName }}
"""
    return _run_capture(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])


# -- Linux -------------------------------------------------------------------


def _linux_choose_folder(title: str) -> str | None:
    zenity = shutil.which("zenity")
    if zenity:
        return _run_capture([zenity, "--file-selection", "--directory", f"--title={title}"])
    return _tk_choose(title, directory=True)


def _linux_choose_file(title: str, filters: list[tuple[str, str]]) -> str | None:
    zenity = shutil.which("zenity")
    if zenity:
        pattern = filters[0][1] if filters else "*"
        args = [zenity, "--file-selection", f"--title={title}"]
        if pattern != "*":
            args += ["--file-filter", f"{filters[0][0]} | {pattern}"]
        return _run_capture(args)
    return _tk_choose(title, directory=False)


def _tk_choose(title: str, *, directory: bool) -> str | None:
    """Use Tk's standard-library dialogs as a last resort."""
    try:
        import tkinter
        from tkinter import filedialog
    except ImportError:
        return None

    try:
        root = tkinter.Tk()
    except Exception:
        return None

    try:
        root.withdraw()
        root.attributes("-topmost", True)
        if directory:
            chosen = filedialog.askdirectory(title=title, parent=root)
        else:
            chosen = filedialog.askopenfilename(title=title, parent=root)
        return chosen or None
    except Exception:
        return None
    finally:
        with contextlib.suppress(Exception):
            root.destroy()


# -- helpers -----------------------------------------------------------------


def _escape(text: str) -> str:
    """Escape a string for embedding in the small scripts above."""
    return (text or "").replace("\\", "\\\\").replace('"', '\\"').replace("'", "''")


def _run_capture(command: list[str], timeout: float = 300.0) -> str | None:
    """Run a fixed command and return its stripped output, or ``None``."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            encoding=TOOL_OUTPUT_ENCODING,
            errors=TOOL_OUTPUT_ERRORS,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    output = (result.stdout or "").strip()
    return output or None


def dialogs_available() -> bool:
    """Whether a native picker can probably be shown on this system."""
    from .paths import detect_platform

    if detect_platform() == "android":
        return True
    if sys.platform in {"darwin", "win32"}:
        return True
    if shutil.which("zenity"):
        return True
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return True
