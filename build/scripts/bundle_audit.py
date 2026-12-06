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
import subprocess
import sys
from pathlib import Path

__all__ = [
    "describe",
    "is_pe_binary",
    "is_elf_binary",
    "is_macho_binary",
    "is_64bit_binary",
    "macho_architectures",
    "find_foreign_platform_binaries",
    "find_foreign_architecture_binaries",
    "assert_platform_purity",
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


def describe(path: Path | str) -> str:
    """Return the ``file(1)`` description of *path* (empty when unknown)."""
    try:
        result = subprocess.run(
            ["file", "-b", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def _is_binary_candidate(path: Path) -> bool:
    """Cheap pre-filter: could this file hold a native binary at all?"""
    name = path.name
    if not name:
        return False
    suffix = path.suffix.lower()
    if suffix in _BINARY_SUFFIXES:
        return True
    # Versioned shared objects: ``libfoo.so.1.2.3``
    if ".so" in name.lower():
        return True
    # An extension-less file that carries the executable bit may be an ELF.
    if not suffix and path.is_file():
        try:
            if path.stat().st_mode & 0o111:
                return True
        except OSError:  # pragma: no cover - defensive
            return False
    return False


def is_pe_binary(path: Path | str) -> bool:
    """True when *path* is a Windows PE (``.dll`` / ``.exe``) file."""
    return "PE32" in describe(path)


def is_elf_binary(path: Path | str) -> bool:
    """True when *path* is an ELF file."""
    return "ELF" in describe(path)


def is_macho_binary(path: Path | str) -> bool:
    """True when *path* is a Mach-O file (the macOS executable format)."""
    return "Mach-O" in describe(path)


def macho_architectures(path: Path | str) -> set[str]:
    """Return the CPU architectures a Mach-O file carries.

    A thin binary carries exactly one; a universal binary carries several
    and is loadable on every one of them, so it is never a defect.
    """
    desc = describe(path)
    if "Mach-O" not in desc:
        return set()

    found: set[str] = set()
    if "universal binary" in desc:
        # ``Mach-O universal binary with 2 architectures: [x86_64:…] [arm64:…]``
        for name in ("x86_64", "arm64", "i386"):
            if f"[{name}:" in desc:
                found.add(name)
        return found

    for name in ("x86_64", "arm64", "i386"):
        if name in desc:
            found.add(name)
    return found


def is_64bit_binary(path: Path | str) -> bool:
    """True when *path* is a 64-bit PE or ELF binary.

    ``file`` spells the ELF classes ``ELF 64-bit`` and ``ELF 32-bit`` on
    modern binutils; older versions use ``ELF64``/``ELF32``.  Both spellings
    are accepted so the check cannot silently under-count.
    """
    desc = describe(path)
    return "PE32+" in desc or "ELF 64-bit" in desc or "ELF64" in desc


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
        rel = str(path.relative_to(root))
        if rel in allow:
            continue
        desc = describe(path)
        foreign = False
        if platform == "linux":
            foreign = "PE32" in desc or "Mach-O" in desc
        elif platform == "windows":
            foreign = "ELF" in desc or "Mach-O" in desc
        else:  # macos
            foreign = "PE32" in desc or "ELF" in desc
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
        rel = str(path.relative_to(root))
        if rel in allow:
            continue
        desc = describe(path)

        if arch == "i386":
            if "PE32+" in desc or "ELF 64-bit" in desc or "ELF64" in desc:
                found.append((rel, desc))
            continue

        if "Mach-O" not in desc:
            continue

        architectures = macho_architectures(path)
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
