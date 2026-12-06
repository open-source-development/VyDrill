#!/usr/bin/env python3
"""Launch a frozen VyDrill bundle detached, query its bridge health endpoint,
and report the resolved FFmpeg/FFprobe binaries.

Usage:
    verify_bundle_health.py --bundle <dir containing ./vydrill> [--timeout 60]
                            [--expect-source static-ffmpeg] [--expect-arch i386]
                            [--wine --wine-prefix <prefix>]

The bridge address is read from the instance lock file in the data root, not
from the output: the Windows bundle is built with ``console="False"``, so
``sys.stdout`` is ``None`` inside it and there is nothing to scrape.  The lock
file publishes the same address on every platform.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

TOKEN = "vydrill-verify-token"


#: The architecture names the installers use, mapped onto the names the
#: engine reports.  The engine answers with the CPU spelling it derives from
#: the process pointer size (``x86_64``, ``i386``, ``arm64``), while the
#: installers are named after the packaging architecture (``amd64``,
#: ``i386``, ``arm64``).  Both spellings therefore have to be accepted.
_ARCH_ALIASES = {
    "amd64": {"amd64", "x86_64", "x64"},
    "x86_64": {"amd64", "x86_64", "x64"},
    "x64": {"amd64", "x86_64", "x64"},
    "i386": {"i386", "i686", "x86"},
    "x86": {"i386", "i686", "x86"},
    "arm64": {"arm64", "aarch64"},
    "aarch64": {"arm64", "aarch64"},
}


def _arch_matches(target: str, expected: str) -> bool:
    """Whether the reported target carries the expected architecture.

    The target is a triple such as ``linux-x86_64``; only the architecture
    part is compared, and both vocabularies are accepted.
    """
    wanted = _ARCH_ALIASES.get(expected.lower(), {expected.lower()})
    reported = target.rsplit("-", 1)[-1].lower() if target else ""
    return reported in wanted


def env_for(root: Path, wine_prefix: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    # Prove the bundle is self-contained: hide system typelibs, desktop
    # integration data and any system FFmpeg from the search path.
    env["VYDRILL_BRIDGE_TOKEN"] = TOKEN
    env.pop("PYTHONPATH", None)
    # An override left over from another run would hide a bundle that does
    # not actually carry the runtime.
    env.pop("VYDRILL_JS_RUNTIME", None)
    env.pop("VYDRILL_FFMPEG_DIR", None)
    if os.name == "nt":
        # On Windows the search path cannot be replaced the way it can on
        # Linux: the bundle needs the system folders to load its own DLLs.
        # The self-containment is proved differently — by checking that the
        # resolved binaries live *inside* the bundle.
        return env
    env["GI_TYPELIB_PATH"] = ""
    env["XDG_DATA_DIRS"] = "/nonexistent"
    for key in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        target = root / f".{key.lower()}"
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    # Remove system ffmpeg/ffprobe from PATH so the resolver cannot fall
    # back to them.
    env["PATH"] = "/usr/bin:/bin"
    if wine_prefix:
        env["WINEPREFIX"] = wine_prefix
        env.setdefault("WINEDEBUG", "-all")
    return env


def _terminate(process: subprocess.Popen) -> None:
    """Stop the bundle and everything it started.

    ``os.killpg`` only exists on POSIX, so the Windows path falls back to
    the ordinary process methods.
    """
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    if killpg is not None and getpgid is not None:
        try:
            killpg(getpgid(process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            process.terminate()
    else:
        process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        killpg = getattr(os, "killpg", None)
        getpgid = getattr(os, "getpgid", None)
        if killpg is not None and getpgid is not None:
            try:
                killpg(getpgid(process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                process.kill()
        else:
            process.kill()


def _to_windows_path(path: Path) -> str:
    """Turn a POSIX path into the Wine/Windows spelling of the same place.

    Wine maps the Linux root onto the ``Z:`` drive, so ``/tmp/x`` is
    ``Z:\\tmp\\x`` for a Windows process.
    """
    text = str(path.resolve())
    if text.startswith("/"):
        text = "Z:" + text.replace("/", "\\")
    return text


def _is_inside_bundle(reported: str, bundle: Path) -> bool:
    """Whether a path the bundle reported lies inside the bundle.

    A bundle running under Wine reports its paths in the Windows spelling
    (``Z:\\tmp\\...``), so both spellings have to be understood before the
    comparison can be made.
    """
    if not reported:
        return True
    text = reported
    if len(text) > 2 and text[1] == ":" and text[2] in "\\/":
        # A drive-qualified path: undo the Z: mapping.
        text = "/" + text[2:].replace("\\", "/")
    try:
        resolved = Path(text).resolve()
    except OSError:
        resolved = Path(text)
    try:
        resolved.relative_to(bundle)
    except ValueError:
        return False
    return True


def wait_for_port(log_path: Path, timeout: float) -> int | None:
    """Find the bridge port in the output of the bundle.

    This only works for a bundle that has an output at all: the Windows
    bundle is built with ``console="False"`` and has none.  The lock file is
    the portable way to find the address.
    """
    deadline = time.time() + timeout
    pattern = re.compile(r"bridge=http://127\.0\.0\.1:(\d+)")
    while time.time() < deadline:
        if log_path.exists():
            text = log_path.read_text(errors="replace")
            match = pattern.search(text)
            if match:
                return int(match.group(1))
        time.sleep(0.5)
    return None


def wait_for_lock(data_root: Path, timeout: float) -> tuple[int, str] | None:
    """Wait for the instance lock to publish the bridge address.

    The lock file carries the process id, the bridge port and the bridge
    token.  It is written atomically, so a reader never sees half of it.
    """
    lock_path = data_root / "vydrill.lock"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            raw = lock_path.read_text(encoding="utf-8").strip()
        except OSError:
            raw = ""
        if raw:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}
            if isinstance(payload, dict):
                port = payload.get("port")
                token = payload.get("token")
                if isinstance(port, int) and isinstance(token, str) and token:
                    return port, token
        time.sleep(0.25)
    return None


def query(port: int, command: str, token: str = TOKEN) -> dict:
    url = f"http://127.0.0.1:{port}/api/v1/{command}"
    request = urllib.request.Request(
        url,
        data=b"{}",
        method="POST",
        headers={
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
            "X-VyDrill-Token": token,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _pump(source, sink) -> None:
    """Copy the child's output to *sink* until the pipe closes.

    The output has to be drained while the program runs: a pipe that nobody
    reads fills up, and the program would then block on its own logging.
    """
    try:
        while True:
            chunk = os.read(source.fileno(), 65536)
            if not chunk:
                break
            sink.write(chunk)
            sink.flush()
    except (OSError, ValueError):
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--exe", default=None)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--expect-source", default=None)
    parser.add_argument("--expect-arch", default=None)
    parser.add_argument("--wine", action="store_true", help="Launch the bundle under Wine")
    parser.add_argument("--wine-prefix", default=None)
    parser.add_argument("--data-root", default=None, type=Path)
    args = parser.parse_args()

    bundle = args.bundle.resolve()
    exe_name = args.exe or (
        "vydrill.exe" if (args.wine or os.name == "nt") else "vydrill"
    )
    exe = bundle / exe_name
    if not exe.is_file():
        print(f"FAIL: {exe} does not exist")
        return 2

    log_path = bundle / "vydrill-verify.log"
    if log_path.exists():
        log_path.unlink()

    # The data root is where the instance lock appears, and the lock is how
    # the bridge address is found on a bundle without an output.
    data_root = (args.data_root or (bundle / ".vydrill-verify-data")).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    lock_path = data_root / "vydrill.lock"
    if lock_path.exists():
        lock_path.unlink()

    env = env_for(bundle, args.wine_prefix)
    if args.wine:
        # A Windows process must be given a Windows path: the Linux root is
        # the Z: drive as far as Wine is concerned.
        data_root_arg = _to_windows_path(data_root)
    else:
        data_root_arg = str(data_root)
    command = (["wine", str(exe)] if args.wine else [str(exe)]) + [
        # The window is not needed for a health check, and under Wine the
        # WebView2 runtime cannot start anyway.
        "--no-window",
        "--data-root",
        data_root_arg,
    ]

    # The output is read through a pipe rather than a regular file: a
    # Windows program started by Wine cannot initialise its standard streams
    # when they are files, and it then dies before the bridge starts.  The
    # pipe is drained into the log file by a helper thread.
    process = subprocess.Popen(
        command,
        cwd=str(bundle),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # A new session is a POSIX idea; Windows has no equivalent and the
        # argument is ignored there.
        start_new_session=(os.name != "nt"),
    )
    log_file = log_path.open("wb")
    pump = threading.Thread(target=_pump, args=(process.stdout, log_file), daemon=True)
    pump.start()
    print(f"launched pid={process.pid} log={log_path}")

    failures: list[str] = []
    try:
        # The lock file works on every platform; the output is only a
        # fallback for a bundle that has an output.
        address = wait_for_lock(data_root, args.timeout)
        if address is None:
            port = wait_for_port(log_path, args.timeout)
            address = (port, TOKEN) if port is not None else None
        if address is None:
            print("FAIL: bridge did not start listening")
            print(log_path.read_text(errors="replace")[-4000:])
            return 1
        port, token = address
        print(f"bridge listening on port {port}")

        health = query(port, "diagnostics.health", token)
        payload = health.get("payload", health)
        binaries = payload.get("binaries", {})
        print(json.dumps(binaries, indent=2))

        if not binaries.get("healthy"):
            failures.append("binaries.healthy is false")
        if args.expect_source:
            for entry in binaries.get("binaries", []):
                if entry.get("source") != args.expect_source:
                    failures.append(
                        f"{entry.get('name')} source={entry.get('source')!r} "
                        f"(expected {args.expect_source!r})"
                    )
                path = entry.get("path") or ""
                if path and not _is_inside_bundle(path, bundle):
                    failures.append(
                        f"{entry.get('name')} resolved outside the bundle: {path}"
                    )
        target = binaries.get("target", "")
        if args.expect_arch and not _arch_matches(target, args.expect_arch):
            failures.append(
                f"target={target!r} does not match the expected architecture "
                f"{args.expect_arch!r}"
            )

        # The JavaScript runtime and the challenge solver are the two halves
        # that unlock the sites which hide their media behind a challenge.
        # The installers ship both, so both have to be there.
        javascript = payload.get("javascript", {})
        if not javascript.get("available"):
            failures.append(
                "no JavaScript runtime: " f"{javascript.get('error') or 'not reported'}"
            )
        else:
            path = javascript.get("path") or ""
            if path and not _is_inside_bundle(path, bundle):
                failures.append(
                    f"the JavaScript runtime resolved outside the bundle: {path}"
                )
            print(f"JavaScript runtime: {javascript.get('name')} {javascript.get('version')}")
        if not javascript.get("solver_available"):
            failures.append(
                "no challenge solver: " f"{javascript.get('solver_error') or 'not reported'}"
            )
        else:
            print(f"Challenge solver: {javascript.get('solver_package')} {javascript.get('solver_version')}")

        # The database integrity check is the fifth red row of the
        # Diagnostics screen.
        if payload.get("database_healthy") is False:
            failures.append("the database integrity check failed")
        else:
            print(f"Database: integrity check passed (schema {payload.get('schema_version')})")
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        failures.append(f"health query failed: {exc}")
        if log_path.exists():
            print(log_path.read_text(errors="replace")[-4000:])
    finally:
        _terminate(process)
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
        pump.join(timeout=5)
        log_file.close()

    print("\n--- application log ---")
    if log_path.exists():
        print(log_path.read_text(errors="replace")[-3000:])

    if failures:
        print("\nRESULT: FAIL")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
