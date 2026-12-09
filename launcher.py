"""Start VyDrill on a machine that only has Python installed.

This is the one file a user has to run. It:

* checks that Python is new enough,
* creates the project's own virtual environment,
* installs the dependencies into it,
* installs VyDrill itself into it,
* and starts the application.

Nothing is installed into the system Python, and the project may live
anywhere on the disk — every path is resolved from this file's own
location.

Windows:      ``run.bat``
macOS/Linux:  ``run.sh``

Both are thin wrappers around this script, so the behaviour is the same
everywhere.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
import venv
from pathlib import Path

#: The project root — the directory this file lives in.
ROOT = Path(__file__).resolve().parent

#: The virtual environment the launcher creates and uses.
VENV_DIR = ROOT / ".venv"

#: The runtime dependencies.
REQUIREMENTS = ROOT / "requirements.txt"

#: The file that records what was installed, so the work is done once.
STAMP = VENV_DIR / ".vydrill-install.json"

#: The compiled interface. It ships with the project, so Node.js is not needed.
STATIC_DIR = ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "static"

#: The source the interface is built from, when it has to be built.
FRONTEND_DIR = ROOT / "apps" / "desktop" / "frontend"

#: The oldest Python the application supports.
MIN_PYTHON = (3, 11)

#: The name the application is installed under inside the environment.
PACKAGE = "vydrill"

#: Directories that may hold GObject-introspection typelibs which are
#: installed for the user only.  The WebKitGTK typelib is the one that
#: matters on Linux: without it the desktop window cannot be opened, even
#: though every shared library it needs is already on the machine.
TYPELIB_DIRS = (
    Path.home() / ".local" / "share" / "girepository-1.0",
    Path.home() / ".local" / "lib" / "girepository-1.0",
)

#: The probe that asks the environment whether a native window can be opened.
#:
#: Two different things have to be there: the GTK bindings and the
#: WebKitGTK typelib.  The bindings live in the system interpreter's
#: package directory, which the environment does not see by default, so the
#: probe looks there itself.  The typelib is a separate file, installed by
#: its own package, and it is the half that is usually missing.
WEBVIEW_PROBE = """
import glob
import os
import sys

base = getattr(sys, "base_prefix", sys.prefix)
if base != sys.prefix:
    for path in glob.glob(os.path.join(base, "lib", "python3*", "dist-packages")):
        if path not in sys.path:
            sys.path.append(path)

try:
    import gi

    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("WebKit2", "4.1")
    except ValueError:
        gi.require_version("WebKit2", "4.0")
    from gi.repository import Gtk, WebKit2
except Exception as exc:
    print("MISSING " + str(exc))
    raise SystemExit(0)
print("OK")
"""


# -- output -------------------------------------------------------------------

BOLD = "\033[1m" if sys.stdout.isatty() else ""
DIM = "\033[2m" if sys.stdout.isatty() else ""
RESET = "\033[0m" if sys.stdout.isatty() else ""


def step(message: str) -> None:
    """Print a step of the launch."""
    print(f"{BOLD}▸{RESET} {message}", flush=True)


def detail(message: str) -> None:
    """Print a note under a step."""
    print(f"  {DIM}{message}{RESET}", flush=True)


def fail(message: str) -> None:
    """Print an error and stop."""
    print(f"\n{BOLD}✗ {message}{RESET}", file=sys.stderr, flush=True)


# -- the environment ----------------------------------------------------------


def venv_python() -> Path:
    """The Python interpreter inside the virtual environment."""
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def venv_exists() -> bool:
    """Whether the virtual environment is already there."""
    return venv_python().is_file()


def venv_is_usable() -> bool:
    """Whether the environment's interpreter actually runs on this machine.

    A project that was copied from another computer keeps the old environment
    with it.  Its interpreter is usually a link to a Python that no longer
    exists, or one of a different version, and then the environment is worse
    than useless: every command inside it fails.  That has to be noticed
    before anything is installed into it.
    """
    python = venv_python()
    if not python.is_file():
        return False
    try:
        completed = subprocess.run(
            [str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if completed.returncode != 0:
        return False
    # The environment has to speak the same Python as the launcher.  Packages
    # built for another version cannot be used from this one.
    return completed.stdout.strip() == f"{sys.version_info[0]}.{sys.version_info[1]}"


def package_is_importable(python: Path) -> bool:
    """Whether the application itself can be imported inside the environment.

    The editable install records the absolute path of the project it was
    made in.  A project that was copied to another computer keeps the old
    path, so the environment claims the application is installed while
    Python cannot find a single module of it.  The only honest test is to
    import it.
    """
    try:
        completed = subprocess.run(
            [str(python), "-c", "import vydrill_desktop, vydrill_engine"],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def system_site_packages() -> bool:
    """Whether the environment should see the system's Python packages.

    On Linux the GTK bindings live in the *system* interpreter's package
    directory.  An environment that cannot see them cannot open the window,
    so they are made visible from the start rather than repaired later.
    """
    return sys.platform.startswith("linux")


def run(command: list[str], *, description: str, cwd: Path | None = None) -> int:
    """Run a command, letting its output through.

    ``cwd`` matters for npm: the frontend's package.json lives in
    ``apps/desktop/frontend``, not at the repository root.  Running the
    frontend build from the root makes npm fail with ENOENT and stops the
    desktop application from starting.
    """
    detail(description)
    try:
        completed = subprocess.run(command, cwd=cwd or ROOT, check=False)
    except OSError as exc:
        fail(f"Could not run {command[0]}: {exc}")
        return 1
    if completed.returncode != 0:
        fail(f"{command[0]} failed with exit code {completed.returncode}.")
        return completed.returncode
    return 0


def fingerprint() -> str:
    """A digest of everything that decides what has to be installed.

    The launcher installs once and then starts the application on every later
    run. When the dependencies change, the digest changes and the install
    happens again.
    """
    digest = hashlib.sha256()
    for name in ("requirements.txt", "pyproject.toml"):
        path = ROOT / name
        digest.update(name.encode("utf-8"))
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def read_stamp() -> dict[str, object]:
    """Read the record of the last install."""
    try:
        return json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_stamp() -> None:
    """Record that the dependencies are installed."""
    with contextlib.suppress(OSError):
        STAMP.write_text(
            json.dumps(
                {
                    "fingerprint": fingerprint(),
                    # The place the environment was made in.  A project that is
                    # copied to another computer has to be installed again,
                    # because the editable link points at the old address.
                    "root": str(ROOT),
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )


# -- the checks ---------------------------------------------------------------


def check_python() -> bool:
    """Whether the interpreter running the launcher is new enough."""
    if sys.version_info < MIN_PYTHON:
        fail(
            f"VyDrill needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; "
            f"this is Python {platform.python_version()}."
        )
        return False
    return True


def check_gtk() -> None:
    """Report the Linux web-view runtime when it is missing.

    The GTK bindings live in the *system* interpreter's package directory,
    which a virtual environment does not see by default. VyDrill repairs that
    by itself, so this is only a note — unless the packages are not installed
    at all, which no amount of path juggling can fix.
    """
    if sys.platform != "linux":
        return

    try:
        import gi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        detail(
            "the GTK Python bindings are not visible yet — VyDrill looks for "
            "them when the window opens"
        )
        detail("if the window does not open, install them with:")
        detail("  sudo apt install python3-gi python3-gi-cairo")
        return

    detail("the GTK bindings are available")


def interface_is_stale() -> bool:
    """Whether the compiled interface is older than the sources it was built from.

    The interface ships with the project, so a downloaded copy already has
    it. But a copy whose sources have been worked on since the last build
    would show an interface that no longer matches the code behind it: the
    changes would be invisible, and every one of them would look as though it
    had never been made.
    """
    built = STATIC_DIR / "index.html"
    if not built.is_file():
        return True
    built_at = built.stat().st_mtime
    sources = FRONTEND_DIR / "src"
    if not sources.is_dir():
        return False
    for source in sources.rglob("*"):
        try:
            if source.is_file() and source.stat().st_mtime > built_at:
                return True
        except OSError:
            continue
    return False


def check_interface() -> bool:
    """Whether the compiled interface is present and up to date.

    The interface ships with the project, so a downloaded copy has it. When it
    is missing — a fresh clone that has never been built — Node.js is used to
    build it, and the user is told when Node.js is not available either.

    A copy that is already built is never thrown away: when it cannot be
    rebuilt (no Node.js, no network, a failed build) the copy that ships with
    the project is used instead.  The application is better a little old than
    not started at all.
    """
    built = STATIC_DIR / "index.html"
    if built.is_file() and not interface_is_stale():
        return True

    if interface_is_stale():
        step("The interface is older than its sources - rebuilding it.")
    else:
        step("The interface has not been built yet.")

    npm = shutil.which("npm")
    if npm is None:
        if built.is_file():
            detail("Node.js is not installed, so the interface cannot be rebuilt.")
            detail("the copy that ships with the project will be used")
            return True
        fail(
            "The interface is missing and Node.js is not installed, so it "
            "cannot be built.\n"
            "Install Node.js from https://nodejs.org and run this file again."
        )
        return False

    detail("building it with npm — this only happens once")
    if run(
        [npm, "run", "build"],
        description="npm run build",
        cwd=FRONTEND_DIR,
    ) != 0:
        if built.is_file():
            detail("the build failed; the copy that ships with the project will be used")
            return True
        return False
    if run(
        [str(venv_python()), str(ROOT / "build" / "scripts" / "build_ui.py")],
        description="building and copying it into the package",
    ) != 0:
        if built.is_file():
            detail("the copy that ships with the project will be used")
            return True
        return False
    return built.is_file()


# -- the installation ---------------------------------------------------------


def install(force: bool) -> bool:
    """Create the environment and install everything into it."""
    python = venv_python()

    # An environment that was copied from another computer may point at an
    # interpreter that is not on this machine any more.  It is rebuilt
    # rather than used: nothing in it would work.
    if venv_exists() and not venv_is_usable():
        step("The copied virtual environment does not run on this machine - rebuilding it.")
        shutil.rmtree(VENV_DIR, ignore_errors=True)

    if not venv_exists():
        step("Creating the virtual environment…")
        try:
            # On Linux the system packages are kept visible, because that is
            # where the GTK bindings live.  Everywhere else the environment
            # stays clean.
            venv.EnvBuilder(
                with_pip=True,
                clear=False,
                system_site_packages=system_site_packages(),
            ).create(VENV_DIR)
        except Exception as exc:  # pragma: no cover - depends on the machine
            fail(f"Could not create the virtual environment: {exc}")
            return False
        detail(str(VENV_DIR))
    else:
        step("The virtual environment is already there.")

    recorded = read_stamp()
    up_to_date = (
        recorded.get("fingerprint") == fingerprint()
        # The project may have been copied to another folder.  The editable
        # install still points at the old one, so it has to be made again.
        and recorded.get("root") == str(ROOT)
    )

    if force or not up_to_date:
        step("Installing the dependencies…")
        if run(
            [str(python), "-m", "pip", "install", "--upgrade", "pip"],
            description="updating pip",
        ) != 0:
            return False

        if REQUIREMENTS.is_file():
            code = run(
                [str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)],
                description="installing requirements.txt",
            )
        else:
            fail(f"{REQUIREMENTS} is missing.")
            return False
        if code != 0:
            return False

        step("Installing VyDrill…")
        code = run(
            [str(python), "-m", "pip", "install", "-e", str(ROOT), "--no-deps"],
            description="installing the application",
        )
        if code != 0:
            return False

        write_stamp()
    else:
        step("The dependencies are already installed.")

    # The stamp says what was installed; only an import says whether the
    # application can actually be started from this folder.  A project that
    # was copied keeps an editable link to the folder it came from, and that
    # link is repaired here instead of failing with "No module named
    # vydrill_desktop" later on.
    if not package_is_importable(python):
        step("The application is not linked to this folder - repairing it.")
        if run(
            [str(python), "-m", "pip", "install", "-e", str(ROOT), "--no-deps"],
            description="reinstalling the application",
        ) != 0:
            return False
        if not package_is_importable(python):
            fail(
                "The application still cannot be imported from the environment. "
                "Remove the .venv folder and run this file again."
            )
            return False

    return True


# -- the launch ---------------------------------------------------------------


def typelib_path() -> str:
    """The directories that hold the GObject-introspection typelibs.

    The WebKitGTK typelib is sometimes installed for the user only, in the
    user's own data directory, and the system search path does not always
    include it.  It is added to ``GI_TYPELIB_PATH`` so the window can be
    opened on such a machine.  The value is also put into this process's
    environment, so the application inherits it.
    """
    directories = [str(path) for path in TYPELIB_DIRS if path.is_dir()]
    existing = os.environ.get("GI_TYPELIB_PATH", "")
    if existing:
        directories.append(existing)
    if not directories:
        return ""
    joined = os.pathsep.join(directories)
    os.environ["GI_TYPELIB_PATH"] = joined
    return joined


def check_webview_runtime() -> bool:
    """Whether this machine can open the native desktop window.

    On Linux the answer depends on the WebKitGTK runtime, and its two halves
    fail separately: the shared libraries and the GObject-introspection
    typelibs.  The typelib is the half that is usually missing — it has its
    own package — and it is enough on its own to stop the window from
    opening on an otherwise perfect machine.
    """
    if sys.platform != "linux":
        return True

    path = typelib_path()
    env = os.environ.copy()
    if path:
        env["GI_TYPELIB_PATH"] = path

    try:
        completed = subprocess.run(
            [str(venv_python()), "-c", WEBVIEW_PROBE],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        # The probe itself failed; the application decides for itself.
        return True

    output = (completed.stdout or "").strip()
    if output.startswith("OK"):
        return True

    detail(output.removeprefix("MISSING ").strip())
    detail("the desktop window needs the WebKitGTK runtime:")
    detail("  sudo apt install gir1.2-webkit2-4.1 gir1.2-javascriptcoregtk-4.1")
    detail("  sudo apt install libwebkit2gtk-4.1-0 gir1.2-gtk-3.0 python3-gi python3-gi-cairo")
    return False


def free_port() -> int:
    """A port that is free right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def wait_for_port(port: int, timeout: float = 30.0) -> bool:
    """Wait until the local service answers on that port.

    The browser must not be sent to an address that is not listening yet,
    so the service is waited for rather than a fixed pause.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def wait_for_the_application(process: subprocess.Popen[bytes]) -> int:
    """Wait for the application and stop it when this launcher is stopped.

    The application is a child process, so a signal that reaches the
    launcher has to reach the child as well.  Without that, stopping the
    launcher leaves the application running in the background: it keeps the
    single-instance lock, so the next launch finds an invisible instance and
    never opens a window.

    Ctrl+C already reaches both, because the terminal sends the interrupt to
    the whole foreground process group.  A termination signal is different:
    it is sent to this process alone, so it is forwarded here.
    """
    def _forward(signum: int, _frame: object) -> None:
        with contextlib.suppress(OSError, ValueError):
            process.send_signal(signum)

    previous: dict[int, object] = {}
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            previous[number] = signal.signal(number, _forward)
        except (OSError, ValueError):
            # Not the main thread, or the platform does not have it.
            continue

    try:
        return process.wait()
    except KeyboardInterrupt:
        with contextlib.suppress(OSError, ValueError):
            process.terminate()
        return process.wait()
    finally:
        for number, handler in previous.items():
            with contextlib.suppress(OSError, ValueError, TypeError):
                signal.signal(number, handler)  # type: ignore[arg-type]
        # The child is gone by now, unless it refused to stop.  It must not
        # be left behind holding the lock.
        if process.poll() is None:
            with contextlib.suppress(OSError, ValueError):
                process.kill()
            with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):
                process.wait(timeout=10)


def run_application(command: list[str]) -> int:
    """Start the application and wait for it, forwarding stop signals."""
    process = subprocess.Popen(command, cwd=ROOT)
    return wait_for_the_application(process)


def launch(arguments: list[str]) -> int:
    """Start the application inside the virtual environment."""
    step("Starting VyDrill…")
    command = [str(venv_python()), "-m", "vydrill_desktop.app", *arguments]
    detail(" ".join(command))
    try:
        return run_application(command)
    except OSError as exc:
        fail(f"Could not start VyDrill: {exc}")
        return 1


def launch_browser(arguments: list[str]) -> int:
    """Start the application as a local service and open it in the browser.

    The native window needs the operating system's web-view runtime.  Where
    that runtime is missing, the very same application — the same interface,
    the same engine, the same files — is still available through the
    loopback bridge in any browser on the machine.
    """
    port = free_port()
    command = [
        str(venv_python()),
        "-m",
        "vydrill_desktop.app",
        "--no-window",
        "--port",
        str(port),
        *arguments,
    ]
    step("Starting VyDrill in the browser…")
    detail(" ".join(command))
    url = f"http://127.0.0.1:{port}/"

    # The browser is sent to the service only once it is listening, so the
    # service is started first and the port is waited for.
    try:
        process = subprocess.Popen(command, cwd=ROOT)
    except OSError as exc:
        fail(f"Could not start VyDrill: {exc}")
        return 1
    if wait_for_port(port):
        detail(f"opening {url}")
        with contextlib.suppress(Exception):
            import webbrowser

            webbrowser.open(url)
    else:
        detail(f"the service did not answer in time - open {url} yourself")

    try:
        return wait_for_the_application(process)
    except OSError as exc:
        fail(f"Could not start VyDrill: {exc}")
        return 1


def main(argv: list[str] | None = None) -> int:
    """Set the machine up and start the application."""
    parser = argparse.ArgumentParser(
        prog="launcher.py",
        description="Set up and start VyDrill.",
        epilog="Any other argument is passed straight to the application.",
    )
    parser.add_argument(
        "--force-install",
        action="store_true",
        help="install the dependencies again even if they are already there",
    )
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="set the machine up without starting the application",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help=(
            "start the application in a local browser instead of a native "
            "desktop window"
        ),
    )
    known, arguments = parser.parse_known_args(argv)

    print()
    print(f"{BOLD}VyDrill{RESET} — From Stream to Storage")
    print(f"{DIM}{ROOT}{RESET}")
    print()

    if not check_python():
        return 1

    if not install(known.force_install):
        return 1

    if not check_interface():
        return 1

    check_gtk()

    if known.setup_only:
        step("The machine is ready. Start VyDrill with the same command.")
        return 0

    if "--no-window" in arguments:
        return launch(arguments)

    if known.browser:
        return launch_browser(arguments)

    if not check_webview_runtime():
        # The window cannot open on this machine, but the application can.
        step("The native web view is not available - starting the application in the browser.")
        return launch_browser(arguments)

    return launch(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
