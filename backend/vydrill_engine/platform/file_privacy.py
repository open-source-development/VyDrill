"""Keeping files that carry secrets away from the other users of the machine.

Some files in the data root hold a secret: the single-instance lock carries
the token that authorises the local command API, and the log file carries
the paths of everything the user has downloaded.  On POSIX that is a matter
of the file mode — ``0o600`` and the file belongs to its owner alone.

Windows has no such thing.  The mode that :func:`os.open` is given is
ignored there, and the file inherits the access control list of the folder
it was created in.  On a shared machine that list may let other users read
the file, so the list is replaced with one that names only the current user,
the local system account and the administrators.

The two platforms are therefore handled by one function with two very
different implementations, and the difference is not hidden from the
callers: :func:`restrict_to_owner` reports whether it managed to make the
file private.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: The mode a file that carries a secret gets on POSIX.
OWNER_ONLY = 0o600

#: TOKEN_QUERY — the right to read the identity of the current user.
_TOKEN_QUERY = 0x0008

#: TokenUser — the user identity that is asked for.
_TOKEN_USER = 1

#: SDDL_REVISION_1 — the only revision of the security descriptor syntax.
_SDDL_REVISION_1 = 1

#: SE_FILE_OBJECT — the object is a file.
_SE_FILE_OBJECT = 1

#: DACL_SECURITY_INFORMATION — the access control list is what is set.
_DACL_SECURITY_INFORMATION = 0x00000004


def restrict_to_owner(path: Path) -> bool:
    """Make *path* accessible to its owner alone.

    On POSIX the file mode is set to ``0o600``.  On Windows the access
    control list is replaced with one that names only the current user, the
    local system account and the administrators — the two accounts that can
    read any file on the machine anyway.

    The file keeps full access for its owner in every case, so a failure
    here never locks the application out of its own data.

    Args:
        path: The file to protect. It must already exist.

    Returns:
        Whether the file is private afterwards.  A ``False`` means the
        platform refused the change — the file is still usable, but its
        confidentiality is no longer guaranteed.
    """
    if sys.platform == "win32":
        return _restrict_to_owner_windows(path)
    try:
        path.chmod(OWNER_ONLY)
    except OSError:
        return False
    return True


def dacl_sddl(path: Path) -> str | None:
    """The access control list of *path*, written as SDDL.

    The security descriptor language is the text form Windows uses to name
    the accounts a file is shared with, so it can be read by a person — and
    it is what the tests use to check that the file really is private.

    Args:
        path: The file to describe.

    Returns:
        The list in SDDL form, or ``None`` on platforms that have no access
        control lists or when the list cannot be read.
    """
    if sys.platform != "win32":
        return None
    return _dacl_sddl_windows(path)


def _restrict_to_owner_windows(path: Path) -> bool:
    """Replace the access control list of *path* with a private one."""
    if sys.platform != "win32":
        return False

    import ctypes

    user_sid = _current_user_sid()
    if user_sid is None:
        return False

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # Explicit well-known SIDs: SY = LocalSystem, BA = Built-in Administrators.
    # Using the numeric form is safer than the alias because some Windows
    # installations (and Wine) don't expand the alias.
    sddl = f"D:P(A;;FA;;;{user_sid})(A;;FA;;;S-1-5-18)(A;;FA;;;S-1-5-32-544)"

    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
    ):
        return False
    try:
        # ``SetFileSecurityW`` takes a full security descriptor and applies
        # its DACL *and* its control flags (including SE_DACL_PROTECTED).
        status = advapi32.SetFileSecurityW(
            ctypes.c_wchar_p(str(path)),
            _DACL_SECURITY_INFORMATION,
            descriptor,
        )
        return status != 0
    finally:
        kernel32.LocalFree(descriptor)


def _dacl_sddl_windows(path: Path) -> str | None:
    """Read the access control list of *path* back as SDDL."""
    if sys.platform != "win32":
        return None

    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    descriptor = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        ctypes.c_wchar_p(str(path)),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        None,
        None,
        ctypes.byref(descriptor),
    )
    if status != 0 or not descriptor:
        return None
    try:
        text = ctypes.c_wchar_p()
        length = wintypes.ULONG()
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor,
            _SDDL_REVISION_1,
            _DACL_SECURITY_INFORMATION,
            ctypes.byref(text),
            ctypes.byref(length),
        ):
            return None
        try:
            return text.value
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel32.LocalFree(descriptor)


def _current_user_sid() -> str | None:
    """The SID of the user running this process, in its string form."""
    if sys.platform != "win32":
        return None

    import ctypes
    from ctypes import wintypes

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _TokenUser(ctypes.Structure):
        _fields_ = [("User", _SidAndAttributes)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # The argument and return types are declared, so that a 64-bit handle is
    # not truncated to 32 bits on the way in or out.
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_wchar_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
    ):
        return None
    try:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(
            token, _TOKEN_USER, None, 0, ctypes.byref(needed)
        )
        if needed.value == 0:
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(
            token, _TOKEN_USER, buffer, needed, ctypes.byref(needed)
        ):
            return None
        token_user = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents
        sid_text = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(
            token_user.User.Sid, ctypes.byref(sid_text)
        ):
            return None
        try:
            return sid_text.value
        finally:
            kernel32.LocalFree(ctypes.cast(sid_text, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)
