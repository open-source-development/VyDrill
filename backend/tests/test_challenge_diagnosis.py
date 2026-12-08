"""Tests for the "only images" diagnosis (architecture §9.4, §12.3).

A source that withholds its streams answers with a *storyboard* — a ladder of
still pictures — instead of the video. yt-dlp logs a warning about it and
carries on, so the failure used to surface much later as "Requested format is
not available", with nothing in between to explain it.

These tests pin the detection and the message that replaces it.
"""

from __future__ import annotations

import pytest

from vydrill_engine.domain.errors import SourceError
from vydrill_engine.domain.models import (
    JobConfig,
    MediaFormat,
    MediaInfo,
    MediaKind,
)
from vydrill_engine.source_adapters.generic import GenericAdapter
from vydrill_engine.source_adapters.translate import (
    detect_storyboard_only,
    translate_error,
)


def _info() -> MediaInfo:
    """A minimal media description for the option builders."""
    return MediaInfo(
        source_key="abc123",
        url="https://www.youtube.com/watch?v=abc123",
        title="A video",
        adapter_key="generic",
        duration=10.0,
        formats=[
            MediaFormat(
                format_id="137",
                kind=MediaKind.VIDEO_ONLY,
                ext="mp4",
                height=1080,
                vcodec="avc1",
            ),
            MediaFormat(
                format_id="140",
                kind=MediaKind.AUDIO_ONLY,
                ext="m4a",
                abr=128,
                acodec="mp4a",
            ),
        ],
    )


def _config(**kwargs) -> JobConfig:
    """A minimal job configuration for the option builders."""
    defaults = {
        "container": "mp4",
        "processing_mode": "DIRECT",
        "output_dir": "/tmp/vydrill-test",
    }
    defaults.update(kwargs)
    return JobConfig(url="https://www.youtube.com/watch?v=abc123", **defaults)


def _storyboard_only() -> dict:
    """A raw extraction that carries pictures but no playable media."""
    return {
        "id": "abc123",
        "title": "A video",
        "formats": [
            {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none"},
            {"format_id": "sb1", "ext": "mhtml", "vcodec": "none", "acodec": "none"},
            {"format_id": "sb2", "ext": "mhtml", "vcodec": "none", "acodec": "none"},
        ],
    }


def _with_media() -> dict:
    """A raw extraction that carries a real stream."""
    return {
        "id": "abc123",
        "title": "A video",
        "formats": [
            {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none"},
            {
                "format_id": "137",
                "ext": "mp4",
                "vcodec": "avc1.640028",
                "acodec": "none",
                "height": 1080,
            },
        ],
    }


# -- detection ---------------------------------------------------------------


def test_a_storyboard_only_response_is_detected() -> None:
    assert detect_storyboard_only(_storyboard_only()) is True


def test_a_response_with_real_media_is_not_flagged() -> None:
    assert detect_storyboard_only(_with_media()) is False


def test_an_empty_format_list_is_not_a_storyboard() -> None:
    """No formats at all is a different problem and is reported as such."""
    assert detect_storyboard_only({"formats": []}) is False
    assert detect_storyboard_only({}) is False


def test_a_playlist_is_not_a_storyboard() -> None:
    """A playlist has no formats of its own and must pass through."""
    assert detect_storyboard_only({"_type": "playlist", "entries": []}) is False


def test_an_audio_only_response_is_not_a_storyboard() -> None:
    """Audio is media, so an audio-only source is perfectly playable."""
    raw = {
        "formats": [
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2"},
        ]
    }
    assert detect_storyboard_only(raw) is False


# -- the error message -------------------------------------------------------


def test_the_only_images_warning_is_translated() -> None:
    error = translate_error(
        RuntimeError("Only images are available for download. Use --list-formats"),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_CHALLENGE_FAILED"
    assert error.retryable is True
    assert "still images" in error.message


def test_a_missing_format_is_translated_to_the_same_code() -> None:
    error = translate_error(
        RuntimeError("Requested format is not available. Use --list-formats"),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_CHALLENGE_FAILED"


def test_a_failed_challenge_is_translated() -> None:
    error = translate_error(
        RuntimeError("n challenge solving failed: Some formats may be missing"),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_CHALLENGE_FAILED"


def test_a_certificate_failure_is_not_mistaken_for_an_age_restriction() -> None:
    error = translate_error(
        RuntimeError(
            "CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate"
        ),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_TLS_FAILED"
    assert "verified HTTPS connection" in error.message


def test_a_real_age_restriction_is_still_reported_as_such() -> None:
    error = translate_error(
        RuntimeError("This video is age-restricted. Sign in to confirm your age."),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_AGE_RESTRICTED"


@pytest.mark.parametrize(
    "message",
    [
        "Sign in to confirm you're not a bot",
        "Sign in to confirm you\u2019re not a bot",
        "Sign in to confirm you're human. This helps protect our community "
        "from bots.",
        "Sign in to confirm you\u2019re human. This helps protect our community "
        "from bots.",
    ],
)
def test_every_bot_challenge_wording_is_translated_as_a_challenge(message: str) -> None:
    """A source may word the same check in more than one way.

    The wording that asks whether the client is human rather than whether it
    is a bot used to be mistaken for an ordinary sign-in requirement. That
    hid the fact that a JavaScript runtime may still answer it.
    """
    error = translate_error(RuntimeError(message), source_label="YouTube")

    assert error.code == "SOURCE_CHALLENGE_FAILED"
    assert error.retryable is True


# -- the adapter -------------------------------------------------------------


def test_the_adapter_explains_a_missing_solver(monkeypatch) -> None:
    """The message must name the piece that is actually missing."""
    from vydrill_engine.platform import js_runtime

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: None)
    monkeypatch.setattr(
        js_runtime,
        "challenge_solver_health",
        lambda: {
            "available": False,
            "package": "yt-dlp-ejs",
            "version": None,
            "error": "missing",
        },
    )

    adapter = GenericAdapter()
    message = adapter.challenge_failure_message()

    assert "yt-dlp-ejs" in message
    assert "JavaScript runtime" in message


def test_the_adapter_explains_a_missing_runtime(monkeypatch) -> None:
    """A present solver but no runtime is named just as clearly."""
    from vydrill_engine.platform import js_runtime

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: None)
    monkeypatch.setattr(
        js_runtime,
        "challenge_solver_health",
        lambda: {
            "available": True,
            "package": "yt-dlp-ejs",
            "version": "0.8.0",
            "error": None,
        },
    )

    message = GenericAdapter().challenge_failure_message()

    assert "JavaScript runtime" in message
    assert "yt-dlp-ejs" not in message


def test_the_adapter_mentions_sign_in_when_everything_is_present(monkeypatch) -> None:
    """With both halves in place the remaining cause is the source's own."""
    from vydrill_engine.platform import js_runtime

    class _Runtime:
        name = "node"
        version = "v24.2.0"
        supported = True

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: _Runtime())
    monkeypatch.setattr(
        js_runtime,
        "challenge_solver_health",
        lambda: {
            "available": True,
            "package": "yt-dlp-ejs",
            "version": "0.8.0",
            "error": None,
        },
    )

    message = GenericAdapter().challenge_failure_message()

    assert "sign in" in message.lower()


def test_the_extraction_raises_the_actionable_error(monkeypatch) -> None:
    """A storyboard-only extraction must fail at once, with a real reason."""
    adapter = GenericAdapter()

    class _FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            return _storyboard_only()

    import vydrill_engine.source_adapters.ytdlp as module

    monkeypatch.setattr(module, "yt_dlp", type("M", (), {"YoutubeDL": _FakeYDL}))

    with pytest.raises(SourceError) as excinfo:
        adapter._extract("https://www.youtube.com/watch?v=abc123", noplaylist=True)

    assert excinfo.value.code == "SOURCE_CHALLENGE_FAILED"
    assert "still images" in excinfo.value.message


# -- the runtime has to reach the download ------------------------------------


def test_the_download_is_given_the_javascript_runtime(monkeypatch) -> None:
    """The download re-extracts the video, so it needs the runtime too.

    yt-dlp runs the site's player JavaScript again when it downloads, to
    work out the real stream URLs. Without the runtime the source answers
    with a ladder of still pictures and the transfer fails with *"Requested
    format is not available"* — the very symptom this whole module exists
    to diagnose.

    The discovery path and the download path therefore both have to carry
    the runtime; a fix applied to only one of them leaves the bug in place
    for the operation that matters most.
    """
    from vydrill_engine.platform import js_runtime

    class _Runtime:
        name = "node"
        path = "/usr/bin/node"
        version = "v24.2.0"
        supported = True

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: _Runtime())

    adapter = GenericAdapter()
    options = adapter.download_options(_info(), _config())

    assert options.get("js_runtimes") == {"node": {"path": "/usr/bin/node"}}


def test_the_download_is_given_the_runtime_even_with_a_custom_selector(
    monkeypatch,
) -> None:
    """A raw format selector does not change how the video is extracted."""
    from vydrill_engine.platform import js_runtime

    class _Runtime:
        name = "node"
        path = "/usr/bin/node"
        version = "v24.2.0"
        supported = True

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: _Runtime())

    adapter = GenericAdapter()
    options = adapter.download_options(
        _info(), _config(custom_format="worst[ext=mp4]/worst")
    )

    assert options.get("js_runtimes") == {"node": {"path": "/usr/bin/node"}}


def test_the_stream_is_given_the_runtime_too(monkeypatch) -> None:
    """The streaming path prepares a file, so it re-extracts as well."""
    from vydrill_engine.platform import js_runtime

    class _Runtime:
        name = "node"
        path = "/usr/bin/node"
        version = "v24.2.0"
        supported = True

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: _Runtime())

    adapter = GenericAdapter()
    options = adapter.prepare_stream_options(
        url="https://www.youtube.com/watch?v=abc123",
        format_selector="137",
        outtmpl="/tmp/cache/stream.%(ext)s",
    )

    assert options.get("js_runtimes") == {"node": {"path": "/usr/bin/node"}}


def test_no_runtime_means_no_option(monkeypatch) -> None:
    """Without a runtime the option is left out, not set to something empty."""
    from vydrill_engine.platform import js_runtime

    monkeypatch.setattr(js_runtime, "detect_js_runtime", lambda *_a, **_k: None)

    adapter = GenericAdapter()

    assert "js_runtimes" not in adapter.download_options(_info(), _config())
    assert "js_runtimes" not in adapter.prepare_stream_options(
        url="https://www.youtube.com/watch?v=abc123",
        format_selector="137",
        outtmpl="/tmp/cache/stream.%(ext)s",
    )
