"""Shared yt-dlp translation helpers for source adapters.

Both the site-specific adapters (for example YouTube) and the universal
adapter translate the same yt-dlp structures into VyDrill's domain model, and
map yt-dlp failures onto VyDrill's error taxonomy. Keeping that logic in one
place means every source reports failures the same way.

Scope note: these helpers retrieve content the user owns, is licensed to use,
or that the source explicitly permits. They do not bypass DRM, age gates,
authentication or any other access control.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..domain.errors import (
    SourceError,
    SourceNotSupportedError,
    SourcePermissionError,
    SourceUnavailableError,
)
from ..domain.models import (
    MediaFormat,
    MediaInfo,
    MediaKind,
    PlaylistEntry,
    PlaylistInfo,
)

#: Extensions and format ids that carry a ladder of still pictures rather
#: than a playable stream.
#:
#: A site that withholds its real streams — because a bot check failed, or
#: because its JavaScript challenge could not be solved — answers with a
#: *storyboard*: a series of still frames stitched into one file. yt-dlp
#: reports this as "Only images are available for download" and then refuses
#: to download anything, which leaves the user with a failure whose cause is
#: nowhere in the message.
_STORYBOARD_EXTENSIONS = frozenset({"mhtml", "sb", "storyboard"})

#: The wording a source uses when it asks the client to prove that it is a
#: person rather than a program.
#:
#: YouTube answers a machine with one of several sentences. The best known is
#: "Sign in to confirm you're not a bot", but the same check is also phrased
#: as "Sign in to confirm you're human. This helps protect our community from
#: bots." Every one of those sentences is a *challenge*: the source is asking
#: for a browser to be driven, not refusing access to the media. Reporting
#: one of them as an access restriction would both misdescribe the failure
#: and hide the fact that a JavaScript runtime may still answer it.
_BOT_CHALLENGE_MARKERS = (
    "not a bot",
    "not-a-bot",
    "non-bot",
    "bot confirmation",
    "confirm you're human",
    "confirm you are human",
    "protect our community from bots",
)

#: Characters that stand in for an apostrophe in a source's own wording.
#:
#: YouTube writes "you're" with a typographic apostrophe, so a marker that
#: spells the word out with a straight quote would never match the text.
_APOSTROPHES = ("\u2019", "\u2018", "\u02bc", "\uff07")

#: Containers that yt-dlp commonly reports without inspecting the codecs.
#:
#: A direct link to an MP4 or MP3 is a complete, playable source even when
#: the extractor did not probe the file. The codec fields are then absent,
#: but the media kind can still be established from the container.
_DIRECT_VIDEO_EXTENSIONS = frozenset(
    {
        "3gp",
        "avi",
        "flv",
        "m4v",
        "mkv",
        "mov",
        "mp4",
        "mpeg",
        "mpg",
        "ts",
        "webm",
    }
)
_DIRECT_AUDIO_EXTENSIONS = frozenset(
    {
        "aac",
        "flac",
        "m4a",
        "mp3",
        "oga",
        "ogg",
        "opus",
        "wav",
    }
)


def detect_storyboard_only(raw: dict[str, Any]) -> bool:
    """Whether the source offered pictures but no playable media.

    Returns ``True`` only when the source answered with a storyboard and
    nothing else. A source with no formats at all is a different problem and
    is reported as such.
    """
    formats = raw.get("formats")
    if not isinstance(formats, list) or not formats:
        return False

    has_media = False
    has_storyboard = False
    for entry in formats:
        if not isinstance(entry, dict):
            continue
        vcodec = entry.get("vcodec")
        acodec = entry.get("acodec")
        if (vcodec and vcodec != "none") or (acodec and acodec != "none"):
            has_media = True
            break
        extension = str(entry.get("ext") or "").lower()
        format_id = str(entry.get("format_id") or "").lower()
        if extension in _STORYBOARD_EXTENSIONS or format_id.startswith("sb"):
            has_storyboard = True

    return has_storyboard and not has_media


def _normalise(text: str) -> str:
    """Lower-case a message and fold its apostrophes to the plain kind."""
    lowered = text.lower()
    for apostrophe in _APOSTROPHES:
        lowered = lowered.replace(apostrophe, "'")
    return lowered


def is_bot_challenge(message: str) -> bool:
    """Whether a source's message asks the client to prove it is human.

    A bot challenge is not an access control: the media is public, the source
    simply wants a browser to answer on its behalf. The two are told apart by
    the source's own wording, and the wording varies between the sentences a
    site uses, so every known phrasing is checked.
    """
    lowered = _normalise(message)
    return any(marker in lowered for marker in _BOT_CHALLENGE_MARKERS)


def translate_error(exc: Exception, *, source_label: str = "The source") -> SourceError:
    """Map a yt-dlp failure onto VyDrill's error taxonomy."""
    message = str(exc)
    lowered = _normalise(message)

    if (
        "certificate verify failed" in lowered
        or "unable to get local issuer certificate" in lowered
        or "ssl certificate" in lowered
    ):
        return SourceError(
            "The source could not be reached over a verified HTTPS connection: "
            + message[:300],
            code="SOURCE_TLS_FAILED",
            retryable=True,
        )

    # Access controls are checked before challenge wording. A combined
    # yt-dlp message must not turn a private, age-gated or otherwise
    # restricted item into a retryable JavaScript challenge.
    if "drm" in lowered:
        return SourcePermissionError(
            "This media is DRM-protected and cannot be downloaded.",
            code="SOURCE_DRM_PROTECTED",
        )
    if (
        "age-restricted" in lowered
        or "age restricted" in lowered
        or "confirm your age" in lowered
        or "age verification" in lowered
    ):
        return SourcePermissionError(
            "This media is age-restricted and cannot be downloaded.",
            code="SOURCE_AGE_RESTRICTED",
        )
    if "private video" in lowered:
        return SourcePermissionError(
            "This media is private or requires sign-in; VyDrill will not bypass "
            "access controls.",
            code="SOURCE_ACCESS_RESTRICTED",
        )
    if (
        "members-only" in lowered
        or "members only" in lowered
        or "join this channel" in lowered
    ):
        return SourcePermissionError(
            "This media is members-only and cannot be downloaded.",
            code="SOURCE_MEMBERS_ONLY",
        )
    if (
        ("geo" in lowered and "restrict" in lowered)
        or "geo-block" in lowered
        or "geo block" in lowered
        or "not available in your country" in lowered
    ):
        return SourcePermissionError(
            "This media is not available from your location.",
            code="SOURCE_GEO_BLOCKED",
        )
    if (
        "copyright" in lowered
        or "account associated with this video has been terminated" in lowered
    ):
        return SourcePermissionError(
            "This media is unavailable for copyright reasons.",
            code="SOURCE_COPYRIGHT_BLOCKED",
        )

    # This is explicitly a browser challenge, not an ordinary sign-in
    # requirement. It is the one sign-in-like failure that a JavaScript
    # runtime may legitimately retry.
    if is_bot_challenge(lowered):
        return SourceError(
            f"{source_label} presented a bot-confirmation challenge that could "
            "not be completed.",
            code="SOURCE_CHALLENGE_FAILED",
            retryable=True,
        )

    if (
        "sign in" in lowered
        or "sign-in" in lowered
        or "login required" in lowered
        or "login-required" in lowered
        or "log in required" in lowered
    ):
        return SourcePermissionError(
            "This media is private or requires sign-in; VyDrill will not bypass "
            "access controls.",
            code="SOURCE_ACCESS_RESTRICTED",
        )

    if "only images are available" in lowered:
        # The source withheld its streams. The adapter replaces this with a
        # message that names the missing piece; this is the fallback.
        return SourceError(
            f"{source_label} returned only still images instead of a video. "
            "Its JavaScript challenge could not be solved, so the real streams "
            "were withheld.",
            code="SOURCE_CHALLENGE_FAILED",
            retryable=True,
        )
    if "requested format is not available" in lowered:
        return SourceError(
            f"{source_label} did not offer the requested format. It may only be "
            "publishing still images, which means its JavaScript challenge could "
            "not be solved.",
            code="SOURCE_CHALLENGE_FAILED",
            retryable=True,
        )
    if "challenge solving failed" in lowered or "nsig extraction failed" in lowered:
        return SourceError(
            f"{source_label} could not be read because its JavaScript challenge "
            "could not be solved. A JavaScript runtime and the challenge solver "
            "are both required.",
            code="SOURCE_CHALLENGE_FAILED",
            retryable=True,
        )
    if "unsupported url" in lowered:
        return SourceNotSupportedError(f"{source_label} does not support this URL.")
    if "unavailable" in lowered or "removed" in lowered or "404" in lowered:
        return SourceUnavailableError(
            "This media is unavailable.", code="SOURCE_UNAVAILABLE"
        )
    if "rate" in lowered or "429" in lowered:
        return SourceError(
            "The source is rate-limiting requests. Try again shortly.",
            code="SOURCE_RATE_LIMITED",
            retryable=True,
        )
    return SourceError(
        f"Could not read this media from {source_label}: {message[:300]}",
        code="SOURCE_EXTRACTION_FAILED",
        retryable=True,
    )


def build_media_info(raw: dict[str, Any], *, adapter_key: str) -> MediaInfo:
    """Convert a yt-dlp info dictionary into a :class:`MediaInfo`."""
    raw_formats = raw.get("formats")
    formats = [
        built
        for built in (
            build_format(entry)
            for entry in (raw_formats if isinstance(raw_formats, list) else [])
        )
        if built is not None
    ]

    # Some direct-file extractors report the one playable format at the top
    # level and leave ``formats`` empty. Others put the same format in the
    # list but leave both codec fields empty because they did not probe the
    # file. Neither shape means that the source has no media; keeping the
    # direct format lets the player hand it to the browser (or have FFmpeg
    # make a conservative copy for an old WebView).
    if not formats:
        direct = build_format(raw)
        has_direct_media = bool(
            raw.get("direct")
            or raw.get("video_ext")
            or raw.get("audio_ext")
        )
        if direct is not None and has_direct_media:
            formats.append(direct)

    source_key = str(raw.get("id") or raw.get("url") or "")

    return MediaInfo(
        source_key=source_key,
        url=str(raw.get("webpage_url") or raw.get("original_url") or ""),
        title=str(raw.get("title") or "Untitled"),
        adapter_key=adapter_key,
        creator=raw.get("uploader") or raw.get("channel") or raw.get("creator"),
        description=raw.get("description"),
        duration=raw.get("duration"),
        thumbnail=raw.get("thumbnail"),
        upload_date=raw.get("upload_date"),
        is_playlist=raw.get("_type") == "playlist",
        playlist_count=raw.get("playlist_count"),
        webpage_url=raw.get("webpage_url"),
        extractor=raw.get("extractor_key") or raw.get("extractor"),
        formats=formats,
        subtitles=raw.get("subtitles") or {},
        raw=raw,
    )


def build_format(raw: dict[str, Any]) -> MediaFormat | None:
    """Convert one yt-dlp format entry into a :class:`MediaFormat`."""
    format_id = raw.get("format_id")
    if format_id is None or format_id == "":
        return None

    vcodec = raw.get("vcodec")
    acodec = raw.get("acodec")
    has_video = bool(vcodec and vcodec != "none")
    has_audio = bool(acodec and acodec != "none")

    if has_video and has_audio:
        kind = MediaKind.VIDEO
    elif has_video:
        kind = MediaKind.VIDEO_ONLY
    elif has_audio:
        kind = MediaKind.AUDIO_ONLY
    else:
        # Direct-file extractors often know the container without probing
        # the codecs. Their format is still playable; the compatibility
        # writer can conservatively transcode it when the old WebView needs
        # a profile it is known to understand.
        video_ext = str(raw.get("video_ext") or "").lower().lstrip(".")
        audio_ext = str(raw.get("audio_ext") or "").lower().lstrip(".")
        extension = str(raw.get("ext") or "").lower().lstrip(".")
        if video_ext and video_ext != "none":
            kind = MediaKind.VIDEO
        elif audio_ext and audio_ext != "none":
            kind = MediaKind.AUDIO_ONLY
        elif extension in _DIRECT_VIDEO_EXTENSIONS:
            kind = MediaKind.VIDEO
        elif extension in _DIRECT_AUDIO_EXTENSIONS:
            kind = MediaKind.AUDIO_ONLY
        else:
            return None

    filesize = raw.get("filesize") or raw.get("filesize_approx")
    width = raw.get("width")
    height = raw.get("height")

    # yt-dlp reports height 0 for unknown; normalise to None.
    if not height:
        height = None
    if not width:
        width = None

    return MediaFormat(
        format_id=str(format_id),
        kind=kind,
        container=raw.get("container") or raw.get("ext"),
        ext=raw.get("ext"),
        url=str(raw.get("url") or ""),
        width=width,
        height=height,
        fps=raw.get("fps"),
        vcodec=vcodec if vcodec != "none" else None,
        acodec=acodec if acodec != "none" else None,
        abr=raw.get("abr"),
        vbr=raw.get("vbr"),
        tbr=raw.get("tbr"),
        asr=raw.get("asr"),
        language=raw.get("language"),
        filesize=raw.get("filesize"),
        filesize_approx=raw.get("filesize_approx"),
        protocol=raw.get("protocol"),
        format_note=raw.get("format_note"),
        has_drm=bool(raw.get("has_drm")),
        extra={
            "filesize": filesize,
            "format_note": raw.get("format_note"),
            "quality": raw.get("quality"),
            "source_preference": raw.get("source_preference"),
            "language_preference": raw.get("language_preference"),
            "dynamic_range": raw.get("dynamic_range"),
            "resolution": raw.get("resolution"),
            "language": raw.get("language"),
            "format": raw.get("format"),
        },
    )


def playlist_entry_url(entry: dict[str, Any]) -> str:
    """Return the URL one item of a playlist can be opened with.

    yt-dlp reports the bare identifier of an item in ``url`` — the video ID
    for YouTube, for example — and that identifier cannot be handed back to
    the extractor on its own. The page URL is the one that can: it is what
    the user copied out of the browser in the first place.
    """
    for key in ("webpage_url", "original_url"):
        value = entry.get(key)
        if value:
            return str(value)
    return str(entry.get("url") or "")


def build_playlist_info(
    raw: dict[str, Any],
    *,
    adapter_key: str,
    url: str,
    entry_url: Callable[[dict[str, Any]], str] | None = None,
) -> PlaylistInfo:
    """Convert a yt-dlp playlist dictionary into a :class:`PlaylistInfo`.

    ``entry_url`` resolves the URL of one item. A source that reports a bare
    identifier instead of a URL hands in a resolver of its own, so every item
    of the list can be opened again.
    """
    resolve = entry_url or playlist_entry_url
    entries: list[PlaylistEntry] = []
    for ordinal, entry in enumerate(raw.get("entries") or []):
        if not entry:
            continue
        entries.append(
            PlaylistEntry(
                source_key=str(entry.get("id") or entry.get("url") or f"item-{ordinal}"),
                ordinal=ordinal,
                title=str(entry.get("title") or f"Item {ordinal + 1}"),
                url=resolve(entry),
                duration=entry.get("duration"),
                thumbnail=entry.get("thumbnail"),
                creator=entry.get("uploader") or entry.get("channel"),
                available=entry.get("availability")
                in (None, "public", "unlisted", "premiered"),
                metadata={
                    "duration_string": entry.get("duration_string"),
                    "view_count": entry.get("view_count"),
                    "like_count": entry.get("like_count"),
                },
            )
        )

    return PlaylistInfo(
        source_key=str(raw.get("id") or url),
        title=str(raw.get("title") or "Playlist"),
        url=url,
        adapter_key=adapter_key,
        creator=raw.get("uploader") or raw.get("channel"),
        thumbnail=raw.get("thumbnail"),
        description=raw.get("description"),
        entries=entries,
    )


def single_item_playlist(info: MediaInfo, *, url: str, adapter_key: str) -> PlaylistInfo:
    """Present a single item as a one-entry playlist."""
    return PlaylistInfo(
        source_key=info.source_key,
        title=info.title,
        url=url,
        adapter_key=adapter_key,
        creator=info.creator,
        thumbnail=info.thumbnail,
        entries=[
            PlaylistEntry(
                source_key=info.source_key,
                ordinal=0,
                title=info.title,
                url=url,
                duration=info.duration,
                thumbnail=info.thumbnail,
                creator=info.creator,
            )
        ],
    )
