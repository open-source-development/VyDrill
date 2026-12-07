"""Tests for the single-instance guard and the GTK self-heal."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from vydrill_desktop.single_instance import InstanceLock, acquire
from vydrill_engine.platform.file_privacy import dacl_sddl


def test_the_first_launch_takes_the_lock(tmp_path: Path) -> None:
    lock = acquire(tmp_path)
    assert lock.held is True
    assert lock.is_held_by_another is False
    assert (tmp_path / "vydrill.lock").is_file()


def test_a_second_launch_does_not_take_the_lock(tmp_path: Path) -> None:
    """The second copy must be refused, not allowed to open a second window."""
    first = acquire(tmp_path)
    assert first.held is True

    second = acquire(tmp_path)
    assert second.held is False
    assert second.is_held_by_another is True
    assert second.existing_pid == os.getpid()


def test_releasing_the_lock_lets_the_next_launch_start(tmp_path: Path) -> None:
    first = acquire(tmp_path)
    first.release()

    second = acquire(tmp_path)
    assert second.held is True


def test_a_lock_left_by_a_dead_process_is_taken_over(tmp_path: Path) -> None:
    """A process that was killed cannot clean up after itself.

    The lock file survives, but the process behind it does not, so the next
    launch must not be blocked by it.
    """
    path = tmp_path / "vydrill.lock"
    # A pid that cannot be running: the process id 0 is never a user process.
    path.write_text(json.dumps({"pid": 0}), encoding="utf-8")

    lock = acquire(tmp_path)
    assert lock.held is True
    assert lock.is_held_by_another is False


def test_a_bare_pid_lock_file_is_still_understood(tmp_path: Path) -> None:
    """A lock file written by an older version holds a plain process id."""
    path = tmp_path / "vydrill.lock"
    path.write_text(str(os.getpid()), encoding="utf-8")

    lock = acquire(tmp_path)
    assert lock.held is False
    assert lock.existing_pid == os.getpid()


def test_the_lock_records_the_bridge_address(tmp_path: Path) -> None:
    """A second copy needs to know where to ask for the window to be raised."""
    lock = acquire(tmp_path)
    lock.publish_bridge(4242, "the-token")

    second = acquire(tmp_path)
    assert second.existing_pid == os.getpid()
    assert second.existing_port == 4242
    assert second.existing_token == "the-token"


def test_the_lock_file_is_not_world_readable(tmp_path: Path) -> None:
    """The lock file carries the bridge token, so it must be private."""
    lock = acquire(tmp_path)
    lock.publish_bridge(4242, "the-token")

    path = tmp_path / "vydrill.lock"
    if sys.platform == "win32":
        # Windows has no permission bits: the file mode says nothing, and
        # the access control list is what keeps the file private.
        sddl = dacl_sddl(path)
        assert sddl is not None, "the access control list could not be read"
        assert "FA" in sddl, f"the owner must keep full access: {sddl}"
        for everyone in ("WD", "BU", "AU"):
            assert f";;;{everyone})" not in sddl, (
                f"the file is shared with everybody: {sddl}"
            )
        return

    mode = path.stat().st_mode
    assert mode & 0o077 == 0, "the lock file must not be readable by other users"


def test_a_missing_data_root_is_created(tmp_path: Path) -> None:
    root = tmp_path / "does-not-exist-yet"
    lock = acquire(root)
    assert lock.held is True
    assert root.is_dir()


def test_the_lock_is_released_on_close(tmp_path: Path) -> None:
    """A context manager keeps the release out of the caller's hands."""
    lock = acquire(tmp_path)
    assert (tmp_path / "vydrill.lock").exists()

    lock.release()
    assert not (tmp_path / "vydrill.lock").exists()


def test_the_instance_lock_defaults_to_not_held(tmp_path: Path) -> None:
    lock = InstanceLock(path=tmp_path / "vydrill.lock")
    assert lock.held is False
    assert lock.is_held_by_another is False


def test_the_lock_records_the_windowless_mode(tmp_path: Path) -> None:
    """A windowless holder must be recognisable to the next launch."""
    first = acquire(tmp_path, no_window=True)
    assert first.no_window is True

    second = acquire(tmp_path)
    assert second.existing_no_window is True
    assert second.existing_pid == os.getpid()


def test_a_windowed_holder_is_reported_as_such(tmp_path: Path) -> None:
    """The default holder has a window, and the next launch sees that."""
    first = acquire(tmp_path)
    first.publish_bridge(4242, "the-token")

    second = acquire(tmp_path)
    assert second.existing_no_window is False


def test_the_windowless_mode_survives_the_bridge_publication(
    tmp_path: Path,
) -> None:
    """Publishing the bridge rewrites the lock file and keeps the flag."""
    first = acquire(tmp_path, no_window=True)
    first.publish_bridge(4242, "the-token")

    second = acquire(tmp_path)
    assert second.existing_no_window is True
    assert second.existing_port == 4242
