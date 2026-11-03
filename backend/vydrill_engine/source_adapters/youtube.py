"""YouTube source adapter.

Built on yt-dlp, which handles YouTube's evolving player protocol. The adapter
translates between yt-dlp's format inventory and VyDrill's domain model, and
translates a :class:`JobConfig` into a yt-dlp format selector.

Scope note: this adapter retrieves content the user owns, is licensed to use,
or that the source explicitly permits. It does not bypass DRM, age gates,
authentication or any other access control — yt-dlp's own extraction limits
apply, and DRM-protected streams are surfaced as unavailable rather than
worked around.
"""

from __future__ import annotations

import threading
from typing import Any
from urllib.parse import urlsplit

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
from .base import AdapterCapabilities, SourceAdapter

try:  # pragma: no cover - import guard for environments without yt-dlp
    import yt_dlp
    from yt_dlp.utils import DownloadError, ExtractorError
except ImportError:  # pragma: no cover
    yt_dlp = None  # type: ignore[assignment]

    class DownloadError(Exception):  # type: ignore[no-redef]
        pass

    class ExtractorError(Exception):  # type: ignore[no-redef]
        pass


#: Hosts handled by this adapter.
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

#: Maximum playlist size requested in one discovery call.
MAX_PLAYLIST_ENTRIES = 5000


class YouTubeAdapter(SourceAdapter):
    """Discover and retrieve media from YouTube."""

    def __init__(
        self, *, proxy: str | None = None, cookies_from_browser: str | None = None
    ) -> None:
        self.capabilities = AdapterCapabilities(
            key="youtube",
            display_name="YouTube",
            hosts=sorted(YOUTUBE_HOSTS),
            policy_url="https://www.youtube.com/static?template=terms",
            supports_playlists=True,
            supports_pause=True,
            supports_resume=True,
            supports_subtitles=True,
            supports_thumbnails=True,
            supports_metadata_edit=True,
            max_concurrent=2,
        )
        self.proxy = proxy
        self.cookies_from_browser = cookies_from_browser

    # -- matching -----------------------------------------------------------

    def matches(self, url: str) -> bool:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            return False
        if host in YOUTUBE_HOSTS:
            return True
        return host.endswith(".youtube.com")

    def validate(self, url: str) -> tuple[bool, str | None]:
        if not self.matches(url):
            return False, "This is not a YouTube URL."
        return True, None

    # -- yt-dlp plumbing ----------------------------------------------------

    def _base_opts(self, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "no_color": True,
            "ignoreerrors": False,
            "noplaylist": True,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "extractor_retries": 2,
        }
        if self.proxy:
            opts["proxy"] = self.proxy
        if self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        if cancel_event is not None:
            opts["progress_hooks"] = [lambda d: _check_cancel(d, cancel_event)]
            opts["postprocessor_hooks"] = [lambda d: _check_cancel(d, cancel_event)]
        return opts

    # -- discovery ----------------------------------------------------------

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        """Return metadata and the full format inventory for one video."""
        if yt_dlp is None:  # pragma: no cover
            raise SourceError(
                "yt-dlp is not installed in the VyDrill engine.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            )

        opts = self._base_opts(cancel_event)
        opts["noplaylist"] = True
        opts["extract_flat"] = False

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(url, download=False)
        except DownloadError as exc:
            raise _translate_error(exc, url) from exc
        except ExtractorError as exc:  # pragma: no cover - usually wrapped
            raise SourceUnavailableError(f"YouTube could not return this video: {exc}") from exc

        if not raw:
            raise SourceUnavailableError("YouTube returned no information for this URL.")

        if raw.get("_type") == "playlist":
            entries = raw.get("entries") or []
            first = next((e for e in entries if e), None)
            if first is None:
                raise SourceUnavailableError("This playlist contains no playable items.")
            raw = first

        return _build_media_info(raw, adapter_key=self.capabilities.key)

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Return playlist metadata and its ordered entries."""
        if yt_dlp is None:  # pragma: no cover
            raise SourceError(
                "yt-dlp is not installed in the VyDrill engine.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            )

        opts = self._base_opts(cancel_event)
        opts["noplaylist"] = False
        opts["extract_flat"] = "in_playlist"
        opts["playlistend"] = MAX_PLAYLIST_ENTRIES

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(url, download=False)
        except DownloadError as exc:
            raise _translate_error(exc, url) from exc

        if not raw:
            raise SourceUnavailableError("YouTube returned no information for this playlist.")

        if raw.get("_type") != "playlist":
            # A single video was given — present it as a one-item playlist.
            info = _build_media_info(raw, adapter_key=self.capabilities.key)
            return PlaylistInfo(
                source_key=info.source_key,
                title=info.title,
                url=url,
                adapter_key=self.capabilities.key,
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
            adapter_key=self.capabilities.key,
            creator=raw.get("uploader") or raw.get("channel"),
            thumbnail=raw.get("thumbnail"),
            description=raw.get("description"),
            entries=entries,
        )

    # -- download options ---------------------------------------------------

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        """Translate a :class:`JobConfig` into yt-dlp options.

        The returned dictionary contains ``format`` (a yt-dlp selector string)
        plus the ``merge_output_format`` and postprocessor settings that
        correspond to the requested processing mode.
        """
        opts: dict[str, Any] = {}
        selector = self.build_format_selector(config, info)
        if selector:
            opts["format"] = selector

        merge_format = getattr(config, "container", None)
        if merge_format:
            opts["merge_output_format"] = merge_format

        audio_format = getattr(config, "audio_format", None)
        audio_bitrate = getattr(config, "audio_bitrate", None)
        if audio_format or audio_bitrate:
            opts["postprocessors"] = [_audio_postprocessor(audio_format, audio_bitrate)]

        if getattr(config, "embed_metadata", True):
            opts["postprocessors"] = (opts.get("postprocessors") or []) + [
                {"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True}
            ]
        if getattr(config, "embed_thumbnail", False):
            opts["postprocessors"] = (opts.get("postprocessors") or []) + [
                {"key": "FFmpegEmbedThumbnail"}
            ]

        subs_langs = getattr(config, "subtitle_langs", None) or []
        if subs_langs or getattr(config, "write_subs", False):
            opts["writesubtitles"] = True
            opts["subtitleslangs"] = subs_langs or ["en"]
            opts["writeautomaticsub"] = bool(subs_langs)
            if getattr(config, "embed_subtitles", False):
                opts["postprocessors"] = (opts.get("postprocessors") or []) + [
                    {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False}
                ]

        if getattr(config, "limit_rate", None):
            opts["ratelimit"] = _parse_rate(config.limit_rate)

        return opts

    @staticmethod
    def build_format_selector(config: Any, info: MediaInfo | None = None) -> str:
        """Build a yt-dlp format selector from a job configuration.

        * Specific video + audio ids -> ``"<video>+<audio>"`` (a merge).
        * Video id only -> that id (a direct stream, audio may be absent).
        * Audio-only request -> ``"bestaudio/best"``.
        * Nothing specified -> ``"bv*+ba/b"`` (best video, then best with audio).
        """
        video_id = getattr(config, "video_format_id", None)
        audio_id = getattr(config, "audio_format_id", None)
        audio_only = getattr(config, "processing_mode", None) in {"AUDIO_EXTRACT", "audio_only"}
        audio_format = getattr(config, "audio_format", None)

        if audio_only or (audio_format and not video_id):
            return "bestaudio/best"

        if video_id and audio_id:
            return f"{video_id}+{audio_id}"
        if video_id:
            return video_id
        if audio_id:
            return f"bestaudio/{audio_id}/best"
        return "bv*+ba/b"


# -- helpers ----------------------------------------------------------------


def _check_cancel(data: dict[str, Any], cancel_event: threading.Event) -> None:
    """Raise inside yt-dlp's progress hook when cancellation is requested."""
    if cancel_event.is_set():
        raise DownloadError("Cancelled by user")


def _audio_postprocessor(audio_format: str | None, audio_bitrate: str | None) -> dict[str, Any]:
    """Build the FFmpegExtractAudio postprocessor configuration."""
    post: dict[str, Any] = {"key": "FFmpegExtractAudio"}
    if audio_format:
        post["preferredcodec"] = audio_format
    if audio_bitrate:
        post["preferredquality"] = audio_bitrate
    return post


def _parse_rate(rate: str) -> int | None:
    """Convert a human rate (``2M``, ``500K``) into bytes per second."""
    text = (rate or "").strip().upper()
    if not text:
        return None
    try:
        if text.endswith("K"):
            return int(float(text[:-1]) * 1000)
        if text.endswith("M"):
            return int(float(text[:-1]) * 1_000_000)
        return int(float(text))
    except ValueError:
        return None


def _translate_error(exc: Exception, url: str) -> SourceError:
    """Map yt-dlp errors onto VyDrill's error taxonomy."""
    message = str(exc)
    lowered = message.lower()

    if "drm" in lowered:
        return SourcePermissionError(
            "This video is DRM-protected and cannot be downloaded.",
            code="SOURCE_DRM_PROTECTED",
        )
    if "private video" in lowered or "sign in" in lowered or "login required" in lowered:
        return SourcePermissionError(
            "This video is private or requires sign-in; VyDrill will not bypass access controls.",
            code="SOURCE_ACCESS_RESTRICTED",
        )
    if "members-only" in lowered or "join this channel" in lowered:
        return SourcePermissionError(
            "This video is members-only and cannot be downloaded.",
            code="SOURCE_MEMBERS_ONLY",
        )
    if "unavailable" in lowered or "removed" in lowered or "404" in lowered:
        return SourceUnavailableError("This video is unavailable.", code="SOURCE_UNAVAILABLE")
    if "rate" in lowered or "429" in lowered:
        return SourceError(
            "The source is rate-limiting requests. Try again shortly.",
            code="SOURCE_RATE_LIMITED",
            retryable=True,
        )
    if "unsupported url" in lowered:
        return SourceNotSupportedError("This URL is not a supported YouTube URL.")
    return SourceError(
        f"Could not read this video from YouTube: {message[:300]}",
        code="SOURCE_EXTRACTION_FAILED",
        retryable=True,
    )


def _build_media_info(raw: dict[str, Any], *, adapter_key: str) -> MediaInfo:
    """Convert a yt-dlp info dictionary into a :class:`MediaInfo`."""
    formats = [
        built
        for built in (_build_format(f) for f in (raw.get("formats") or []))
        if built is not None
    ]

    # Ensure the merged "best" entries are represented even when yt-dlp did not
    # list an explicit combined format.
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


def _build_format(raw: dict[str, Any]) -> MediaFormat | None:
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
        },
    )
