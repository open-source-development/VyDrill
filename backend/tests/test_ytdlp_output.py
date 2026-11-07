"""Regression tests for the downloader's use of stdout.

The sidecar protocol reserves stdout for protocol frames (architecture §9.3).
yt-dlp prints extraction and download progress to stdout by default, so the
engine has to take that output away from it. When it does not, the progress
lines are interleaved with the protocol frames and a response can be split in
half — which is exactly what happened before this was fixed.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yt_dlp

from vydrill_engine.domain.models import (
    Job,
    JobConfig,
    MediaFormat,
    MediaInfo,
    MediaKind,
    PlaylistInfo,
)
from vydrill_engine.source_adapters.base import AdapterCapabilities, SourceAdapter


class QuietAdapter(SourceAdapter):
    """An adapter that only contributes download options."""

    capabilities = AdapterCapabilities(key="quiet", display_name="Quiet")

    def matches(self, url: str) -> bool:
        return True

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        return MediaInfo(
            source_key="quiet",
            url=url,
            title="Quiet",
            adapter_key="quiet",
            formats=[
                MediaFormat(format_id="v1", kind=MediaKind.VIDEO, ext="mp4", height=720),
            ],
        )

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        return PlaylistInfo(
            source_key="quiet",
            title="Quiet",
            url=url,
            adapter_key="quiet",
            entries=[],
        )

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        return {}


class FakeYoutubeDL:
    """A stand-in for yt-dlp that mimics its console output."""

    #: The options of the last constructed instance.
    options: ClassVar[dict[str, Any]] = {}

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params
        FakeYoutubeDL.options = params

    def __enter__(self) -> FakeYoutubeDL:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def download(self, urls: list[str]) -> None:
        """Write the chatter the way yt-dlp would, then produce a file."""
        if self.params.get("logger"):
            # With a logger installed, yt-dlp hands its output to it.
            self.params["logger"].info("[download] 100% of 1.00KiB")
        else:
            print("[download] 100% of 1.00KiB")

        template = str(self.params["outtmpl"])
        target = Path(template.replace(".%(ext)s", ".mp4"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fake-media")


@pytest.fixture()
def fake_ytdlp(monkeypatch) -> type[FakeYoutubeDL]:
    FakeYoutubeDL.options = {}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    return FakeYoutubeDL


def _run_download(app, tmp_path: Path) -> Path:
    config = JobConfig(
        url="https://example.test/watch/one",
        output_dir=str(tmp_path),
        container="mp4",
    )
    info = MediaInfo(
        source_key="one",
        url=config.url,
        title="One",
        adapter_key="quiet",
        formats=[MediaFormat(format_id="v1", kind=MediaKind.VIDEO, ext="mp4", height=720)],
    )
    job = Job(title="One", config=config)
    output_path = tmp_path / "One.mp4"

    produced = app.jobs._download(
        QuietAdapter(), info, config, output_path, job, threading.Event()
    )
    assert produced.exists()
    return produced


def test_a_download_never_writes_to_stdout(app, fake_ytdlp, tmp_path, capsys) -> None:
    """The download's own output must not reach stdout."""
    _run_download(app, tmp_path)

    captured = capsys.readouterr()
    assert captured.out == "", f"the download wrote to stdout: {captured.out!r}"


def test_the_download_installs_a_logger(app, fake_ytdlp, tmp_path) -> None:
    """yt-dlp's output is routed into the engine's structured log."""
    _run_download(app, tmp_path)

    options = fake_ytdlp.options
    assert options.get("quiet") is True
    assert options.get("noprogress") is True
    assert options.get("no_warnings") is True

    logger = options.get("logger")
    assert logger is not None
    for method in ("debug", "info", "warning", "error"):
        assert callable(getattr(logger, method))


def test_the_download_keeps_its_progress_hooks(app, fake_ytdlp, tmp_path) -> None:
    """The interface still receives progress while the chatter is silenced."""
    _run_download(app, tmp_path)

    options = fake_ytdlp.options
    assert len(options.get("progress_hooks") or []) == 1
    assert len(options.get("postprocessor_hooks") or []) == 1


def test_a_download_finds_the_file_of_a_title_with_brackets(app, fake_ytdlp, tmp_path) -> None:
    """A title with glob metacharacters must still resolve to its file.

    ``[`` and ``]`` are legal in a filename but are glob character classes,
    so the produced file must be located by a literal name comparison.
    """
    title = "Song [Official Music Video]"
    config = JobConfig(
        url="https://example.test/watch/one",
        output_dir=str(tmp_path),
        container="mp4",
    )
    info = MediaInfo(
        source_key="one",
        url=config.url,
        title=title,
        adapter_key="quiet",
        formats=[MediaFormat(format_id="v1", kind=MediaKind.VIDEO, ext="mp4", height=720)],
    )
    job = Job(title=title, config=config)
    output_path = tmp_path / f"{title}.mp4"

    produced = app.jobs._download(
        QuietAdapter(), info, config, output_path, job, threading.Event()
    )

    assert produced == output_path
    assert produced.exists()
