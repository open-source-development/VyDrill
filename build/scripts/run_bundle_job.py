#!/usr/bin/env python3
"""
Run a real download job through a *shipped* VyDrill bundle.

This is the end-to-end proof that an installer is not merely well-formed but
actually works: the bundle is launched exactly as a user would launch it, the
local bridge is addressed over HTTP, a job is created through the very same
command the interface uses, and the downloaded media is inspected.

The Windows bundle is built with ``console="False"``, so ``sys.stdout`` is
``None`` inside it and the bridge address cannot be scraped from the output.
The bridge therefore publishes its port and token in the instance lock file
(``<data-root>/vydrill.lock``), and this tool reads them from there.  That
works the same way on every platform.

Usage:
    # a Linux bundle
    run_bundle_job.py --bundle /path/to/bundle --out /tmp/vydrill-out

    # a Windows bundle, under Wine
    run_bundle_job.py --bundle /path/to/bundle --exe vydrill.exe \\
        --wine --wine-prefix ~/.wine-py312 --out Z:\\tmp\\vydrill-out

The exit code is 0 when the job reaches ``COMPLETED`` and the expected media
was produced, and 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

#: The video every end-to-end probe uses.  It is the first video on YouTube,
#: it is public, and it is tiny — which keeps the probe fast while still
#: exercising the whole pipeline: discovery, the YouTube challenge solver,
#: the JavaScript runtime, the download, the FFprobe verification and the
#: media write.
DEFAULT_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"

#: The states a job may end in.
TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED"}


def _to_windows_path(path: Path) -> str:
    """Turn a POSIX path into the Wine/Windows spelling of the same place.

    Wine maps the Linux root onto the ``Z:`` drive, so ``/tmp/x`` is
    ``Z:\\tmp\\x`` for a Windows process.
    """
    resolved = path.resolve()
    text = str(resolved)
    if text.startswith("/"):
        text = "Z:" + text.replace("/", "\\")
    return text


def _read_lock(data_root: Path, timeout: float) -> tuple[int, str] | None:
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


def _request(port: int, token: str, command: str, payload: dict | None = None) -> dict:
    """Send one command to the bridge and return the decoded answer."""
    url = f"http://127.0.0.1:{port}/api/v1/{command}"
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
            "X-VyDrill-Token": token,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _build_command(args: argparse.Namespace, exe: Path) -> list[str]:
    """The command line that launches the bundle.

    The Wine prefix is *not* passed as an argument: ``wine`` takes no
    ``VAR=value`` arguments, so it travels in the environment instead.
    """
    if args.wine:
        return ["wine", str(exe)]
    return [str(exe)]


def _pump(source, sink) -> None:
    """Copy the child's output to *sink* until the pipe closes.

    The output has to be drained while the job runs: a pipe that nobody
    reads fills up, and the bundle then blocks on its own logging.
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


def _env_for(args: argparse.Namespace, bundle: Path) -> dict[str, str]:
    """The environment the bundle is launched with.

    The search path is emptied of anything that could hide a missing bundled
    dependency: the probe must fail when the bundle is incomplete, not pass
    because the host happened to have FFmpeg or QuickJS installed.
    """
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("VYDRILL_JS_RUNTIME", None)
    env.pop("VYDRILL_FFMPEG_DIR", None)
    env["VYDRILL_BRIDGE_TOKEN"] = args.token
    if args.wine:
        if args.wine_prefix:
            env["WINEPREFIX"] = args.wine_prefix
        # A windowed bundle has no console; give Wine one anyway so the
        # process is not considered detached.
        env.setdefault("WINEDEBUG", "-all")
    else:
        env["PATH"] = "/usr/bin:/bin"
        env["GI_TYPELIB_PATH"] = ""
        env["XDG_DATA_DIRS"] = "/nonexistent"
    return env


def _terminate(process: subprocess.Popen) -> None:
    """Stop the bundle and everything it started."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.terminate()
        except OSError:
            return
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, type=Path, help="The bundle directory")
    parser.add_argument("--exe", default=None, help="The executable inside the bundle")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--out", required=True, type=Path, help="Where the media is written")
    parser.add_argument("--data-root", default=None, type=Path)
    parser.add_argument("--config-root", default=None, type=Path)
    parser.add_argument("--wine", action="store_true", help="Launch the bundle under Wine")
    parser.add_argument("--wine-prefix", default=None)
    parser.add_argument("--timeout", type=float, default=900.0, help="Job timeout in seconds")
    parser.add_argument("--start-timeout", type=float, default=180.0)
    parser.add_argument("--token", default="vydrill-job-probe-token")
    parser.add_argument(
        "--expect-title",
        default="Me at the zoo",
        help="The title the downloaded media must carry (empty to skip the check)",
    )
    args = parser.parse_args(argv)

    bundle = args.bundle.resolve()
    if not bundle.is_dir():
        print(f"FAIL: {bundle} is not a directory")
        return 2

    exe_name = args.exe or ("vydrill.exe" if args.wine else "vydrill")
    exe = bundle / exe_name
    if not exe.is_file():
        print(f"FAIL: {exe} does not exist")
        return 2

    data_root = (args.data_root or (bundle / ".vydrill-job-probe-data")).resolve()
    config_root = (args.config_root or (bundle / ".vydrill-job-probe-config")).resolve()
    out_dir = args.out.resolve()
    for directory in (data_root, config_root, out_dir):
        directory.mkdir(parents=True, exist_ok=True)

    if args.wine:
        # A Windows process must be given Windows paths.
        out_for_app = _to_windows_path(out_dir)
        data_for_app = _to_windows_path(data_root)
        config_for_app = _to_windows_path(config_root)
    else:
        out_for_app = str(out_dir)
        data_for_app = str(data_root)
        config_for_app = str(config_root)

    command = [
        *_build_command(args, exe),
        "--no-window",
        "--data-root",
        data_for_app,
        "--config-root",
        config_for_app,
    ]

    env = _env_for(args, bundle)
    print(f"launching: {' '.join(command)}")

    process = subprocess.Popen(
        command,
        cwd=str(bundle),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )

    # Drain the output into a file: a pipe that nobody reads fills up and the
    # bundle would then block on its own logging.
    log_path = bundle / "vydrill-job-probe.log"
    log_file = log_path.open("wb")
    pump = threading.Thread(
        target=_pump,
        args=(process.stdout, log_file),
        daemon=True,
    )
    pump.start()

    failures: list[str] = []
    try:
        address = _read_lock(data_root, args.start_timeout)
        if address is None:
            print("FAIL: the bundle did not publish its bridge address")
            print(f"--- output ({log_path}) ---")
            print(log_path.read_text(errors="replace")[-4000:])
            return 1
        port, token = address
        print(f"bridge listening on port {port}")

        health = _request(port, token, "diagnostics.health")
        payload = health.get("payload", health)
        binaries = payload.get("binaries", {})
        javascript = payload.get("javascript", {})
        print(f"  ffmpeg/ffprobe healthy: {binaries.get('healthy')}")
        print(f"  javascript runtime:     {javascript.get('name')} {javascript.get('version')}")
        print(f"  challenge solver:       {javascript.get('solver_package')}")
        if not binaries.get("healthy"):
            failures.append("the bundle reports unhealthy FFmpeg/FFprobe binaries")
        if not javascript.get("available"):
            failures.append("the bundle reports no JavaScript runtime")
        if not javascript.get("solver_available"):
            failures.append("the bundle reports no challenge solver")

        created = _request(
            port,
            token,
            "job.create",
            {
                "config": {
                    "url": args.url,
                    "output_dir": out_for_app,
                    "filename_template": "{title}.{ext}",
                    "overwrite": "overwrite",
                }
            },
        )
        if not created.get("ok"):
            print(f"FAIL: the bridge refused the job: {created}")
            return 1
        job = created.get("payload", {}).get("job", {})
        job_id = created.get("payload", {}).get("job_id") or job.get("id")
        print(f"job {job_id} created")

        deadline = time.time() + args.timeout
        state = ""
        last_state = ""
        while time.time() < deadline:
            answer = _request(port, token, "job.get", {"job_id": job_id})
            body = answer.get("payload", {})
            current = body.get("job", {})
            state = current.get("state", "")
            if state != last_state:
                print(f"  state: {state}")
                last_state = state
            if state in TERMINAL_STATES:
                break
            time.sleep(2)

        answer = _request(port, token, "job.get", {"job_id": job_id})
        body = answer.get("payload", {})
        current = body.get("job", {})
        state = current.get("state", "")
        outputs = body.get("outputs", [])

        print(f"\njob state: {state}")
        print(f"job title: {current.get('title')!r}")
        if current.get("error_code"):
            print(f"error code:    {current.get('error_code')}")
        if current.get("error_message"):
            print(f"error message: {current.get('error_message')}")

        if state != "COMPLETED":
            failures.append(f"the job ended in {state!r} instead of COMPLETED")
        if current.get("error_message"):
            failures.append(f"the job reported an error: {current.get('error_message')}")

        for output in outputs:
            path = output.get("path") or ""
            size = output.get("size_bytes") or 0
            print(f"output: {path} ({size} bytes)")

        # Verify the media on disk, not just in the database.
        produced = []
        for entry in sorted(out_dir.rglob("*")):
            if entry.is_file() and entry.suffix.lower() not in {".part", ".ytdl"}:
                produced.append(entry)
        if not produced:
            failures.append("no media file was written to the output folder")
        for entry in produced:
            size = entry.stat().st_size
            print(f"file: {entry} ({size} bytes)")
            if size < 1024:
                failures.append(f"{entry.name} is suspiciously small ({size} bytes)")

        if args.expect_title:
            titles = [current.get("title") or ""]
            titles += [entry.stem for entry in produced]
            if not any(args.expect_title.lower() in title.lower() for title in titles):
                failures.append(
                    f"no output carries the expected title {args.expect_title!r} "
                    f"(got {titles!r})"
                )
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        failures.append(f"the bridge could not be reached: {exc}")
    finally:
        _terminate(process)
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
        pump.join(timeout=5)
        log_file.close()

    print()
    if failures:
        print("RESULT: FAIL")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
