#!/usr/bin/env python3
"""Check that every ``architecture §X`` cross-reference resolves.

The public architecture document (``docs/ARCHITECTURE.md``) is the single
place where the section numbering is defined.  Source files, tests and
documentation cite those sections, so a section that is renamed or removed
without updating its references leaves the reader with a dead pointer.

This script extracts every section number that is defined in the document,
scans the tracked files for ``architecture §<number>`` references and fails
when a reference points at a section that does not exist.

Usage:
    python3 scripts/check_architecture_refs.py [--root <repository root>]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

DOCUMENT = Path("docs/ARCHITECTURE.md")
REFERENCE_RE = re.compile(r"architecture\s+§\s*(\d+(?:\.\d+)?)")
HEADING_RE = re.compile(r"^#{2,4}\s+(?:§\s*)?(\d+(?:\.\d+)?)\b", re.MULTILINE)

# Binary and generated files that are tracked but never contain prose.
SKIP_SUFFIXES = {
    ".apk",
    ".asc",
    ".crt",
    ".deb",
    ".docx",
    ".exe",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".keystore",
    ".msi",
    ".pdf",
    ".png",
    ".tar",
    ".tar.gz",
    ".tar.xz",
    ".whl",
    ".zip",
}


def defined_sections(document: Path) -> set[str]:
    text = document.read_text(encoding="utf-8")
    return set(HEADING_RE.findall(text))


def tracked_files(root: Path) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    paths = []
    for raw in out.stdout.decode().split("\0"):
        if not raw:
            continue
        path = root / raw
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        paths.append(path)
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root (defaults to the parent of this script's directory)",
    )
    args = parser.parse_args()
    root: Path = args.root.resolve()

    document = root / DOCUMENT
    if not document.is_file():
        print(f"ERROR: {DOCUMENT} is missing", file=sys.stderr)
        return 1

    sections = defined_sections(document)
    if not sections:
        print(f"ERROR: no section headings found in {DOCUMENT}", file=sys.stderr)
        return 1

    failures: list[str] = []
    references = 0
    for path in tracked_files(root):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for match in REFERENCE_RE.finditer(text):
            references += 1
            number = match.group(1)
            if number in sections:
                continue
            line = text.count("\n", 0, match.start()) + 1
            failures.append(f"{path.relative_to(root)}:{line}: §{number} is not defined in {DOCUMENT}")

    print(f"{references} cross-reference(s) checked against {len(sections)} architecture section(s)")
    if failures:
        print("", file=sys.stderr)
        for failure in failures:
            print(f"ERROR: {failure}", file=sys.stderr)
        return 1
    print("All architecture cross-references resolve.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
