#!/usr/bin/env python3
"""
Collect WebKitGTK runtime for Linux self-contained bundles.

Copies the transitive closure of libwebkit2gtk-4.1.so.0 and
libjavascriptcoregtk-4.1.so.0 (or 4.0 fallback) into the PyInstaller
on-directory bundle's _internal/ folder, plus the typelibs into
_internal/gi_typelibs/.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


# Core system libraries that must NEVER be bundled (will break on different distros/versions)
CORE_SYSTEM_LIBS = {
    "libc.so.6", "libm.so.6", "libstdc++.so.6", "libgcc_s.so.1",
    "libpthread.so.0", "libdl.so.2", "librt.so.1", "libresolv.so.2",
    "ld-linux-x86-64.so.2", "ld-linux.so.2",
}

# Library roots to collect
LIBRARY_ROOTS = [
    ("libwebkit2gtk-4.1.so.0", "libjavascriptcoregtk-4.1.so.0"),
    ("libwebkit2gtk-4.0.so.0", "libjavascriptcoregtk-4.0.so.0"),
]

# Typelibs to collect
TYPELIB_PAIRS = [
    ("WebKit2", "4.1"),
    ("JavaScriptCore", "4.1"),
    ("WebKit2", "4.0"),
    ("JavaScriptCore", "4.0"),
]


def soname_of(path: Path) -> str:
    """Get the SONAME of a shared library via objdump."""
    try:
        out = subprocess.run(
            ["objdump", "-p", str(path)],
            capture_output=True, text=True, check=False
        ).stdout
        m = re.search(r"SONAME\s+(\S+)", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    return path.name


#: Library search roots, per architecture.  The i386 build looks in the
#: multiarch directory first so it never picks up the amd64 libraries.
LIBRARY_ROOTS_BY_ARCH = {
    "amd64": [
        "/usr/lib/x86_64-linux-gnu",
        "/lib/x86_64-linux-gnu",
        "/usr/lib",
        "/lib",
    ],
    "i386": [
        "/usr/lib/i386-linux-gnu",
        "/lib/i386-linux-gnu",
        "/usr/lib",
        "/lib",
    ],
}


def find_library(soname: str, target_arch: str = "amd64") -> Path | None:
    """Find a library by soname in standard search paths."""
    for d in LIBRARY_ROOTS_BY_ARCH.get(target_arch, LIBRARY_ROOTS_BY_ARCH["amd64"]):
        p = Path(d) / soname
        if p.exists():
            return p
    return None


def get_library_deps(path: Path) -> list[Path]:
    """Get immediate dependencies of a shared library via ldd."""
    try:
        out = subprocess.run(
            ["ldd", str(path)],
            capture_output=True, text=True, check=False
        ).stdout
        deps = []
        for line in out.splitlines():
            m = re.search(r"=>\s+(/\S+)", line)
            if m:
                deps.append(Path(m.group(1)))
        return deps
    except Exception:
        return []


def collect_closure(roots: list[Path]) -> dict[Path, str]:
    """
    Collect the transitive closure of libraries.
    Returns dict mapping source_path -> soname (for deduplication).
    """
    seen: set[Path] = set()
    result: dict[Path, str] = {}

    def walk(p: Path):
        real = p.resolve()
        if real in seen:
            return
        seen.add(real)
        soname = soname_of(real)
        if soname in CORE_SYSTEM_LIBS:
            return
        result[real] = soname
        for dep in get_library_deps(real):
            walk(dep)

    for r in roots:
        walk(r)
    return result


def collect_typelibs(target_arch: str = "amd64") -> list[Path]:
    """Find and return paths to WebKit2/JavaScriptCore typelibs."""
    typelibs = []
    for module, version in TYPELIB_PAIRS:
        try:
            import gi
            gi.require_version(module, version)
            from gi.repository import GIRepository
            repo = GIRepository.Repository()
            repo.require(module, version, GIRepository.RepositoryLoadFlags.LAZY)
            typelib_path = repo.get_typelib_path(module)
            if typelib_path and Path(typelib_path).exists():
                typelibs.append(Path(typelib_path))
        except Exception:
            pass

    # Fall back to the architecture's typelib directory when the introspection
    # repository does not know about the namespace (it happens when the
    # matching gir package is not installed for the running architecture).
    for module, version in TYPELIB_PAIRS:
        name = f"{module}-{version}.typelib"
        if any(t.name == name for t in typelibs):
            continue
        for d in LIBRARY_ROOTS_BY_ARCH.get(target_arch, []):
            candidate = Path(d) / "girepository-1.0" / name
            if candidate.exists():
                typelibs.append(candidate)
                break
    return typelibs


def main(bundle_dir: Path, target_arch: str = "amd64") -> int:
    """
    Collect WebKitGTK runtime into the bundle.

    Args:
        bundle_dir: Path to the PyInstaller onedir output (e.g., dist/installer-amd64/vydrill)
        target_arch: "amd64" or "i386"
    """
    internal = bundle_dir / "_internal"
    gi_typelibs = internal / "gi_typelibs"
    gi_typelibs.mkdir(parents=True, exist_ok=True)

    # Determine which WebKit version is available
    webkit_version = "4.1"
    roots = []
    for webkit, jsc in LIBRARY_ROOTS:
        w = find_library(webkit, target_arch)
        j = find_library(jsc, target_arch)
        if w and j:
            roots = [w, j]
            webkit_version = "4.1" if "4.1" in webkit else "4.0"
            print(f"Found WebKitGTK {webkit_version}: {w.name}, {j.name}")
            break

    if not roots:
        print("ERROR: No WebKitGTK runtime found on system", file=sys.stderr)
        return 1

    # Collect existing sonames in bundle
    existing_sonames = set()
    for f in internal.iterdir():
        m = re.match(r"^(lib.+?\.so\.\d+)", f.name)
        if m:
            existing_sonames.add(m.group(1))

    # Collect closure
    print("Collecting library closure...")
    closure = collect_closure(roots)
    print(f"  Closure size: {len(closure)} libraries")

    # Copy missing libraries
    copied = 0
    total_size = 0
    for src, soname in sorted(closure.items(), key=lambda x: x[1]):
        if soname in existing_sonames:
            continue
        dst = internal / soname
        if dst.exists():
            continue
        try:
            shutil.copy2(src, dst)
            dst.chmod(0o755)
            copied += 1
            total_size += src.stat().st_size
            print(f"  + {soname} ({src.stat().st_size / 1024 / 1024:.1f} MB)")
        except Exception as e:
            print(f"  WARNING: failed to copy {soname}: {e}")

    print(f"Copied {copied} libraries ({total_size / 1024 / 1024:.1f} MB)")

    # Collect and copy typelibs
    print("Collecting typelibs...")
    typelibs = collect_typelibs(target_arch)
    for t in typelibs:
        dst = gi_typelibs / t.name
        if not dst.exists():
            shutil.copy2(t, dst)
            print(f"  + {t.name}")

    print("Done.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <bundle_dir> [arch]", file=sys.stderr)
        sys.exit(1)
    sys.exit(main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "amd64"))