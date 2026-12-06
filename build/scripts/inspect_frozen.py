#!/usr/bin/env python3
"""
Inspect the frozen payload of a PyInstaller bundle.

A shipped installer is a PyInstaller *onedir* bundle: the executable carries a
CArchive that holds the ``PYZ`` archive with the compiled Python modules.  The
plain ``_internal/`` tree is **dead weight** — the ``FrozenImporter`` resolves
a module from the PYZ first — so a source fix is only really shipped once it
is inside the PYZ.

This tool answers that question for an artefact that has already been built
and signed:

    # does the PYZ carry a module?
    python build/scripts/inspect_frozen.py bundle/vydrill.exe \\
        --module vydrill_desktop.window

    # does the PYZ carry a module that calls a given function?
    python build/scripts/inspect_frozen.py bundle/vydrill.exe \\
        --module webview.platforms.edgechromium --call _webview2_loader_platform

    # does the PYZ carry a module that mentions a name at all?
    python build/scripts/inspect_frozen.py bundle/vydrill.exe \\
        --module webview.platforms.edgechromium --name machine

Exit code 0 means the check passed, 1 means it did not, so the tool can be
used directly in a verification script.
"""

from __future__ import annotations

import argparse
import dis
import sys
import types
from pathlib import Path


def _load_pyz(exe: Path):
    """Return the ``ZlibArchiveReader`` of the PYZ inside a frozen exe."""
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(exe))
    if "PYZ.pyz" not in archive.toc:
        raise SystemExit(f"error: {exe} has no PYZ.pyz entry")
    return archive.open_embedded_archive("PYZ.pyz")


def _module_code(pyz, name: str):
    """Return the code object of *name* from the PYZ, or None."""
    try:
        return pyz.extract(name)
    except KeyError:
        return None


def _iter_code(code):
    """Yield *code* and every code object nested in it."""
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _iter_code(const)


#: The opcodes that load something that can be called.
_LOAD_OPS = ("LOAD_GLOBAL", "LOAD_ATTR", "LOAD_METHOD")


def _call_names(code) -> set[str]:
    """The names a code object calls (``foo()`` becomes ``foo``)."""
    names: set[str] = set()
    for nested in _iter_code(code):
        instructions = list(dis.get_instructions(nested))
        for index, instruction in enumerate(instructions):
            if not instruction.opname.startswith("CALL"):
                continue
            # Walk back to the instruction that put the callable on the stack.
            for previous in reversed(instructions[:index]):
                if previous.opname in _LOAD_OPS:
                    names.add(previous.argval)
                    break
                if previous.opname in ("LOAD_FAST", "LOAD_DEREF", "LOAD_CONST"):
                    break
    return names


def _all_names(code) -> set[str]:
    """Every global and attribute name the code object mentions."""
    names: set[str] = set()
    for nested in _iter_code(code):
        names.update(nested.co_names)
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path, help="The frozen executable of a PyInstaller bundle")
    parser.add_argument("--module", required=True, help="Dotted module name to look for in the PYZ")
    parser.add_argument("--call", action="append", default=[], help="The module must call this function")
    parser.add_argument("--name", action="append", default=[], help="The module must mention this name")
    parser.add_argument("--absent-call", action="append", default=[], help="The module must NOT call this function")
    parser.add_argument("--absent-name", action="append", default=[], help="The module must NOT mention this name")
    args = parser.parse_args(argv)

    if not args.exe.is_file():
        print(f"RESULT: FAIL\nexecutable not found: {args.exe}")
        return 1

    try:
        pyz = _load_pyz(args.exe)
    except SystemExit as e:
        print(f"RESULT: FAIL\n{e}")
        return 1

    code = _module_code(pyz, args.module)
    if code is None:
        print(f"RESULT: FAIL\nmodule '{args.module}' is not in the PYZ")
        return 1

    calls = _call_names(code)
    mentioned = _all_names(code)

    failures: list[str] = []

    for wanted in args.call:
        if wanted not in calls:
            failures.append(f"the module does not call '{wanted}'")
    for wanted in args.name:
        if wanted not in mentioned:
            failures.append(f"the module does not mention '{wanted}'")
    for unwanted in args.absent_call:
        if unwanted in calls:
            failures.append(f"the module still calls '{unwanted}'")
    for unwanted in args.absent_name:
        if unwanted in mentioned:
            failures.append(f"the module still mentions '{unwanted}'")

    print(f"MODULE: {args.module}")
    print(f"CALLS: {sorted(calls)}")
    print(f"MENTIONS: {sorted(mentioned)}")

    if failures:
        print("RESULT: FAIL")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
