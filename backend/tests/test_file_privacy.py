"""Tests for the file-privacy helper.

The lock file carries the bridge token, which authorises the local command
API, and the diagnostic log carries the paths of everything the user has
downloaded.  The helper is what keeps those files away from the other users
of the machine, and the two platforms need different work for it: a
permission mode on POSIX, an access control list on Windows.
"""

from __future__ import annotations

import sys
from pathlib import Path

from vydrill_engine.platform.file_privacy import dacl_sddl, restrict_to_owner


def test_a_file_is_made_private(tmp_path: Path) -> None:
    """The helper reports that the file is private afterwards."""
    path = tmp_path / "secret.txt"
    path.write_text("a token", encoding="utf-8")

    assert restrict_to_owner(path) is True


def test_the_owner_can_still_read_the_file(tmp_path: Path) -> None:
    """Making a file private must not lock its owner out of it."""
    path = tmp_path / "secret.txt"
    path.write_text("a token", encoding="utf-8")

    restrict_to_owner(path)

    assert path.read_text(encoding="utf-8") == "a token"


def test_other_users_are_locked_out(tmp_path: Path) -> None:
    """The file must not be readable by anybody else on the machine."""
    path = tmp_path / "secret.txt"
    path.write_text("a token", encoding="utf-8")

    restrict_to_owner(path)

    if sys.platform == "win32":
        sddl = dacl_sddl(path)
        assert sddl is not None
        # WD is Everybody, BU is the Built-in Users group and AU is
        # Authenticated Users — the three groups that would let any other
        # person on the machine read the file.
        for everyone in ("WD", "BU", "AU"):
            assert f";;;{everyone})" not in sddl, f"the file is shared: {sddl}"
        return

    assert path.stat().st_mode & 0o077 == 0


def test_there_is_no_access_control_list_on_posix(tmp_path: Path) -> None:
    """The access control list is a Windows idea."""
    path = tmp_path / "secret.txt"
    path.write_text("a token", encoding="utf-8")

    if sys.platform == "win32":
        assert dacl_sddl(path) is not None
    else:
        assert dacl_sddl(path) is None


def test_a_file_that_does_not_exist_is_reported(tmp_path: Path) -> None:
    """A missing file cannot be made private, and that is not a crash."""
    assert restrict_to_owner(tmp_path / "nowhere.txt") is False
