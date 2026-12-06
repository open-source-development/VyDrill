"""Filename sanitisation, templating and collision resolution.

Implements architecture §12.5 and defends against the path-traversal threat in
§16.1. The sanitiser is deliberately conservative: it strips control
characters, reserved Windows device names, and path separators, while keeping
meaningful Unicode intact.
"""

from __future__ import annotations

import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from ..domain.errors import PathTraversalError

#: Characters that are illegal in filenames on at least one supported OS.
_ILLEGAL_CHARS = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')

#: The longest a single path component may be, in **bytes**.
#:
#: ext4, APFS and NTFS all cap one file name at 255 bytes. The limit counts
#: bytes and not characters, so a title written in a non-Latin script — or one
#: full of emoji — uses two to four bytes per character and reaches the cap
#: far sooner than its length suggests. Counting characters is what made very
#: long titles fail to download with "File name too long".
MAX_COMPONENT_BYTES = 255

#: Bytes kept in reserve for the suffixes the toolchain appends to the stem
#: while a transfer is in flight:
#:
#: * yt-dlp writes ``<stem>.f137.mp4``, ``<stem>.mp4.part`` and ``<stem>.ytdl``;
#: * the engine writes ``<stem> (converted).mp4`` and ``<stem> (transcoded).mp4``;
#: * collision handling writes ``<stem> (1).mp4``.
#:
#: Reserving the space up front is what keeps a long-but-legal title from
#: turning into an illegal intermediate name.
SUFFIX_RESERVE_BYTES = 40

#: The longest an extension is allowed to be.
MAX_EXTENSION_BYTES = 12

#: The budget for the stem of a produced file name, in bytes.
STEM_BYTE_BUDGET = MAX_COMPONENT_BYTES - SUFFIX_RESERVE_BYTES - MAX_EXTENSION_BYTES

#: Windows reserved device names (case-insensitive, with or without extension).
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

#: Allowlisted template tokens.
TEMPLATE_TOKENS = {
    "title",
    "creator",
    "id",
    "date",
    "upload_date",
    "quality",
    "height",
    "ext",
    "index",
    "playlist",
    "uploader",
    "resolution",
}

_TEMPLATE_RE = re.compile(r"\{([a-z_]+)(?::([^{}]*))?\}")

#: Format specs that may be applied to a template token. The set is a strict
#: allowlist so that a user-authored template can never request an expensive
#: or unsafe operation (for example a 100-million-character padding).
_SAFE_FORMAT_RE = re.compile(r"^(?:0\d{1,4}d|0\d{1,4}|d|,|\d{1,4})$")


def truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate ``text`` so that it encodes to at most ``max_bytes`` bytes.

    The cut never splits a character: a multi-byte sequence that would be cut
    in half is dropped rather than left as an invalid fragment.
    """
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def sanitize_filename(
    name: str,
    *,
    max_bytes: int = STEM_BYTE_BUDGET,
    replacement: str = "_",
) -> str:
    """Return a filesystem-safe version of ``name``.

    Args:
        name: The raw name, typically source metadata.
        max_bytes: Maximum length of the returned **stem** in UTF-8 bytes. The
            extension is added on top of this budget, and the toolchain's own
            suffixes are reserved separately (see :data:`SUFFIX_RESERVE_BYTES`).
        replacement: Character used to replace illegal characters.

    Returns:
        A sanitised filename stem with no path separators or traversal, short
        enough for every supported filesystem to accept it.
    """
    if not name:
        return "untitled"

    # Strip any directory component — this is the traversal defence.
    name = name.replace("\\", "/").split("/")[-1]

    # Normalise while preserving meaningful characters.
    name = unicodedata.normalize("NFC", name)
    name = _ILLEGAL_CHARS.sub(replacement, name)

    # Collapse whitespace and trailing dots/spaces (illegal on Windows).
    name = re.sub(r"\s+", " ", name).strip()
    name = name.rstrip(". ")

    # Remove leading dots to prevent hidden files and ".." tricks.
    name = name.lstrip(".")

    if not name:
        return "untitled"

    stem, dot, ext = name.rpartition(".")
    if (dot and stem.upper() in _RESERVED_NAMES) or name.upper().split(".")[0] in _RESERVED_NAMES:
        name = f"{replacement}{name}"

    # Truncate the stem by bytes, never by characters.
    stem, dot, ext = name.rpartition(".")
    if dot and 0 < len(ext) <= MAX_EXTENSION_BYTES and ext.isalnum():
        name = f"{truncate_utf8(stem, max_bytes)}.{ext}"
    else:
        name = truncate_utf8(name, max_bytes)

    return name or "untitled"


def split_extension(name: str) -> tuple[str, str]:
    """Split a filename into ``(stem, extension)`` without the dot."""
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > MAX_EXTENSION_BYTES or not ext.isalnum():
        return name, ""
    return stem, ext.lower()


def stem_of(filename: str) -> str:
    """Return the stem of ``filename`` — the name without its extension.

    Only the final extension is removed, so a title that contains dots
    ("Episode 1.2.3") keeps all of its own dots.
    """
    stem, ext = split_extension(filename)
    return stem if ext else filename


def render_template(
    template: str,
    values: dict[str, str | int | float | None],
    *,
    fallback: str = "untitled",
) -> str:
    """Render a naming template using only allowlisted tokens.

    Unknown tokens and empty values render as an empty string so a
    user-authored template can never break a job or inject a stray
    ``untitled`` into the middle of a filename. If the result is empty
    overall, ``fallback`` is returned.

    A token may carry a constrained format spec — ``{index:02d}`` renders
    ``01``. Specs outside the allowlist are ignored and the raw value is
    used instead.
    """

    if not template:
        return fallback

    def _replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token not in TEMPLATE_TOKENS:
            return ""
        value = values.get(token)
        if value is None or value == "":
            return ""
        spec = match.group(2)
        if spec and _SAFE_FORMAT_RE.match(spec):
            try:
                return format(value, spec)
            except (TypeError, ValueError):
                return str(value)
        return str(value)

    rendered = _TEMPLATE_RE.sub(_replace, template)
    # Drop separators that lost their content, e.g. "Channel - " -> "Channel".
    rendered = re.sub(r"(?:\s*-\s*){2,}", " - ", rendered)
    rendered = re.sub(r"^\s*-\s*|\s*-\s*$", "", rendered)
    rendered = re.sub(r"\s{2,}", " ", rendered).strip()
    rendered = rendered.strip(" -_")

    if not rendered:
        return fallback
    return sanitize_filename(rendered)


def build_filename(
    template: str,
    *,
    title: str,
    ext: str,
    creator: str | None = None,
    source_key: str | None = None,
    upload_date: str | None = None,
    height: int | None = None,
    index: int | None = None,
    playlist: str | None = None,
) -> str:
    """Build a final output filename from a template and item metadata.

    The extension is appended once, after the template is rendered, so a
    template containing ``{ext}`` does not produce ``name.mp4.mp4``.
    """
    values: dict[str, str | int | float | None] = {
        "title": title,
        "creator": creator,
        "id": source_key,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "upload_date": upload_date,
        "quality": f"{height}p" if height else None,
        "height": height,
        "resolution": f"{height}p" if height else None,
        "ext": None,
        "index": index,
        "playlist": playlist,
        "uploader": creator,
    }
    stem = render_template(template, values, fallback=sanitize_filename(title))
    # The stem is the part that has to survive the suffixes the toolchain
    # appends, so it is measured against the byte budget one final time.
    stem = truncate_utf8(stem, STEM_BYTE_BUDGET)
    extension = (ext or "").lstrip(".").lower()[:MAX_EXTENSION_BYTES]
    if not extension:
        return stem
    return f"{stem}.{extension}"


def resolve_collision(
    directory: str | Path,
    filename: str,
    policy: str = "ask",
) -> tuple[Path, bool]:
    """Resolve a filename collision inside ``directory``.

    Args:
        directory: Target directory.
        filename: Desired filename.
        policy: One of ``ask``, ``auto-number``, ``skip`` or ``overwrite``.

    Returns:
        ``(path, exists)`` — ``exists`` is True when the caller must ask the
        user before proceeding with an overwrite.

    Raises:
        ValueError: If the policy is unknown.
    """
    valid_policies = {"ask", "auto-number", "skip", "overwrite"}
    if policy not in valid_policies:
        raise ValueError(f"Unknown collision policy: {policy!r}")

    base = Path(directory)
    candidate = base / filename

    if not candidate.exists():
        return candidate, False

    if policy == "overwrite":
        return candidate, True

    if policy == "skip":
        return candidate, True

    # "ask" and "auto-number" both propose an auto-numbered alternative; the
    # caller decides whether to prompt the user before using it.
    stem, ext = split_extension(filename)
    for index in range(1, 1000):
        suffix = f" ({index})"
        # The suffix has to fit inside the byte budget too, so the stem is
        # shortened by exactly as much as the suffix adds.
        numbered_stem = truncate_utf8(stem, max(1, STEM_BYTE_BUDGET - len(suffix)))
        numbered = f"{numbered_stem}{suffix}.{ext}" if ext else f"{numbered_stem}{suffix}"
        alternative = base / numbered
        if not alternative.exists():
            return alternative, False
    raise ValueError(f"Could not find a free filename for {filename!r}")


def ensure_within(directory: str | Path, target: str | Path) -> Path:
    """Assert that ``target`` resolves inside ``directory``.

    Raises:
        PathTraversalError: If the target escapes the directory.
    """
    base = Path(directory).resolve()
    resolved = Path(target).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise PathTraversalError(
            f"Refusing to write outside the chosen folder: {resolved}"
        ) from exc
    return resolved


def free_space_bytes(path: str | Path) -> int | None:
    """Return free space on the filesystem holding ``path``."""
    try:
        target = Path(path)
        usage = os.statvfs(target if target.exists() else target.parent)
        return usage.f_bavail * usage.f_frsize
    except (OSError, AttributeError):
        return None
