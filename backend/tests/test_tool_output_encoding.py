"""Tests for how the output of an external tool is decoded.

Windows decodes a captured pipe with the *locale* codec unless the encoding
is named, and a Western locale codec (cp1252) cannot represent the characters
that a video's own metadata carries.  The decode then fails inside the reader
thread, the captured output comes back **empty**, and the application reads
the silence as "the tool said nothing" — a perfectly good download is reported
as broken.

These tests pin the behaviour down on every platform by pretending that the
locale is cp1252, which is what a real Windows 10/11 machine reports.
"""

from __future__ import annotations

import locale
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from vydrill_engine.media.capabilities import probe_capabilities
from vydrill_engine.media.probe import MediaProbeService
from vydrill_engine.platform.binaries import BinaryManager
from vydrill_engine.platform.js_runtime import _probe_version as probe_js_version

#: A title that cp1252 cannot represent, written the way FFprobe writes it.
#:
#: The character ``Ý`` matters: its UTF-8 encoding contains the byte
#: ``0x9d``, which cp1252 does not define at all.  That is the byte that
#: made the real Windows read fail — every other character in the title
#: survives a cp1252 decode as mojibake, which is ugly but harmless.
NON_ASCII_TITLE = "日本語のタイトル — café 🎬 Ý"

#: The byte that cp1252 does not define.
CP1252_UNDEFINABLE = "\u00dd"

#: The JSON FFprobe would print for a file whose metadata is not plain ASCII.
FFPROBE_JSON = (
    '{"streams": [{"index": 0, "codec_type": "video", "codec_name": "av1",'
    ' "width": 1920, "height": 1080, "avg_frame_rate": "24/1"},'
    ' {"index": 1, "codec_type": "audio", "codec_name": "opus"}],'
    ' "format": {"format_name": "mov,mp4,m4a", "duration": "19.021000",'
    f' "tags": {{"title": "{NON_ASCII_TITLE}"}}}}}}'
)


@pytest.fixture()
def western_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the process behave like a Windows machine with a cp1252 locale."""
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    monkeypatch.setattr(locale, "getpreferredencoding", lambda *_a: "cp1252")


def _write_tool(path: Path, body: str) -> Path:
    """Write an executable Python script that writes ``body`` as UTF-8 bytes.

    The bytes are written to the raw buffer on purpose: the point of the
    fixture is what the *parent* does with the bytes it receives, and a child
    that encodes its own output with the locale codec would fail before the
    parent ever sees the data.
    """
    script = (
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"sys.stdout.buffer.write({body!r}.encode('utf-8'))\n"
        "sys.exit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.mark.skipif(os.name == "nt", reason="the fixture scripts need a POSIX shebang")
def test_probe_reads_a_file_whose_metadata_is_not_ascii(
    tmp_path: Path, western_locale: None
) -> None:
    """FFprobe's JSON survives a Western Windows locale.

    Before the encoding was named explicitly, the read of FFprobe's UTF-8 JSON
    died in the reader thread, the output arrived empty, and every finished
    download was reported as "Output has no media stream".
    """
    ffprobe = _write_tool(tmp_path / "ffprobe", FFPROBE_JSON)
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"not really a video")

    binaries = BinaryManager(user_ffprobe=str(ffprobe))
    probe = MediaProbeService(binaries).probe(media)

    assert len(probe.video_streams) == 1
    assert len(probe.audio_streams) == 1
    assert probe.video_streams[0]["width"] == 1920
    assert probe.tags.get("title") == NON_ASCII_TITLE


@pytest.mark.skipif(os.name == "nt", reason="the fixture scripts need a POSIX shebang")
def test_a_tool_version_is_read_under_a_western_locale(
    tmp_path: Path, western_locale: None
) -> None:
    """The version banner of a tool is not lost to the locale codec."""
    tool = _write_tool(tmp_path / "ffmpeg", f"ffmpeg version 8.0.1 — {NON_ASCII_TITLE}")

    version = BinaryManager._probe_version(tool)

    assert version is not None
    assert version.startswith("ffmpeg version 8.0.1")
    assert "日本語" in version


@pytest.mark.skipif(os.name == "nt", reason="the fixture scripts need a POSIX shebang")
def test_the_javascript_runtime_version_is_read_under_a_western_locale(
    tmp_path: Path, western_locale: None
) -> None:
    """The JavaScript runtime's version is read the same way."""
    runtime = _write_tool(tmp_path / "qjs", f"QuickJS-ng v0.18.0 — {NON_ASCII_TITLE}")

    version = probe_js_version(str(runtime))

    assert version is not None
    assert version.startswith("QuickJS-ng v0.18.0")


@pytest.mark.skipif(os.name == "nt", reason="the fixture scripts need a POSIX shebang")
def test_capability_probing_survives_a_western_locale(
    tmp_path: Path, western_locale: None
) -> None:
    """The FFmpeg capability snapshot is not empty under a Western locale."""
    ffmpeg = _write_tool(
        tmp_path / "ffmpeg",
        "Encoders:\n V..... libx264             libx264 H.264 encoder\n"
        "Muxers:\n E.. mp4                 MP4 (MPEG-4 Part 14)\n",
    )
    # The probe cross-checks the demuxers against FFprobe as well, so FFprobe
    # is needed too.  Supplying both tools keeps the test independent of the
    # machine it runs on: a workstation without FFmpeg installed must still
    # be able to run it, and the test is about the decoding, not about FFmpeg.
    ffprobe = _write_tool(tmp_path / "ffprobe", "Demuxers:\n D  mp4\n")

    binaries = BinaryManager(user_ffmpeg=str(ffmpeg), user_ffprobe=str(ffprobe))
    snapshot = probe_capabilities(binaries)

    assert snapshot.available
    assert "libx264" in snapshot.encoders
    assert "mp4" in snapshot.muxers


@pytest.mark.skipif(os.name == "nt", reason="the fixture scripts need a POSIX shebang")
def test_a_tool_that_writes_broken_bytes_does_not_empty_the_answer(
    tmp_path: Path, western_locale: None
) -> None:
    """A byte that is not valid UTF-8 costs a character, not the whole answer."""
    broken = '{"streams": [{"codec_type": "video", "codec_name": "h264"}], "x": "\udcff"}'
    ffprobe = tmp_path / "ffprobe"
    script = (
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"sys.stdout.buffer.write({broken!r}.encode('utf-8', 'surrogateescape'))\n"
        "sys.exit(0)\n"
    )
    ffprobe.write_text(script, encoding="utf-8")
    ffprobe.chmod(ffprobe.stat().st_mode | stat.S_IXUSR)
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"not really a video")

    binaries = BinaryManager(user_ffprobe=str(ffprobe))
    probe = MediaProbeService(binaries).probe(media)

    assert probe.video_streams[0]["codec_name"] == "h264"


def test_the_encoding_is_always_named() -> None:
    """No captured tool output may fall back to the locale codec."""
    offenders: list[str] = []
    root = Path(__file__).resolve().parents[1] / "vydrill_engine"
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for number, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if "text=True" in stripped or "universal_newlines=True" in stripped:
                offenders.append(f"{path.relative_to(root)}:{number}: {stripped}")
    assert offenders == [], (
        "captured tool output must name its encoding explicitly:\n"
        + "\n".join(offenders)
    )


def test_the_encoding_helper_is_utf8() -> None:
    """The shared helper says what the tools actually write."""
    from vydrill_engine.platform.text_output import (
        TOOL_OUTPUT_ENCODING,
        TOOL_OUTPUT_ERRORS,
    )

    assert TOOL_OUTPUT_ENCODING == "utf-8"
    assert TOOL_OUTPUT_ERRORS == "replace"


#: The probe that asks a fresh interpreter how it decodes a captured pipe.
#:
#: The byte ``0x9d`` is the one cp1252 does not define, so a pipe that is
#: decoded with cp1252 fails outright while the very same pipe decoded with
#: UTF-8 succeeds.  That difference is the whole probe.
#:
#: The probe prints one word and nothing else:
#:
#: ``RAISED``
#:     The decode error surfaced (the POSIX shape).
#: ``EMPTY``
#:     The reader thread died and the captured output came back empty (the
#:     Windows shape).  Windows reports that as ``None`` rather than as an
#:     empty string, so both spellings count as empty.
#: ``DECODED``
#:     The pipe was decoded with something other than cp1252 — the premise
#:     of this module no longer holds.
LOCALE_CODEC_PROBE = r"""
import locale
import subprocess
import sys

locale.getencoding = lambda: "cp1252"
locale.getpreferredencoding = lambda do_setlocale=True: "cp1252"

try:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(bytes([0xC3, 0x9D]))",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
except UnicodeDecodeError:
    print("RAISED")
else:
    print("EMPTY" if not result.stdout else "DECODED")
"""


def test_subprocess_really_does_use_the_locale_codec() -> None:
    """Guard the premise of this module.

    If a future Python stopped consulting the locale for a captured pipe, the
    tests above would still pass — but they would no longer describe the
    behaviour they were written for.  This checks the premise directly.

    The failure takes a different shape on the two platforms, and the
    difference is the whole point of the bug:

    * On Windows the pipe is drained by a reader thread, and the decode error
      kills that thread.  The captured output is then simply **empty** — the
      tool "said nothing".
    * On POSIX the read is done by the parent, so the decode error is raised
      outright.

    The probe runs in a child interpreter started with ``-X utf8=0`` because
    the question is precisely whether Python consults the **locale** for a
    captured pipe.  UTF-8 mode answers a different question: in that mode
    ``subprocess`` always decodes as UTF-8 no matter what the locale claims,
    because UTF-8 mode deliberately overrides the locale.  The child is
    therefore put back into the locale-driven mode so the premise is checked
    in the configuration it is actually about — and so the check no longer
    depends on how the ambient environment happens to be configured.
    """
    completed = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-c", LOCALE_CODEC_PROBE],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    verdict = completed.stdout.strip()
    assert verdict in {"RAISED", "EMPTY"}, (
        "a captured pipe must be decoded with the locale's codec, but the "
        f"probe reported {verdict!r}\n{completed.stderr}"
    )
