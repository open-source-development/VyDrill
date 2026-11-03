"""Tests for filename sanitisation and path safety (architecture §12.5, §16.1)."""

from __future__ import annotations

import pytest

from vydrill_engine.domain.errors import PathTraversalError
from vydrill_engine.download.filenames import (
    build_filename,
    ensure_within,
    render_template,
    resolve_collision,
    sanitize_filename,
    split_extension,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("normal video.mp4", "normal video.mp4"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\cmd.exe", "cmd.exe"),
        ("bad:chars*here?.mp4", "bad_chars_here_.mp4"),
        ("with\x00null.mp4", "with_null.mp4"),
        ("CON.mp4", "_CON.mp4"),
        ("nul", "_nul"),
        ("   ", "untitled"),
        ("", "untitled"),
        ("...", "untitled"),
        ("trailing dots...", "trailing dots"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_strips_path_separators() -> None:
    result = sanitize_filename("/absolute/path/video.mp4")
    assert "/" not in result
    assert result == "video.mp4"


def test_sanitize_truncates_long_names() -> None:
    result = sanitize_filename("a" * 500 + ".mp4")
    assert len(result) <= 180


def test_sanitize_preserves_unicode() -> None:
    result = sanitize_filename("日本語 タイトル.mp4")
    assert "日本語" in result


def test_render_template_uses_allowed_tokens() -> None:
    result = render_template(
        "{creator} - {title} [{quality}].{ext}",
        {"creator": "Channel", "title": "Video", "quality": "1080p", "ext": "mp4"},
    )
    assert result == "Channel - Video [1080p].mp4"


def test_render_template_replaces_unknown_tokens() -> None:
    result = render_template("{title}{unknown}", {"title": "Video"})
    assert result == "Video"


def test_render_template_drops_orphaned_separators() -> None:
    result = render_template("{creator} - {title}", {"creator": "Channel", "title": None})
    assert result == "Channel"


def test_render_template_handles_missing_values() -> None:
    result = render_template("{title} {creator}", {"title": "Video", "creator": None})
    assert "Video" in result


def test_render_template_applies_safe_format_spec() -> None:
    result = render_template("{index:02d} - {title}", {"index": 1, "title": "Video"})
    assert result == "01 - Video"


def test_render_template_ignores_unsafe_format_spec() -> None:
    result = render_template("{index:999999999}", {"index": 7})
    assert result == "7"


def test_render_template_format_spec_falls_back_on_type_error() -> None:
    result = render_template("{title:d}", {"title": "Video"})
    assert result == "Video"


def test_build_filename_with_index_format_spec() -> None:
    result = build_filename(
        "{playlist} - {index:02d} - {title}.{ext}",
        title="My Video",
        ext="mp4",
        index=3,
        playlist="Mix",
    )
    assert result == "Mix - 03 - My Video.mp4"


def test_build_filename() -> None:
    result = build_filename(
        "{title}.{ext}",
        title="My Video",
        ext="mp4",
        creator="Channel",
        height=1080,
    )
    assert result == "My Video.mp4"


def test_split_extension() -> None:
    assert split_extension("video.mp4") == ("video", "mp4")
    assert split_extension("video") == ("video", "")
    assert split_extension("archive.tar.gz") == ("archive.tar", "gz")


def test_resolve_collision_auto_numbers(tmp_path) -> None:
    (tmp_path / "video.mp4").write_bytes(b"x")
    path, exists = resolve_collision(tmp_path, "video.mp4", "auto-number")
    assert path.name == "video (1).mp4"
    assert not exists


def test_resolve_collision_overwrite(tmp_path) -> None:
    (tmp_path / "video.mp4").write_bytes(b"x")
    path, exists = resolve_collision(tmp_path, "video.mp4", "overwrite")
    assert path.name == "video.mp4"
    assert exists


def test_resolve_collision_unknown_policy(tmp_path) -> None:
    with pytest.raises(ValueError):
        resolve_collision(tmp_path, "video.mp4", "explode")


def test_ensure_within_accepts_child(tmp_path) -> None:
    target = tmp_path / "sub" / "video.mp4"
    target.parent.mkdir()
    assert ensure_within(tmp_path, target) == target.resolve()


def test_ensure_within_blocks_escape(tmp_path) -> None:
    with pytest.raises(PathTraversalError):
        ensure_within(tmp_path, tmp_path / ".." / "escaped.mp4")
