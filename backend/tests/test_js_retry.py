"""Focused tests for JavaScript-runtime retry classification.

A JavaScript runtime may solve a genuine extraction challenge. It may not
grant access to private, age-gated, member-only, DRM-protected, copyrighted or
geo-blocked media, so those failures must never be retried in runtime mode.
"""

from __future__ import annotations

import pytest

from vydrill_engine.domain.errors import SourceError, SourcePermissionError
from vydrill_engine.source_adapters.translate import translate_error
from vydrill_engine.source_adapters.youtube import YouTubeAdapter
from vydrill_engine.source_adapters.ytdlp import JsFailureKind, classify_js_failure


@pytest.mark.parametrize(
    "message",
    [
        "Only images are available for download",
        "Requested format is not available",
        "n challenge solving failed: Some formats may be missing",
        "nsig extraction failed: Some formats may be missing",
        "Sign in to confirm you're human. This helps protect our community "
        "from bots.",
        "Sign in to confirm you\u2019re human. This helps protect our community "
        "from bots.",
        "Sign in to confirm you're not a bot",
        "Sign in to confirm you\u2019re not a bot",
    ],
)
def test_genuine_challenge_failures_are_classified_as_challenges(message: str) -> None:
    assert classify_js_failure(RuntimeError(message)) is JsFailureKind.JS_CHALLENGE


@pytest.mark.parametrize(
    "message",
    [
        "This is a private video",
        "Sign in to watch this video",
        "Login required",
        "Login-required",
        "This video is age-restricted",
        "This video is members-only",
        "This video is DRM protected",
        "This video was removed for copyright reasons",
        "This video is geo-restricted",
        "This video is geo-block",
        "Sign in to confirm your age",
    ],
)
def test_access_restrictions_are_never_classified_as_challenges(message: str) -> None:
    assert (
        classify_js_failure(RuntimeError(message))
        is JsFailureKind.ACCESS_RESTRICTED
    )


def test_a_private_item_wins_over_bot_challenge_wording() -> None:
    error = RuntimeError(
        "Private video. Sign in to confirm you're not a bot. "
        "Requested format is not available"
    )

    assert classify_js_failure(error) is JsFailureKind.ACCESS_RESTRICTED


@pytest.mark.parametrize(
    "message",
    [
        "HTTP Error 503: Service Unavailable",
        "Connection reset by peer",
        "certificate verify failed",
    ],
)
def test_arbitrary_failures_are_classified_as_other(message: str) -> None:
    assert classify_js_failure(RuntimeError(message)) is JsFailureKind.OTHER


def test_the_translated_source_error_code_is_used_for_an_opaque_failure() -> None:
    challenge = SourceError("opaque", code="SOURCE_CHALLENGE_FAILED")
    restricted = SourcePermissionError(
        "opaque",
        code="SOURCE_ACCESS_RESTRICTED",
    )
    other = SourceError("opaque", code="SOURCE_EXTRACTION_FAILED")

    assert classify_js_failure(challenge) is JsFailureKind.JS_CHALLENGE
    assert classify_js_failure(restricted) is JsFailureKind.ACCESS_RESTRICTED
    assert classify_js_failure(other) is JsFailureKind.OTHER


def test_an_access_marker_in_the_original_error_wins_over_a_challenge_code() -> None:
    original = RuntimeError("Private video. Requested format is not available")
    translated = SourceError(
        "challenge",
        code="SOURCE_CHALLENGE_FAILED",
    )
    translated.__cause__ = original

    assert classify_js_failure(translated) is JsFailureKind.ACCESS_RESTRICTED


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
def test_bot_confirmation_is_translated_as_a_challenge(message: str) -> None:
    challenge = translate_error(
        RuntimeError(message),
        source_label="YouTube",
    )
    ordinary_sign_in = translate_error(
        RuntimeError("Sign in to watch this video"),
        source_label="YouTube",
    )

    assert challenge.code == "SOURCE_CHALLENGE_FAILED"
    assert challenge.retryable is True
    assert ordinary_sign_in.code == "SOURCE_ACCESS_RESTRICTED"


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
def test_the_translated_bot_challenge_is_classified_as_a_challenge(message: str) -> None:
    challenge = translate_error(
        RuntimeError(message),
        source_label="YouTube",
    )
    assert challenge.code == "SOURCE_CHALLENGE_FAILED"
    assert classify_js_failure(challenge) is JsFailureKind.JS_CHALLENGE


def test_a_private_item_is_translated_as_an_access_restriction() -> None:
    error = translate_error(
        RuntimeError("Private video. Requested format is not available"),
        source_label="YouTube",
    )

    assert error.code == "SOURCE_ACCESS_RESTRICTED"
    assert error.retryable is False


@pytest.mark.parametrize(
    "method_name",
    ["discover_for_playback", "discover_any_for_playback"],
)
def test_playback_retries_only_a_genuine_challenge(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
) -> None:
    adapter = YouTubeAdapter()
    runtime_modes: list[bool] = []

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        cancel_event=None,
        use_js_runtime: bool = True,
        **kwargs,
    ) -> dict:
        runtime_modes.append(use_js_runtime)
        if len(runtime_modes) == 1:
            raise SourceError("challenge", code="SOURCE_CHALLENGE_FAILED")
        return {"id": "abc123", "title": "A video", "formats": []}

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    result = getattr(adapter, method_name)(
        "https://www.youtube.com/watch?v=abc123"
    )

    assert result.title == "A video"
    assert runtime_modes == [False, True]


@pytest.mark.parametrize(
    "method_name",
    ["discover_for_playback", "discover_any_for_playback"],
)
def test_runtime_fallback_marks_the_media_as_extractor_only(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
) -> None:
    """A runtime-produced CDN address must never be relayed by another program."""
    adapter = YouTubeAdapter()

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        cancel_event=None,
        use_js_runtime: bool = True,
        **kwargs,
    ) -> dict:
        if not use_js_runtime:
            raise SourceError("challenge", code="SOURCE_CHALLENGE_FAILED")
        return {"id": "abc123", "title": "A video", "formats": []}

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    result = getattr(adapter, method_name)(
        "https://www.youtube.com/watch?v=abc123"
    )

    assert result.raw.get("_vydrill_extractor_only") is True


@pytest.mark.parametrize(
    "method_name",
    ["discover_for_playback", "discover_any_for_playback"],
)
def test_an_ordinary_playback_extraction_is_not_extractor_only(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
) -> None:
    """The marker is reserved for the genuine JavaScript-runtime fallback."""
    adapter = YouTubeAdapter()

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        cancel_event=None,
        use_js_runtime: bool = True,
        **kwargs,
    ) -> dict:
        return {"id": "abc123", "title": "A video", "formats": []}

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    result = getattr(adapter, method_name)(
        "https://www.youtube.com/watch?v=abc123"
    )

    assert "_vydrill_extractor_only" not in result.raw


@pytest.mark.parametrize(
    "method_name",
    ["discover_for_playback", "discover_any_for_playback"],
)
@pytest.mark.parametrize(
    "failure",
    [
        SourcePermissionError("private", code="SOURCE_ACCESS_RESTRICTED"),
        SourceError("network failed", code="SOURCE_EXTRACTION_FAILED"),
    ],
)
def test_playback_does_not_retry_non_challenge_failures(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
    failure: SourceError,
) -> None:
    adapter = YouTubeAdapter()
    runtime_modes: list[bool] = []

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        cancel_event=None,
        use_js_runtime: bool = True,
        **kwargs,
    ) -> dict:
        runtime_modes.append(use_js_runtime)
        raise failure

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    with pytest.raises(SourceError) as excinfo:
        getattr(adapter, method_name)("https://www.youtube.com/watch?v=abc123")

    assert excinfo.value is failure
    assert runtime_modes == [False]


def test_youtube_search_retries_a_genuine_challenge_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = YouTubeAdapter()
    calls: list[tuple[str, bool]] = []

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        extract_flat: bool | str,
        playlistend: int | None = None,
        cancel_event=None,
        use_js_runtime: bool = True,
    ) -> dict:
        calls.append((url, use_js_runtime))
        if len(calls) == 1:
            raise SourceError("challenge", code="SOURCE_CHALLENGE_FAILED")
        return {
            "_type": "playlist",
            "entries": [
                {
                    "id": "abc123",
                    "title": "A search result",
                    "url": "abc123",
                }
            ],
        }

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    results = adapter.search("lofi beats", limit=5)

    assert [result.source_key for result in results] == ["abc123"]
    assert calls == [
        ("ytsearch5:lofi beats", False),
        ("ytsearch5:lofi beats", True),
    ]


@pytest.mark.parametrize(
    "failure",
    [
        SourcePermissionError("private", code="SOURCE_ACCESS_RESTRICTED"),
        SourceError("network failed", code="SOURCE_EXTRACTION_FAILED"),
    ],
)
def test_youtube_search_does_not_retry_non_challenge_failures(
    monkeypatch: pytest.MonkeyPatch,
    failure: SourceError,
) -> None:
    adapter = YouTubeAdapter()
    runtime_modes: list[bool] = []

    def fake_extract(
        url: str,
        *,
        noplaylist: bool,
        extract_flat: bool | str,
        playlistend: int | None = None,
        cancel_event=None,
        use_js_runtime: bool = True,
    ) -> dict:
        runtime_modes.append(use_js_runtime)
        raise failure

    monkeypatch.setattr(adapter, "_extract", fake_extract)

    with pytest.raises(SourceError) as excinfo:
        adapter.search("lofi beats")

    assert excinfo.value is failure
    assert runtime_modes == [False]
