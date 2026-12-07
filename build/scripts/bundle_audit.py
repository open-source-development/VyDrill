#!/usr/bin/env python3
"""
Platform and architecture purity checks for a PyInstaller bundle.

A shipped bundle must contain only binaries that the target platform can
actually load.  Two classes of defect are caught here:

* **Foreign platform** — a Windows PE file inside a Linux bundle (or an ELF
  file inside a Windows bundle).  Such a file can never be loaded; it is
  dead weight, and when it happens to be 64-bit it also makes a 32-bit
  artefact fail an architecture-purity audit.
* **Foreign architecture** — a 64-bit binary inside an i386 bundle.  Loading
  one of those fails with ``Bad format. (0x8007000B)`` on Windows and with
  ``wrong ELF class`` on Linux.  On macOS the same defect is an x86_64
  Mach-O inside an arm64 bundle (or the other way round), which the loader
  refuses with ``mach-o file, but is an incompatible architecture``.

The checks are used as *build gates*: a bundle that contains a foreign
binary is rejected instead of being packaged and signed.
"""

from __future__ import annotations

import argparse
import struct
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

__all__ = [
    "assert_platform_purity",
    "describe",
    "find_foreign_architecture_binaries",
    "find_foreign_platform_binaries",
    "is_64bit_binary",
    "is_elf_binary",
    "is_macho_binary",
    "is_pe_binary",
    "macho_architectures",
]


#: Suffixes of files that can plausibly hold a native binary.  Only these
#: are handed to ``file``; running it over every file of a bundle (which
#: holds thousands of Python modules) is needlessly slow.
_BINARY_SUFFIXES = frozenset(
    {
        ".dll",
        ".exe",
        ".dylib",
        ".so",
        ".jar",
        ".ocx",
        ".sys",
        ".node",
        ".pyd",
        ".bin",
        ".a",
        ".lib",
    }
)


#: The ELF magic number.
_ELF_MAGIC = b"\x7fELF"

#: Mach-O header magics, mapped to the byte order of the header.
_MACHO_MAGICS = {
    b"\xcf\xfa\xed\xfe": ("<", 64),  # MH_MAGIC_64 (little endian, 64-bit)
    b"\xce\xfa\xed\xfe": ("<", 32),  # MH_MAGIC (little endian, 32-bit)
    b"\xfe\xed\xfa\xcf": (">", 64),  # MH_MAGIC_64 (big endian, 64-bit)
    b"\xfe\xed\xfa\xce": (">", 32),  # MH_MAGIC (big endian, 32-bit)
}

#: The magic numbers of a *universal* binary, mapped to the byte order of
#: the header and the size of one ``fat_arch`` entry.
_MACHO_FAT_MAGICS = {
    b"\xca\xfe\xba\xbe": (">", 20),  # FAT_MAGIC
    b"\xbe\xba\xfe\xca": ("<", 20),  # FAT_CIGAM
    b"\xca\xfe\xba\xbf": (">", 32),  # FAT_MAGIC_64
    b"\xbf\xba\xfe\xca": ("<", 32),  # FAT_CIGAM_64
}

#: The CPU types the audit knows.
_MACHO_CPU_TYPES = {
    0x01000007: "x86_64",
    0x0100000C: "arm64",
    7: "i386",
}

#: The PE machine types the audit knows.
_PE_MACHINES = {
    0x014C: "i386",
    0x8664: "x86_64",
    0xAA64: "arm64",
}

#: The ELF machine types the audit knows.
_ELF_MACHINES = {
    3: "i386",
    62: "x86_64",
    183: "arm64",
}

#: The first four bytes of every native binary format the audit knows.
#: Used by the pre-filter to recognise extension-less executables
#: (e.g. ``Contents/MacOS/vydrill``) on every platform.
_BINARY_MAGICS = frozenset(
    {
        b"MZ",           # PE (DOS stub)
        b"\x7fELF",      # ELF
        b"\xcf\xfa\xed\xfe",  # MH_MAGIC_64
        b"\xce\xfa\xed\xfe",  # MH_MAGIC
        b"\xfe\xed\xfa\xcf",  # MH_MAGIC_64 (big endian)
        b"\xfe\xed\xfa\xce",  # MH_MAGIC (big endian)
        b"\xca\xfe\xba\xbe",  # FAT_MAGIC
        b"\xbe\xba\xfe\xca",  # FAT_CIGAM
        b"\xca\xfe\xba\xbf",  # FAT_MAGIC_64
        b"\xbf\xba\xfe\xca",  # FAT_CIGAM_64
    }
)


class _BinaryHeader(NamedTuple):
    """What the first bytes of a binary say about it."""

    #: ``"pe"``, ``"elf"``, ``"macho"`` or ``""`` when the file is not a
    #: binary format the audit knows.
    kind: str
    #: 32 or 64, or 0 when the file carries no such information.
    bits: int
    #: The architecture the file was built for (``x86_64``, ``arm64``, …).
    arch: str
    #: The architectures a universal binary carries.
    architectures: frozenset[str]


def _read_header(path: Path | str) -> _BinaryHeader:
    """Read the format, width and architecture out of a binary's header.

    The header is read directly instead of shelling out to ``file``, because
    ``file`` is a POSIX utility that is not installed on a Windows build
    machine — and a build gate that cannot recognise a foreign binary is
    worse than no gate at all: it passes defective bundles silently.
    """
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(64)
    except OSError:
        return _BinaryHeader("", 0, "", frozenset())

    if len(head) < 4:
        return _BinaryHeader("", 0, "", frozenset())

    magic = head[:4]

    if magic == _ELF_MAGIC:
        if len(head) < 20:
            return _BinaryHeader("", 0, "", frozenset())
        # EI_CLASS: 1 is 32-bit, 2 is 64-bit.
        bits = 64 if head[4] == 2 else 32
        machine = struct.unpack_from("<H", head, 18)[0]
        return _BinaryHeader("elf", bits, _ELF_MACHINES.get(machine, ""), frozenset())

    if magic[:2] == b"MZ":
        return _read_pe_header(path, head)

    thin = _MACHO_MAGICS.get(magic)
    if thin is not None:
        endian, bits = thin
        if len(head) < 8:
            return _BinaryHeader("", 0, "", frozenset())
        cpu = struct.unpack_from(f"{endian}I", head, 4)[0]
        arch = _MACHO_CPU_TYPES.get(cpu, "")
        return _BinaryHeader("macho", bits, arch, frozenset({arch} if arch else ()))

    fat = _MACHO_FAT_MAGICS.get(magic)
    if fat is not None:
        return _read_fat_macho_header(path, head)

    return _BinaryHeader("", 0, "", frozenset())


def _read_pe_header(path: Path | str, head: bytes) -> _BinaryHeader:
    """Read a PE file's header — the width lives in the optional header."""
    if len(head) < 0x40:
        return _BinaryHeader("", 0, "", frozenset())
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0x3C)
            raw = handle.read(4)
            if len(raw) < 4:
                return _BinaryHeader("", 0, "", frozenset())
            offset = struct.unpack("<I", raw)[0]
            if not 0 < offset < 0x1000:
                return _BinaryHeader("", 0, "", frozenset())
            handle.seek(offset)
            signature = handle.read(4)
            if signature != b"PE\0\0":
                return _BinaryHeader("", 0, "", frozenset())
            coff = handle.read(20)
            if len(coff) < 20:
                return _BinaryHeader("", 0, "", frozenset())
            machine = struct.unpack_from("<H", coff, 0)[0]
            optional_size = struct.unpack_from("<H", coff, 16)[0]
            optional = handle.read(2)
            if len(optional) < 2:
                return _BinaryHeader("pe", 0, _PE_MACHINES.get(machine, ""), frozenset())
            # 0x10B is PE32, 0x20B is PE32+ (the 64-bit variant).
            magic = struct.unpack("<H", optional)[0]
            bits = 64 if magic == 0x20B else 32
            if optional_size == 0:
                # An object file carries no optional header; the width is
                # then implied by the machine type.
                bits = 64 if machine == 0xAA64 else 32
    except OSError:
        return _BinaryHeader("", 0, "", frozenset())

    arch = _PE_MACHINES.get(machine, "")
    return _BinaryHeader("pe", bits, arch, frozenset({arch} if arch else ()))


def _read_fat_macho_header(path: Path | str, head: bytes) -> _BinaryHeader:
    """Read the architectures a universal (fat) Mach-O binary carries."""
    fat = _MACHO_FAT_MAGICS.get(head[:4])
    if fat is None or len(head) < 8:
        return _BinaryHeader("", 0, "", frozenset())
    endian, entry_size = fat
    count = struct.unpack_from(f"{endian}I", head, 4)[0]
    if count > 32:
        return _BinaryHeader("", 0, "", frozenset())
    try:
        with Path(path).open("rb") as handle:
            handle.seek(8)
            found: set[str] = set()
            for _ in range(count):
                entry = handle.read(entry_size)
                if len(entry) < 4:
                    break
                cpu = struct.unpack_from(f"{endian}i", entry, 0)[0]
                arch = _MACHO_CPU_TYPES.get(cpu)
                if arch:
                    found.add(arch)
    except OSError:
        return _BinaryHeader("", 0, "", frozenset())
    if not found:
        return _BinaryHeader("", 0, "", frozenset())
    return _BinaryHeader("macho", 64, "", frozenset(found))


def describe(path: Path | str) -> str:
    """Return a human-readable description of *path*.

    ``file(1)`` is used when it is installed, because its wording is the one
    a reader expects.  When it is not — the normal case on a Windows build
    machine — the description is derived from the header instead.  The
    *decision* never depends on this function: the audit reads the headers
    itself, so a missing ``file`` cannot make it pass a defective bundle.
    """
    try:
        result = subprocess.run(
            ["file", "-b", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return _describe_header(_read_header(path))


def _describe_header(header: _BinaryHeader) -> str:
    """Describe a binary from its header, in ``file``'s wording."""
    if not header.kind:
        return ""
    if header.kind == "pe":
        flavour = "PE32+" if header.bits == 64 else "PE32"
        arch = header.arch or "unknown"
        return f"{flavour} executable ({arch})"
    if header.kind == "elf":
        arch = header.arch or "unknown"
        return f"ELF {header.bits}-bit LSB shared object, {arch}"
    if header.architectures:
        names = ", ".join(sorted(header.architectures))
        return f"Mach-O universal binary with {len(header.architectures)} architectures: [{names}]"
    arch = header.arch or "unknown"
    return f"Mach-O {header.bits}-bit {arch} executable"


def is_pe_binary(path: Path | str) -> bool:
    """True when *path* is a Windows PE (``.dll`` / ``.exe``) file."""
    return _read_header(path).kind == "pe"


def is_elf_binary(path: Path | str) -> bool:
    """True when *path* is an ELF file."""
    return _read_header(path).kind == "elf"


def is_macho_binary(path: Path | str) -> bool:
    """True when *path* is a Mach-O file (the macOS executable format)."""
    return _read_header(path).kind == "macho"


def macho_architectures(path: Path | str) -> set[str]:
    """Return the CPU architectures a Mach-O file carries.

    A thin binary carries exactly one; a universal binary carries several
    and is loadable on every one of them, so it is never a defect.
    """
    header = _read_header(path)
    if header.kind != "macho":
        return set()
    return set(header.architectures)


def is_64bit_binary(path: Path | str) -> bool:
    """True when *path* is a 64-bit PE, ELF or Mach-O binary."""
    return _read_header(path).bits == 64


def _is_binary_candidate(path: Path) -> bool:
    """Cheap pre-filter: could this file hold a native binary at all?

    The filter only uses the *name* of the file and, for the rare
    extension-less file, its first four bytes — so it is cheap and cannot
    depend on an external utility.  A bundle holds thousands of Python
    modules; reading the header of every one of them would be needlessly
    slow.

    The executable-bit heuristic is deliberately **not** used: Windows has
    no such bit, and a macOS bundle's main executable
    (``Contents/MacOS/vydrill``) carries no suffix either.  A gate that
    only sees the files of the host it runs on would miss exactly the
    binaries it is meant to catch.
    """
    name = path.name
    if not name:
        return False
    suffix = path.suffix.lower()
    if suffix in _BINARY_SUFFIXES:
        return True
    # Versioned shared objects: ``libfoo.so.1.2.3``
    if ".so" in name.lower():
        return True
    if suffix:
        return False
    # An extension-less file may still be a native binary.
    try:
        with path.open("rb") as handle:
            head = handle.read(4)
    except OSError:
        return False
    return head in _BINARY_MAGICS


def _iter_binary_candidates(root: Path):
    for path in sorted(root.rglob("*")):
        if path.is_file() and _is_binary_candidate(path):
            yield path


def find_foreign_platform_binaries(
    root: Path,
    platform: str,
    allow: tuple[str, ...] = (),
) -> list[tuple[str, str]]:
    """Return the binaries in *root* that belong to another platform.

    *platform* is ``"linux"`` (Windows and macOS binaries are foreign),
    ``"windows"`` (ELF and macOS binaries are foreign) or ``"macos"`` (both
    ELF and PE are foreign).  A path is returned as
    ``(relative_path, file_description)``.

    *allow* lists relative paths that are known to be correct and are
    therefore not reported.
    """
    if platform not in ("linux", "windows", "macos"):
        raise ValueError(f"unknown platform: {platform!r}")

    found: list[tuple[str, str]] = []
    for path in _iter_binary_candidates(root):
        rel = path.relative_to(root).as_posix()
        if rel in allow:
            continue
        header = _read_header(path)
        desc = _describe_header(header)
        if platform == "linux":
            foreign = header.kind in ("pe", "macho")
        elif platform == "windows":
            foreign = header.kind in ("elf", "macho")
        else:  # macos
            foreign = header.kind in ("pe", "elf")
        if foreign:
            found.append((rel, desc))
    return found


def find_foreign_architecture_binaries(
    root: Path,
    arch: str,
    allow: tuple[str, ...] = (),
) -> list[tuple[str, str]]:
    """Return the binaries in *root* that do not match *arch*.

    For an ``i386`` bundle that is every 64-bit PE or ELF binary: loading
    one of those fails with ``Bad format. (0x8007000B)`` on Windows and with
    ``wrong ELF class`` on Linux.  An ``amd64`` bundle has no such defect,
    so the function returns an empty list for it.

    For a macOS bundle the check is on the Mach-O CPU type: an ``arm64``
    bundle must not carry an x86_64 binary (or the other way round), and a
    universal binary satisfies both.
    """
    if arch not in ("i386", "amd64", "arm64", "x86_64"):
        return []

    found: list[tuple[str, str]] = []
    for path in _iter_binary_candidates(root):
        rel = path.relative_to(root).as_posix()
        if rel in allow:
            continue
        header = _read_header(path)
        desc = _describe_header(header)

        if arch == "i386":
            if header.kind in ("pe", "elf") and header.bits == 64:
                found.append((rel, desc))
            continue

        if header.kind != "macho":
            continue

        architectures = set(header.architectures)
        if not architectures:
            continue
        wanted = "x86_64" if arch in ("amd64", "x86_64") else "arm64"
        if wanted not in architectures:
            found.append((rel, desc))
    return found


def assert_platform_purity(
    root: Path,
    platform: str,
    arch: str = "",
    allow: tuple[str, ...] = (),
) -> None:
    """Raise ``SystemExit`` when the bundle at *root* is not pure.

    The message names every offending file so the cause can be fixed at the
    source instead of guessed at.
    """
    problems: list[str] = []

    foreign_platform = find_foreign_platform_binaries(root, platform, allow)
    for rel, desc in foreign_platform:
        problems.append(f"foreign {platform}-incompatible binary: {rel} ({desc})")

    if arch:
        foreign_arch = find_foreign_architecture_binaries(root, arch, allow)
        for rel, desc in foreign_arch:
            problems.append(f"64-bit binary in an {arch} bundle: {rel} ({desc})")

    if problems:
        listing = "\n".join(f"  - {p}" for p in problems)
        raise SystemExit(
            f"error: the bundle at {root} is not platform-pure:\n{listing}\n"
            f"  hint: remove the offending files in the build script before packaging"
        )


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Check a PyInstaller bundle for platform/architecture purity")
    parser.add_argument("--root", required=True, type=Path, help="Root of the extracted bundle")
    parser.add_argument("--platform", required=True, choices=["linux", "windows", "macos"], help="Target platform")
    parser.add_argument(
        "--arch",
        default="",
        choices=["", "amd64", "i386", "arm64"],
        help="Target architecture (empty = no arch check)",
    )
    parser.add_argument(
        "--allow", action="append", default=[], help="Relative paths of foreign binaries that are allowed (may repeat)"
    )
    args = parser.parse_args()

    try:
        assert_platform_purity(args.root, args.platform, arch=args.arch, allow=tuple(args.allow))
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 1

    print(f"OK: {args.root} is pure for {args.platform}/{args.arch or 'any'}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
