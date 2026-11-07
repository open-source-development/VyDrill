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


def translate_error(exc: Exception, *, source_label: str = "The source") -> SourceError:
    """Map a yt-dlp failure onto VyDrill's error taxonomy."""
    message = str(exc)
    lowered = message.lower()

    if "drm" in lowered:
        return SourcePermissionError(
            "This media is DRM-protected and cannot be downloaded.",
            code="SOURCE_DRM_PROTECTED",
        )
    if "private video" in lowered or "sign in" in lowered or "login required" in lowered:
        return SourcePermissionError(
            "This media is private or requires sign-in; VyDrill will not bypass "
            "access controls.",
            code="SOURCE_ACCESS_RESTRICTED",
        )
    if "members-only" in lowered or "join this channel" in lowered:
        return SourcePermissionError(
            "This media is members-only and cannot be downloaded.",
            code="SOURCE_MEMBERS_ONLY",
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
    if "geo" in lowered and "restricted" in lowered:
        return SourcePermissionError(
            "This media is not available from your location.",
            code="SOURCE_GEO_BLOCKED",
        )
    if "age" in lowered and ("restricted" in lowered or "confirm" in lowered):
        return SourcePermissionError(
            "This media is age-restricted and cannot be downloaded.",
            code="SOURCE_AGE_RESTRICTED",
        )
    if "copyright" in lowered or "account associated with this video has been terminated" in lowered:
        return SourcePermissionError(
            "This media is unavailable for copyright reasons.",
            code="SOURCE_COPYRIGHT_BLOCKED",
        )
    return SourceError(
        f"Could not read this media from {source_label}: {message[:300]}",
        code="SOURCE_EXTRACTION_FAILED",
        retryable=True,
    )


def build_media_info(raw: dict[str, Any], *, adapter_key: str) -> MediaInfo:
    """Convert a yt-dlp info dictionary into a :class:`MediaInfo`."""
    formats = [
        built
        for built in (build_format(f) for f in (raw.get("formats") or []))
        if built is not None
    ]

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
    if not format_id:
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


def build_playlist_info(
    raw: dict[str, Any],
    *,
    adapter_key: str,
    url: str,
) -> PlaylistInfo:
    """Convert a yt-dlp playlist dictionary into a :class:`PlaylistInfo`."""
    entries: list[PlaylistEntry] = []
    for ordinal, entry in enumerate(raw.get("entries") or []):
        if not entry:
            continue
        entries.append(
            PlaylistEntry(
                source_key=str(entry.get("id") or entry.get("url") or f"item-{ordinal}"),
                ordinal=ordinal,
                title=str(entry.get("title") or f"Item {ordinal + 1}"),
                url=str(entry.get("url") or entry.get("webpage_url") or ""),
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
