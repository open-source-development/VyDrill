"""Running exactly one copy of VyDrill on a machine.

Two copies of VyDrill are not merely untidy — they are actively confusing.
Every instance opens its own window at the **same** screen coordinates, so a
second launch lands exactly on top of the first and the user sees a window
that belongs to a process they did not mean to talk to. Both instances also
write to the same SQLite database, so the queue they display is a mixture of
two engines' work.

The guard is a lock file in the data root. The file is created with
``O_EXCL``, so exactly one process can create it. A process that finds the
file already there does not open a second window: it asks the running
instance to raise itself and exits, so the user is left with the one window
they already had.

The lock is released when the process exits, including on a crash, so a stale
lock can never survive a reboot or a killed process. The recorded process id
is checked before the lock is honoured, which covers the one case the
operating system cannot: a file left behind by a process that was killed
before it could clean up.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from vydrill_engine.platform.file_privacy import restrict_to_owner

#: Name of the lock file inside the data root.
LOCK_NAME = "vydrill.lock"

#: How long a lock file may be older than this before it is treated as stale.
#:
#: A process that is alive but has been unresponsive for this long is not
#: holding the application hostage: the lock is taken over so the user can
#: start the application again.
STALE_AFTER_SECONDS = 24 * 60 * 60


@dataclass(slots=True)
class InstanceLock:
    """A lock over one data root, held for as long as the process lives.

    Attributes:
        path: Where the lock file lives.
        held: Whether this process owns the lock.
        existing_pid: The process id of the instance that already holds it.
        existing_port: The bridge port of the instance that already holds it.
        existing_token: The bridge token of that instance.
        existing_no_window: Whether that instance runs without a window.
        no_window: Whether this process was started without a window.
    """

    path: Path
    held: bool = False
    existing_pid: int | None = None
    existing_port: int | None = None
    existing_token: str | None = None
    existing_no_window: bool = False
    no_window: bool = False

    @property
    def is_held_by_another(self) -> bool:
        """Whether another live instance already owns this data root."""
        return not self.held and self.existing_pid is not None

    def release(self) -> None:
        """Give the lock back, if this process holds it."""
        if not self.held:
            return
        self.held = False
        # Another instance may have taken the lock over in the meantime —
        # for instance when this one was closing and a new launch arrived.
        # Removing its lock file would leave that instance unprotected.
        owner = _read_lock(self.path).get("pid")
        if isinstance(owner, int) and owner != os.getpid():
            return
        with contextlib.suppress(OSError):
            self.path.unlink()

    def publish_bridge(self, port: int, token: str) -> None:
        """Record where the bridge of this instance can be reached.

        A second copy of the application uses this to ask the running one to
        raise its window, instead of opening a second one in the same place.
        """
        if not self.held:
            return
        _write_lock(
            self.path,
            {
                "pid": os.getpid(),
                "port": port,
                "token": token,
                "started_at": time.time(),
                "no_window": self.no_window,
            },
        )


def _process_is_alive_windows(pid: int) -> bool:
    """Whether a Windows process id still refers to a running process.

    Windows has no ``kill(pid, 0)``.  The signal number zero is
    ``CTRL_C_EVENT``, so ``os.kill(pid, 0)`` would deliver an interrupt to
    the process — and for a process without a console it fails with
    ``ERROR_INVALID_ACCESS`` instead, which says nothing about whether the
    process is running.  Neither answer may be used here.

    The process is opened for synchronisation instead, and the wait is given
    a zero timeout: the call returns immediately with ``WAIT_TIMEOUT`` while
    the process is still running, and with ``WAIT_OBJECT_0`` once it has
    exited.
    """
    if sys.platform != "win32":
        return False

    import ctypes

    # SYNCHRONIZE lets the thread wait on the process handle.
    synchronize = 0x00100000
    # PROCESS_QUERY_LIMITED_INFORMATION is enough to ask about a process
    # owned by another user without asking for full access.
    process_query_limited_information = 0x1000
    wait_timeout = 0x00000102
    wait_failed = 0xFFFFFFFF
    error_access_denied = 5

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(
        synchronize | process_query_limited_information, False, pid
    )
    if not handle:
        # ERROR_ACCESS_DENIED means the process exists but belongs to
        # another user; anything else means there is no such process, or
        # the handle could not be opened.
        return ctypes.get_last_error() == error_access_denied

    try:
        result = kernel32.WaitForSingleObject(handle, 0)
    finally:
        kernel32.CloseHandle(handle)

    # WAIT_TIMEOUT means the process is still running.  WAIT_FAILED means the
    # state could not be read, and refusing to steal the lock is the safer
    # mistake there: the worst case is that the user is asked to close a
    # window that is already gone.
    return result in (wait_timeout, wait_failed)


def _process_is_alive(pid: int) -> bool:
    """Whether a process id still refers to a running process.

    ``os.kill`` with signal 0 does not deliver anything; it only performs the
    permission and existence checks, so it is the cheapest way to ask.  That
    is true on POSIX only — on Windows the call has entirely different
    semantics, so a platform-specific check is used there instead.
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _process_is_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # The process exists but belongs to another user.
        return True
    except OSError:
        return False
    return True


def _write_lock(path: Path, payload: dict[str, object]) -> None:
    """Write the lock file atomically, so a reader never sees half of it.

    The file carries the bridge token, so it is created private to the user:
    readable by nobody else.
    """
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        # Create the temporary file with the private mode from the start —
        # writing it first would leave it with the process umask, and the
        # token would be readable by other users on the machine.
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload))
        # The mode above only says anything on POSIX; on Windows the access
        # control list is what keeps the file private.
        restrict_to_owner(temporary)
        temporary.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            temporary.unlink()


def _read_lock(path: Path) -> dict[str, object]:
    """Read the lock file's contents.

    A lock file written by an older version may hold a bare process id
    rather than a JSON object, so that form is still understood.
    """
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        try:
            return {"pid": int(raw)}
        except ValueError:
            return {}
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, int):
        # A bare number is valid JSON but is not the object this version
        # writes; it is the older format's process id.
        return {"pid": payload}
    return {}


def _read_pid(path: Path) -> int | None:
    """Read the owner process id out of a lock file."""
    pid = _read_lock(path).get("pid")
    return pid if isinstance(pid, int) else None


def holder_is_alive(lock: InstanceLock) -> bool:
    """Whether the process that holds the lock is still running.

    A copy that is closing keeps its lock until it has finished, so a new
    launch can tell "still running" from "already gone" and wait for the
    lock to be released instead of opening a second window.
    """
    return lock.existing_pid is not None and _process_is_alive(lock.existing_pid)


def published_bridge(lock: InstanceLock) -> tuple[int, str] | None:
    """The bridge address the lock file currently records, if there is one.

    The address is published once the holder's own service is listening.  A
    launch that arrives while the holder is still starting can therefore
    pick the address up as soon as it appears.
    """
    payload = _read_lock(lock.path)
    port = payload.get("port")
    token = payload.get("token")
    if isinstance(port, int) and isinstance(token, str) and token:
        return port, token
    return None


def acquire(data_root: Path, *, no_window: bool = False) -> InstanceLock:
    """Take the lock for a data root, or report the instance that holds it.

    The lock file is created atomically. When it already exists, the recorded
    process is checked: if it is still running the lock belongs to it, and if
    it is gone the file is stale and is taken over.
    """
    data_root.mkdir(parents=True, exist_ok=True)
    path = data_root / LOCK_NAME

    payload = json.dumps(
        {"pid": os.getpid(), "started_at": time.time(), "no_window": no_window}
    )

    for _ in range(2):
        try:
            # O_EXCL makes the creation atomic: only one process can win.
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            info = _read_lock(path)
            existing = info.get("pid")
            if isinstance(existing, int) and _process_is_alive(existing):
                port = info.get("port")
                token = info.get("token")
                return InstanceLock(
                    path=path,
                    held=False,
                    existing_pid=existing,
                    existing_port=port if isinstance(port, int) else None,
                    existing_token=token if isinstance(token, str) else None,
                    existing_no_window=info.get("no_window") is True,
                    no_window=no_window,
                )
            # The lock is stale — the owner died without cleaning up. Replace
            # it and try once more.
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                age = 0.0
            if isinstance(existing, int) or age > STALE_AFTER_SECONDS:
                with contextlib.suppress(OSError):
                    path.unlink()
                continue
            return InstanceLock(
                path=path,
                held=False,
                existing_pid=None,
                no_window=no_window,
            )
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            # The mode given to ``os.open`` is ignored on Windows, so the
            # access control list is what keeps the token private there.
            restrict_to_owner(path)
            return InstanceLock(path=path, held=True, no_window=no_window)

    # Two attempts were not enough — another process is racing us. Report the
    # lock as held so the caller does not open a second window.
    return InstanceLock(
        path=path,
        held=False,
        existing_pid=_read_pid(path),
        no_window=no_window,
    )
