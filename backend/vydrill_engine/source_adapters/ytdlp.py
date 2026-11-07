"""Shared yt-dlp adapter behaviour.

Both the site-specific adapters and the universal adapter are built on
yt-dlp, which is what gives VyDrill its "any site, any format" reach. This
module holds the parts they share:

* option construction (timeouts, retries, proxy, cookies, cancellation),
* extraction helpers,
* translation of a :class:`JobConfig` into a yt-dlp format selector,
* download options (format selector, merge container, subtitles, metadata).

Post-processing policy: **the engine owns post-processing**. The adapter only
selects *which source streams* to retrieve and asks yt-dlp to merge them when
two separate streams are required. Remuxing, transcoding and audio
extraction are performed by VyDrill's own FFmpeg layer so the user gets
predictable control over the output codec and container.
"""

from __future__ import annotations

import threading
from typing import Any

from ..domain.errors import SourceError
from ..domain.models import MediaInfo, PlaylistInfo
from ..platform.js_runtime import js_runtimes_option
from .base import SourceAdapter
from .translate import (
    build_media_info,
    build_playlist_info,
    single_item_playlist,
    translate_error,
)

try:  # pragma: no cover - import guard for environments without yt-dlp
    import yt_dlp
    from yt_dlp.utils import DownloadError, ExtractorError
except ImportError:  # pragma: no cover
    yt_dlp = None  # type: ignore[assignment]

    class DownloadError(Exception):  # type: ignore[no-redef]
        pass

    class ExtractorError(Exception):  # type: ignore[no-redef]
        pass


class YtDlpAdapter(SourceAdapter):
    """Base class for adapters backed by yt-dlp."""

    #: Human-readable name used in error messages.
    source_label: str = "The source"

    #: Maximum playlist size requested in one discovery call.
    max_playlist_entries: int = 5000

    def __init__(
        self,
        *,
        proxy: str | None = None,
        cookies_from_browser: str | None = None,
        js_runtime_path: str | None = None,
    ) -> None:
        self.proxy = proxy
        self.cookies_from_browser = cookies_from_browser
        self.js_runtime_path = js_runtime_path

    # -- plumbing -----------------------------------------------------------

    def _require_yt_dlp(self) -> None:
        if yt_dlp is None:  # pragma: no cover
            raise SourceError(
                "yt-dlp is not installed in the VyDrill engine.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            )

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
        # Several sites answer with a challenge page that only a JavaScript
        # runtime can solve. yt-dlp needs to be told which runtime to use.
        runtimes = js_runtimes_option(self.js_runtime_path)
        if runtimes:
            opts["js_runtimes"] = runtimes
        if cancel_event is not None:
            opts["progress_hooks"] = [lambda d: _check_cancel(d, cancel_event)]
            opts["postprocessor_hooks"] = [lambda d: _check_cancel(d, cancel_event)]
        return opts

    def _extract(
        self,
        url: str,
        *,
        noplaylist: bool,
        extract_flat: bool | str = False,
        playlistend: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run one yt-dlp extraction and return the raw info dictionary."""
        self._require_yt_dlp()
        opts = self._base_opts(cancel_event)
        opts["noplaylist"] = noplaylist
        opts["extract_flat"] = extract_flat
        if playlistend is not None:
            opts["playlistend"] = playlistend

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(url, download=False)
        except DownloadError as exc:
            raise translate_error(exc, source_label=self.source_label) from exc
        except ExtractorError as exc:  # pragma: no cover - usually wrapped
            raise translate_error(exc, source_label=self.source_label) from exc

        if not raw:
            raise translate_error(
                RuntimeError("no information returned"), source_label=self.source_label
            )
        return raw

    # -- discovery ----------------------------------------------------------

    def discover(self, url: str, *, cancel_event: threading.Event | None = None) -> MediaInfo:
        """Return metadata and the full format inventory for one item."""
        raw = self._extract(url, noplaylist=True, cancel_event=cancel_event)
        if raw.get("_type") == "playlist":
            entries = raw.get("entries") or []
            first = next((e for e in entries if e), None)
            if first is None:
                raise translate_error(
                    RuntimeError("playlist contains no playable items"),
                    source_label=self.source_label,
                )
            raw = first
        return build_media_info(raw, adapter_key=self.capabilities.key)

    def discover_playlist(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Return playlist metadata and its ordered entries."""
        raw = self._extract(
            url,
            noplaylist=False,
            extract_flat="in_playlist",
            playlistend=self.max_playlist_entries,
            cancel_event=cancel_event,
        )
        if raw.get("_type") != "playlist":
            # A single item was given — present it as a one-item playlist.
            info = build_media_info(raw, adapter_key=self.capabilities.key)
            return single_item_playlist(
                info, url=url, adapter_key=self.capabilities.key
            )
        return build_playlist_info(raw, adapter_key=self.capabilities.key, url=url)

    def discover_any(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo | PlaylistInfo:
        """Return a playlist or a single item, deciding from the extraction.

        One round trip is enough: yt-dlp reports ``_type == "playlist"`` when
        the URL resolves to a collection, whatever the URL looked like.
        """
        noplaylist = not self.is_playlist_url(url)
        raw = self._extract(
            url,
            noplaylist=noplaylist,
            extract_flat=False if noplaylist else "in_playlist",
            playlistend=None if noplaylist else self.max_playlist_entries,
            cancel_event=cancel_event,
        )
        if raw.get("_type") == "playlist":
            return build_playlist_info(raw, adapter_key=self.capabilities.key, url=url)
        return build_media_info(raw, adapter_key=self.capabilities.key)

    # -- download options ---------------------------------------------------

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        """Translate a :class:`JobConfig` into yt-dlp options."""
        opts: dict[str, Any] = {}
        selector = self.build_format_selector(config, info)
        if selector:
            opts["format"] = selector

        merge_format = getattr(config, "container", None)
        processing_mode = getattr(config, "processing_mode", None)
        audio_only = processing_mode in {"AUDIO_EXTRACT", "audio_only"}
        if merge_format and not audio_only:
            opts["merge_output_format"] = merge_format

        if getattr(config, "embed_metadata", True):
            opts["postprocessors"] = [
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
            opts["ratelimit"] = parse_rate(config.limit_rate)

        return opts

    @staticmethod
    def build_format_selector(config: Any, info: MediaInfo | None = None) -> str:
        """Build a yt-dlp format selector from a job configuration.

        * An explicit ``custom_format`` always wins — it is a raw yt-dlp
          selector such as ``bestvideo[height<=1080]+bestaudio``.
        * Specific video + audio ids -> ``"<video>+<audio>"`` (a merge).
        * Video id only -> that id (a direct stream, audio may be absent).
        * Audio-only request -> ``"bestaudio/best"``.
        * Nothing specified -> ``"bv*+ba/b"`` (best video, then best with audio).
        """
        custom = getattr(config, "custom_format", None)
        if custom and str(custom).strip():
            return str(custom).strip()

        video_id = getattr(config, "video_format_id", None)
        audio_id = getattr(config, "audio_format_id", None)
        processing_mode = getattr(config, "processing_mode", None)
        audio_only = processing_mode in {"AUDIO_EXTRACT", "audio_only"}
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


def parse_rate(rate: str) -> int | None:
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


def _check_cancel(data: dict[str, Any], cancel_event: threading.Event) -> None:
    """Raise inside yt-dlp's progress hook when cancellation is requested."""
    if cancel_event.is_set():
        raise DownloadError("Cancelled by user")
