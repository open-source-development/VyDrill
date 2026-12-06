"""Streaming playback (architecture §7.4).

VyDrill can play a source straight away, without the adverts, the overlays
and the tracking a web player brings with it. Three strategies are used, and the
source decides which one applies:

**proxy**
    The source offers a single file that already carries both a video and an
    audio track. That file is streamed through the local bridge without ever
    touching the disk, so playback starts immediately and seeking works.

**live**
    The source offers a video stream and an audio stream separately — the
    usual case for modern YouTube videos above 360p. FFmpeg reads both
    streams at the same time and writes them into a **fragmented MP4** in the
    cache as it goes. The bridge serves that file while it is still being
    written, so playback starts after a second or two rather than after the
    whole video has been downloaded.

**prepare**
    The source only offers a video stream and an audio stream separately — the
    usual case for modern YouTube videos above 360p. The two are fetched once
    and merged into the cache, and the result is streamed from disk. Playback
    starts after the merge, but every site works and the result can be seeked.

Scope note: streaming retrieves content the user owns, is licensed to use, or
that the source explicitly permits. It does not bypass DRM, paywalls,
authentication, age gates or any other access control. A protected stream is
reported as unavailable rather than worked around.
"""

from __future__ import annotations

import contextlib
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..diagnostics.logging import get_logger
from ..domain.errors import SourceError, VyDrillError
from ..domain.models import MediaFormat, MediaInfo, MediaKind, PlaylistInfo, new_id
from ..media.process import audio_filter_for
from ..source_adapters.base import SourceAdapter
from ..source_adapters.registry import SourceRegistry

logger = get_logger("stream")

#: The upper bound used when the caller does not ask for a specific quality.
DEFAULT_MAX_HEIGHT = 720

#: The quality ceiling used by the compatibility player for old WebViews.
#:
#: Android's early WebViews cannot reliably decode a fragmented MP4, a
#: high H.264 profile, or a 60-frame stream.  A 360p/30-frame H.264 file is
#: the conservative common denominator that API 21 devices can play.
LEGACY_MAX_HEIGHT = 360
LEGACY_MAX_FPS = 30.0

#: Containers a browser can play back without a transcoding step.
BROWSER_CONTAINERS = frozenset({"mp4", "m4v", "webm", "mov", "m4a"})

#: The video codecs a browser can play back inside an MP4.
MP4_VIDEO_CODECS = frozenset({"avc1", "avc", "h264", "h.264", "x264", "avc3"})

#: The audio codecs a browser can play back inside an MP4.
MP4_AUDIO_CODECS = frozenset({"mp4a", "aac", "aac_latm"})

#: The audio codecs a desktop web view can play back directly.
#:
#: Music-only playback relays these bytes when the source's container is
#: browser-compatible, which means no video is fetched and no re-encode is
#: needed. Other tracks are carried through FFmpeg as AAC instead.
BROWSER_AUDIO_CODECS = MP4_AUDIO_CODECS | frozenset({"mp3", "opus", "vorbis"})

#: The content type announced for each container.
CONTENT_TYPES = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
    "flv": "video/x-flv",
    "m3u8": "application/vnd.apple.mpegurl",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
}

#: Extensions that may appear in a media URL.
#:
#: Android's early media stack chooses an extractor from the URL's file
#: extension before it reads the bytes.  The extension therefore has to name
#: the container that is actually served.  This allowlist keeps the value
#: both meaningful and safe to put in a local URL.
MEDIA_EXTENSIONS = frozenset(
    {
        "3gp",
        "aac",
        "flv",
        "m3u8",
        "m4a",
        "m4v",
        "mkv",
        "mov",
        "mp3",
        "mp4",
        "oga",
        "ogg",
        "opus",
        "wav",
        "webm",
    }
)

#: How many stream sessions may be alive at the same time.
MAX_SESSIONS = 8

#: How long the writer waits before the first fragment is cut, in
#: microseconds. One second is short enough to feel immediate and long
#: enough not to flood the file with tiny fragments.
FRAGMENT_DURATION = 1_000_000

#: How much of the stream has to be on the disk before playback may start.
LIVE_READY_BYTES = 16_384

#: How long a playback extraction is reused for.
#:
#: Looking at an item and then playing it are two steps that happen one
#: after the other, and the second one needs the very same extraction. The
#: addresses are signed and short-lived, so the memory of them is short
#: too — but long enough to save the second round trip to the source,
#: which is the slowest part of starting a stream.
PLAYBACK_CACHE_SECONDS = 120.0

#: How many items are remembered at the same time.
PLAYBACK_CACHE_SIZE = 32

#: The audio rates a live stream may be carried at, in kbps.
#:
#: The list is the same one the downloads use. The highest rate that is
#: offered is the one the streaming services themselves use for their own
#: highest quality; above it the file is much bigger and the difference is
#: inaudible.
STREAM_AUDIO_RATES = ("128", "192", "256", "320", "640")

#: The rate used when none was asked for.
DEFAULT_STREAM_BITRATE = "320"

#: The longest time one yt-dlp-owned preparation may run.
#:
#: The interface has a shorter deadline and closes the session when it is
#: reached.  This second, engine-side deadline makes sure a preparation that
#: has no client left also terminates and releases its worker thread.
PREPARE_TIMEOUT_SECONDS = 15 * 60.0


def _stream_bitrate(bitrate: str | None) -> str:
    """Return the rate the audio of a live stream is carried at.

    The rate the user chose is honoured when it is one of the rates this
    build offers; anything else falls back to the default, so a bad value
    can never make the writer fail.
    """
    wanted = (bitrate or "").strip()
    if wanted and wanted in STREAM_AUDIO_RATES:
        return f"{wanted}k"
    return f"{DEFAULT_STREAM_BITRATE}k"


def content_type_for(extension: str | None) -> str:
    """Return the MIME type announced for a container."""
    return CONTENT_TYPES.get((extension or "mp4").lower().lstrip("."), "video/mp4")


def _media_extension(extension: str | None) -> str:
    """Return a safe media extension for a playback URL.

    The bridge and the player use this value as the file name in the media
    address.  Old Android media stacks use that extension to choose an
    extractor, so it must name the real container.  An unknown or malformed
    value falls back to MP4 rather than leaking arbitrary text into a URL.
    """
    candidate = (extension or "").strip().lower().lstrip(".")
    return candidate if candidate in MEDIA_EXTENSIONS else "mp4"


@dataclass(slots=True)
class StreamSession:
    """One playback session.

    A session owns everything the bridge needs to serve the media: where it
    comes from, which headers the source expects, and — for a prepared
    stream — the file the merged result was written to.
    """

    id: str
    url: str
    title: str
    creator: str | None = None
    thumbnail: str | None = None
    duration: float | None = None

    #: ``proxy`` streams straight from the source, ``live`` writes a
    #: fragmented MP4 as it goes, ``prepare`` from the finished cache file.
    mode: str = "proxy"

    #: ``preparing``, ``ready`` or ``error``.
    status: str = "preparing"
    error: str | None = None
    percent: float = 0.0

    format_id: str | None = None
    quality_label: str | None = None
    ext: str = "mp4"
    content_type: str = "video/mp4"

    #: The direct media URL used by the proxy mode.
    upstream_url: str | None = None

    #: Headers the source expects, such as a referer.
    headers: dict[str, str] = field(default_factory=dict)

    #: The merged file used by the prepare mode, and the growing file used
    #: by the live mode.
    local_path: Path | None = None
    size_bytes: int | None = None

    #: Where the media starts, in seconds from the beginning of the source.
    #:
    #: A stream that is opened at a position — because the user changed the
    #: quality half-way through a video — begins there instead of at the
    #: start. The player adds this offset to every timestamp it shows, so
    #: the timeline the user sees is the timeline of the source.
    start_seconds: float = 0.0

    #: The loudness enhancement that was applied to the audio, if any.
    #:
    #: The audio of a stream can be levelled to the same target the
    #: downloads use, which means the audio is re-encoded on the way past.
    #: The session says so, so the interface can tell the user what it is
    #: listening to.
    audio_enhance: str | None = None

    #: The rate the audio is carried at, in kbps, when it is re-encoded.
    audio_bitrate: str | None = None

    #: Whether this session carries only the source's audio track.
    #:
    #: A music-only session never downloads or decodes a video stream. The
    #: interface uses this to hide the picture and explain the reduced data
    #: use to the user.
    audio_only: bool = False

    #: The writer that fills the live file. It is not part of the payload.
    process: Any = field(default=None, repr=False)

    #: Cancellation for yt-dlp-owned preparation work.
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    #: Whether the session was closed on purpose. A writer that is stopped
    #: because the session is closing is not a failure.
    stopping: bool = False

    created_at: float = field(default_factory=time.time)

    @property
    def ready(self) -> bool:
        """Whether the session can be played back right now."""
        return self.status == "ready"

    def to_dict(self) -> dict[str, Any]:
        """Render the session for the IPC boundary."""
        return {
            "session_id": self.id,
            "url": self.url,
            "title": self.title,
            "creator": self.creator,
            "thumbnail": self.thumbnail,
            "duration": self.duration,
            "mode": self.mode,
            "status": self.status,
            "error": self.error,
            "percent": round(self.percent, 2),
            "format_id": self.format_id,
            "quality_label": self.quality_label,
            "ext": self.ext,
            "content_type": self.content_type,
            "size_bytes": self.size_bytes,
            "start_seconds": round(self.start_seconds, 3),
            "audio_enhance": self.audio_enhance,
            "audio_bitrate": self.audio_bitrate,
            "audio_only": self.audio_only,
            "stream_path": f"/api/v1/stream/{self.id}.{_media_extension(self.ext)}",
            "created_at": self.created_at,
        }


class StreamService:
    """Open, track and close streaming playback sessions."""

    def __init__(
        self,
        *,
        registry: SourceRegistry,
        cache_dir: Path,
        url_policy: Any = None,
        binaries: Any = None,
        capabilities: Any = None,
        on_event: Callable[[str, str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.registry = registry
        self.cache_dir = cache_dir
        self.url_policy = url_policy
        self.binaries = binaries
        self.capabilities = capabilities
        self.on_event = on_event
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.RLock()
        #: The most recent playback extraction per item, and when it was made.
        self._playback_cache: dict[str, tuple[float, MediaInfo]] = {}

    # -- lifecycle -----------------------------------------------------------

    def stop(self) -> None:
        """Close every session and remove the cached files."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._remove_cached_file(session)

    # -- sessions ------------------------------------------------------------

    def get(self, session_id: str) -> StreamSession | None:
        """Return a session by id."""
        with self._lock:
            return self._sessions.get(session_id)

    def list_sessions(self) -> list[dict[str, Any]]:
        """Return every live session."""
        with self._lock:
            return [session.to_dict() for session in self._sessions.values()]

    def session_count(self) -> int:
        """Return how many playback sessions are still open.

        Android's foreground service belongs to the set of sessions rather
        than to one session.  Closing a stream that merely replaces another
        one must therefore leave the service running.
        """
        with self._lock:
            return len(self._sessions)

    def close(self, session_id: str) -> dict[str, Any]:
        """Close a session and remove its cached file."""
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            raise VyDrillError("Stream session not found.", code="INPUT_INVALID_OPTION")
        self._remove_cached_file(session)
        return {"ok": True, "session_id": session_id}

    # -- opening -------------------------------------------------------------

    def discover_for_playback(self, url: str, *, fresh: bool = False) -> MediaInfo:
        """Return metadata whose stream addresses another program may open.

        The extraction is remembered for a short while, so that opening the
        stream straight after looking at the item does not have to fetch the
        same thing a second time. The addresses are signed and expire, so
        the memory of them is short as well.

        ``fresh`` forces a new extraction, which is what a retry needs: the
        address that was refused must not be handed out again.
        """
        target = self._validated(url)
        adapter = self.registry.resolve(target)
        return self._playback_info(target, adapter, fresh=fresh)

    def discover_any_for_playback(
        self, url: str, *, fresh: bool = False
    ) -> MediaInfo | PlaylistInfo:
        """Return a playlist or an item, with addresses another program may open.

        The player reads the media with FFmpeg, not with the extractor that
        discovered it, so it asks for the addresses the source hands out
        freely. An item that is looked at is remembered, so that opening the
        stream straight afterwards does not fetch everything again.
        """
        target = self._validated(url)
        adapter = self.registry.resolve(target)

        if not fresh:
            cached = self._cached_playback(target)
            if cached is not None:
                return cached

        discover_any = getattr(adapter, "discover_any_for_playback", None)
        result = discover_any(target) if callable(discover_any) else adapter.discover_any(target)

        if isinstance(result, MediaInfo):
            self._remember_playback(target, result)
        return result

    def _validated(self, url: str) -> str:
        """Return the address after the policy has had its say about it."""
        target = (url or "").strip()
        if not target:
            raise VyDrillError("No URL was provided.", code="INPUT_INVALID_URL")
        if self.url_policy is not None:
            target = self.url_policy.validate_or_raise(target)
        return target

    def _playback_info(
        self, target: str, adapter: SourceAdapter, *, fresh: bool = False
    ) -> MediaInfo:
        """Return the item's metadata, reusing a recent extraction when there is one."""
        if not fresh:
            cached = self._cached_playback(target)
            if cached is not None:
                return cached

        # The addresses that are about to be read by FFmpeg or relayed by
        # the bridge are needed, so the extraction asks for addresses that
        # another program is allowed to open. An adapter that does not know
        # about the difference simply answers as it always did.
        discover_for_playback = getattr(adapter, "discover_for_playback", None)
        if callable(discover_for_playback):
            info = discover_for_playback(target)
        else:
            info = adapter.discover(target)

        self._remember_playback(target, info)
        return info

    def _cached_playback(self, target: str) -> MediaInfo | None:
        """Return a remembered extraction, when it is still fresh enough."""
        with self._lock:
            entry = self._playback_cache.get(target)
            if entry is None:
                return None
            stamp, info = entry
            if time.monotonic() - stamp > PLAYBACK_CACHE_SECONDS:
                self._playback_cache.pop(target, None)
                return None
            return info

    def _remember_playback(self, target: str, info: MediaInfo) -> None:
        """Remember an extraction, so the next request for it is answered at once."""
        with self._lock:
            stamp = time.monotonic()
            self._playback_cache[target] = (stamp, info)
            # The extraction knows the item's own address, which is not
            # always the address that was asked for: a link that carries a
            # playlist points at the same video in a different way. The
            # player asks for the item's own address, so it is remembered
            # under that one as well.
            canonical = info.url
            if canonical and canonical != target:
                self._playback_cache[canonical] = (stamp, info)
            while len(self._playback_cache) > PLAYBACK_CACHE_SIZE:
                oldest = min(
                    self._playback_cache,
                    key=lambda key: self._playback_cache[key][0],
                )
                self._playback_cache.pop(oldest, None)

    def open(
        self,
        url: str,
        *,
        format_id: str | None = None,
        max_height: int | None = DEFAULT_MAX_HEIGHT,
        start_seconds: float | None = None,
        audio_enhance: str | None = None,
        audio_bitrate: str | None = None,
        audio_only: bool = False,
        legacy_playback: bool = False,
    ) -> dict[str, Any]:
        """Open a playback session for ``url``.

        Args:
            url: The source page URL.
            format_id: A specific source format to play. When it is omitted the
                best combined stream within ``max_height`` is chosen.
            max_height: The highest quality to prefer, in pixels.
            start_seconds: Where the media should begin, in seconds from the
                start of the source. The player uses it when the user changes
                the quality half-way through a video: the new stream picks up
                at the position the old one was at instead of starting over.
                Only the **live** mode can honour it — it seeks into the
                streams before they are read. The other two modes serve the
                whole video, so they begin at the start and the player seeks
                inside them instead.
            audio_enhance: Level the loudness of the audio to the streaming
                target (``"normalise"``). The audio is re-encoded for it,
                because a copied stream cannot be filtered.
            audio_bitrate: The rate the audio is carried at, in kbps. It is
                used when the audio is re-encoded anyway.
            audio_only: Carry only the source's audio track. No video stream
                is fetched, decoded or written, which substantially reduces
                the data used while the music plays.
            legacy_playback: Use the compatibility delivery path for an old
                WebView.  The selected video is constrained to an H.264/AAC
                profile that Android's early decoders can play, and the result
                is written as a progressive MP4 instead of a fragmented one.

        Returns:
            The session payload. A session in ``prepare`` mode is still being
            merged; the interface polls :meth:`status` until it is ready.
        """
        target = (url or "").strip()
        if not target:
            raise VyDrillError("No URL was provided.", code="INPUT_INVALID_URL")

        if self.url_policy is not None:
            target = self.url_policy.validate_or_raise(target)

        adapter = self.registry.resolve(target)
        # The addresses that are about to be read by FFmpeg or relayed by
        # the bridge are needed, so the extraction asks for addresses that
        # another program is allowed to open. A recent extraction is reused
        # when there is one, so that playing an item the user has just
        # looked at does not fetch everything a second time.
        info = self._playback_info(target, adapter)
        # Some extractors can list a stream only when a JavaScript runtime is
        # enabled.  The resulting CDN address is then extractor-only and must
        # not be handed to FFmpeg or relayed by the bridge.  Such a stream is
        # fetched by yt-dlp itself into the cache instead.
        extractor_only = bool(info.raw.get("_vydrill_extractor_only"))

        if info.is_playlist:
            raise VyDrillError(
                "That URL is a playlist. Open the Playlist screen to choose an item.",
                code="INPUT_INVALID_OPTION",
            )

        chosen: MediaFormat | None
        if audio_only:
            chosen = self._choose_audio_format(info, format_id=format_id)
            audio = None
            selector = chosen.format_id
        elif legacy_playback:
            chosen, audio, selector = self._choose_legacy_format(
                info, format_id=format_id, max_height=max_height
            )
        else:
            chosen, audio, selector = self._choose_format(
                info, format_id=format_id, max_height=max_height
            )
        if chosen is None:
            raise SourceError(
                "This source did not offer a stream that can be played back.",
                code="SOURCE_NO_PLAYABLE_STREAM",
                retryable=False,
            )

        offset = max(0.0, float(start_seconds or 0.0))
        if info.duration:
            # There is nothing to play past the end of the source.
            offset = min(offset, max(0.0, info.duration - 1.0))

        session = StreamSession(
            id=new_id(),
            url=target,
            title=info.title,
            creator=info.creator,
            thumbnail=info.thumbnail,
            duration=info.duration,
            format_id=chosen.format_id,
            quality_label=chosen.quality_label,
            ext=(chosen.ext or "mp4").lower(),
            content_type=content_type_for(chosen.ext),
            start_seconds=offset,
            audio_enhance=audio_enhance,
            audio_bitrate=audio_bitrate,
            audio_only=audio_only,
        )

        if audio_only:
            if (
                not extractor_only
                and not audio_enhance
                and not audio_bitrate
                and self._browser_can_play_audio(chosen)
            ):
                # Only the audio track is relayed. The source's own bytes are
                # used, so no picture is downloaded and no re-encode costs
                # processor time.
                session.mode = "proxy"
                session.status = "ready"
                session.upstream_url = chosen.url
                session.headers = _headers_for(info, chosen)
                session.content_type = self._audio_content_type(chosen.ext)
                session.start_seconds = 0.0
            elif extractor_only:
                # The source address may be opened only by the extractor that
                # obtained it.  Let yt-dlp fetch the selected track itself.
                session.mode = "prepare"
                session.status = "preparing"
                session.ext = "mp4"
                session.content_type = "audio/mp4"
                session.start_seconds = 0.0
                self._start_prepare(
                    session,
                    adapter,
                    selector,
                    audio_only=True,
                    legacy=legacy_playback,
                )
            elif legacy_playback:
                # An old WebView cannot rely on a fragmented MP4.  The sound
                # is written as an ordinary AAC MP4 and becomes ready when
                # the file is complete.
                session.mode = "prepare"
                session.status = "preparing"
                session.ext = "mp4"
                session.content_type = "audio/mp4"
                session.start_seconds = 0.0
                self._start_audio(
                    session,
                    chosen,
                    info,
                    adapter,
                    audio_enhance=audio_enhance,
                    audio_bitrate=audio_bitrate,
                    fragmented=False,
                    legacy=True,
                )
            else:
                # The sound has to be filtered or carried at another rate, or
                # the source's codec cannot be played directly. FFmpeg writes
                # an audio-only fragmented MP4 as the track arrives.
                session.mode = "live"
                session.status = "preparing"
                # The writer always produces a fragmented MP4. Its type is
                # known before the first byte is written, so the bridge never
                # labels the growing file with the source track's container.
                session.ext = "mp4"
                session.content_type = "audio/mp4"
                self._start_audio(
                    session,
                    chosen,
                    info,
                    adapter,
                    audio_enhance=audio_enhance,
                    audio_bitrate=audio_bitrate,
                )
        elif legacy_playback:
            if (
                not extractor_only
                and chosen.kind == MediaKind.VIDEO
                and _legacy_video_can_copy(chosen)
                and _legacy_audio_can_copy(chosen)
            ):
                # A combined H.264/AAC file is already in the form an old
                # WebView understands, so it can be relayed without waiting
                # for a local copy.
                session.mode = "proxy"
                session.status = "ready"
                session.upstream_url = chosen.url
                session.headers = _headers_for(info, chosen)
                session.start_seconds = 0.0
            elif extractor_only:
                # The source address cannot be opened by FFmpeg.  yt-dlp
                # fetches and merges the selected streams itself, producing
                # the progressive file an old WebView needs.
                session.mode = "prepare"
                session.status = "preparing"
                session.ext = "mp4"
                session.content_type = "video/mp4"
                session.start_seconds = 0.0
                self._start_prepare(
                    session,
                    adapter,
                    selector,
                    legacy=True,
                )
            else:
                # Old WebViews cannot reliably play a fragmented MP4.  The
                # streams are instead written as a progressive, conservative
                # H.264/AAC file and become ready when that file is complete.
                session.mode = "prepare"
                session.status = "preparing"
                session.ext = "mp4"
                session.content_type = "video/mp4"
                session.start_seconds = 0.0
                self._start_live(
                    session,
                    chosen,
                    audio,
                    info,
                    adapter,
                    max_height=max_height,
                    audio_enhance=audio_enhance,
                    audio_bitrate=audio_bitrate,
                    fragmented=False,
                    legacy=True,
                )
        elif chosen.kind == MediaKind.VIDEO:
            if extractor_only:
                # The source address is extractor-only, so yt-dlp has to
                # fetch it into the cache before the bridge can serve it.
                session.mode = "prepare"
                session.status = "preparing"
                session.ext = "mp4"
                session.content_type = "video/mp4"
                session.start_seconds = 0.0
                self._start_prepare(session, adapter, selector)
            elif audio_enhance or audio_bitrate:
                # The audio has to be re-encoded, so the file cannot be
                # relayed as it is: it is joined by FFmpeg instead, with the
                # audio levelled and carried at the rate that was asked for.
                session.mode = "live"
                session.status = "preparing"
                self._start_live(
                    session,
                    chosen,
                    None,
                    info,
                    adapter,
                    max_height=max_height,
                    audio_enhance=audio_enhance,
                    audio_bitrate=audio_bitrate,
                )
            else:
                # A combined stream: stream it straight from the source.
                session.mode = "proxy"
                session.status = "ready"
                session.upstream_url = chosen.url
                session.headers = _headers_for(info, chosen)
                # The upstream file begins at the start of the source, and it
                # is served whole, so the player seeks inside it instead.
                session.start_seconds = 0.0
        elif extractor_only:
            # Separate extractor-only streams are fetched by yt-dlp itself.
            session.mode = "prepare"
            session.status = "preparing"
            session.ext = "mp4"
            session.content_type = "video/mp4"
            session.start_seconds = 0.0
            self._start_prepare(session, adapter, selector)
        elif (
            audio is not None
            and self._live_plan(
                chosen,
                audio,
                audio_enhance=audio_enhance,
                audio_bitrate=audio_bitrate,
            )
            is not None
        ):
            # Separate streams that a browser can play back: write them into
            # a fragmented MP4 as they arrive, and serve that file while it
            # is still growing.
            session.mode = "live"
            session.status = "preparing"
            self._start_live(
                session,
                chosen,
                audio,
                info,
                adapter,
                max_height=max_height,
                audio_enhance=audio_enhance,
                audio_bitrate=audio_bitrate,
            )
        else:
            # Separate streams: fetch and merge them once, then play the file.
            session.mode = "prepare"
            session.status = "preparing"
            # The merged file holds the whole video, so it begins at the
            # start of the source and the player seeks inside it.
            session.start_seconds = 0.0
            self._start_prepare(session, adapter, selector)

        with self._lock:
            self._sessions[session.id] = session
            self._evict_oldest()

        logger.info(
            f"stream opened: {session.mode} {session.id} ({session.quality_label})",
            extra={"component": "stream", "correlation_id": session.id},
        )
        self._emit(session.id, "stream.opened", session.to_dict())
        return session.to_dict()

    def status(self, session_id: str) -> dict[str, Any]:
        """Return the current state of a session."""
        session = self.get(session_id)
        if session is None:
            raise VyDrillError("Stream session not found.", code="INPUT_INVALID_OPTION")
        return session.to_dict()

    # -- format selection ----------------------------------------------------

    def _choose_audio_format(
        self,
        info: MediaInfo,
        *,
        format_id: str | None,
    ) -> MediaFormat:
        """Choose the source's audio track for a music-only session.

        An explicit audio format is honoured. Otherwise the best track the
        source offers is used, preferring one that the web view can play
        without a re-encode because that also uses the least processor time.
        """
        formats = [fmt for fmt in info.formats if not fmt.has_drm]
        if format_id:
            selected = next((fmt for fmt in formats if fmt.format_id == format_id), None)
            if selected is None:
                raise VyDrillError(
                    "That format is not available for this item.",
                    code="INPUT_INVALID_OPTION",
                )
            if selected.kind != MediaKind.AUDIO_ONLY:
                raise VyDrillError(
                    "Music-only playback needs an audio-only format.",
                    code="INPUT_INVALID_OPTION",
                )
            return selected

        # This is a hard audio-only invariant: a combined audio/video format
        # can never be selected, whatever another adapter calls its kind.
        audio_formats = [
            fmt for fmt in formats if fmt.kind == MediaKind.AUDIO_ONLY
        ]
        selected = _best_audio(audio_formats)
        if selected is None:
            raise SourceError(
                "This source did not offer an audio-only track that can be played back.",
                code="SOURCE_NO_PLAYABLE_STREAM",
                retryable=False,
            )
        return selected

    @staticmethod
    def _audio_content_type(extension: str | None) -> str:
        """Return the MIME type of an audio-only source track."""
        ext = (extension or "").lower().lstrip(".")
        return {
            "m4a": "audio/mp4",
            "mp4": "audio/mp4",
            "aac": "audio/aac",
            "mp3": "audio/mpeg",
            "webm": "audio/webm",
            "ogg": "audio/ogg",
            "opus": "audio/ogg",
        }.get(ext, content_type_for(ext))

    @staticmethod
    def _browser_can_play_audio(fmt: MediaFormat) -> bool:
        """Whether the web view can play the audio track as it is.

        The container and codec both matter. A compatible track is relayed
        directly, so music-only playback never downloads a picture and does
        not need FFmpeg at all.
        """
        extension = (fmt.ext or "").lower().lstrip(".")
        compatible = {
            "m4a": MP4_AUDIO_CODECS,
            "aac": MP4_AUDIO_CODECS,
            "mp3": frozenset({"mp3"}),
            "webm": frozenset({"opus", "vorbis"}),
        }
        allowed = compatible.get(extension)
        return allowed is not None and _codec_matches(fmt.acodec, allowed)

    def _choose_format(
        self,
        info: MediaInfo,
        *,
        format_id: str | None,
        max_height: int | None,
    ) -> tuple[MediaFormat | None, MediaFormat | None, str]:
        """Pick the stream to play and the selector used to fetch it.

        Returns:
            ``(video, audio, selector)``. The video is the one the interface
            shows in the quality list; the audio is the track that has to
            be paired with it, when the source keeps them apart; the
            selector is what yt-dlp is told to fetch when the streams have
            to be merged.

        A source that keeps the video and the audio apart used to force a
        choice: the higher resolution, or the immediate start. Since the two
        streams can now be joined *while they arrive*, that choice is gone —
        the higher resolution wins, and playback still begins in seconds.
        """
        formats = [fmt for fmt in info.formats if not fmt.has_drm]
        if format_id:
            selected = next((fmt for fmt in formats if fmt.format_id == format_id), None)
            if selected is None:
                raise VyDrillError(
                    "That format is not available for this item.",
                    code="INPUT_INVALID_OPTION",
                )
            if selected.kind == MediaKind.VIDEO:
                return selected, None, _selector_for(info, selected)
            audio = _best_audio(formats)
            return selected, audio, _selector_for(info, selected)

        combined = [fmt for fmt in formats if fmt.kind == MediaKind.VIDEO]
        video_only = [fmt for fmt in formats if fmt.kind == MediaKind.VIDEO_ONLY]

        if not combined and not video_only:
            raise SourceError(
                "This source did not offer a stream that can be played back.",
                code="SOURCE_NO_PLAYABLE_STREAM",
                retryable=False,
            )

        cap = max_height or DEFAULT_MAX_HEIGHT

        def _height(fmt: MediaFormat) -> int:
            return fmt.height or 0

        # The streams that fit inside the requested quality.
        combined_within = [fmt for fmt in combined if _height(fmt) <= cap]
        video_within = [fmt for fmt in video_only if _height(fmt) <= cap]

        best_combined = _best_video(combined_within) if combined_within else None
        best_video = _best_video(video_within) if video_within else None

        if best_video is not None and (
            best_combined is None or _height(best_video) > _height(best_combined)
        ):
            # The separate streams are the higher resolution, and they can
            # be joined as they arrive, so they are worth the joining.
            audio = _best_audio(formats)
            if audio is not None:
                selector = f"{best_video.format_id}+{audio.format_id}"
                if self._live_plan(best_video, audio) is not None:
                    return best_video, audio, selector
                # They cannot be joined on the fly, so the combined stream
                # that fits the cap is the better answer: it starts at once.
                if best_combined is not None:
                    return best_combined, None, _selector_for(info, best_combined)
                return best_video, audio, selector

        if best_combined is not None:
            # A combined stream inside the requested quality: it can be
            # streamed without touching the disk at all.
            return best_combined, None, _selector_for(info, best_combined)

        if combined:
            # Nothing combined fits the cap, but a combined stream exists:
            # offer it rather than downloading a larger file.
            best = _best_video(combined)
            return best, None, _selector_for(info, best)

        # Only separate streams are available: they have to be paired.
        candidates = [fmt for fmt in video_only if _height(fmt) <= cap] or video_only
        best_video = _best_video(candidates)
        best_audio = _best_audio(formats)
        selector = best_video.format_id
        if best_audio is not None:
            selector = f"{best_video.format_id}+{best_audio.format_id}"
        return best_video, best_audio, selector

    def _choose_legacy_format(
        self,
        info: MediaInfo,
        *,
        format_id: str | None,
        max_height: int | None,
    ) -> tuple[MediaFormat, MediaFormat | None, str]:
        """Choose a format that an old Android WebView can decode.

        Early Android WebViews are reliable with progressive H.264/AAC MP4
        files, but not with every H.264 profile, 60-frame stream, or
        fragmented MP4.  A safe 360p/30-frame H.264 stream is preferred.  If
        the source has none, a video is still returned so that FFmpeg can
        transcode it into the conservative profile instead of failing before
        playback starts.
        """
        formats = [fmt for fmt in info.formats if not fmt.has_drm]
        videos = [
            fmt for fmt in formats if fmt.kind in {MediaKind.VIDEO, MediaKind.VIDEO_ONLY}
        ]
        if not videos:
            raise SourceError(
                "This source did not offer a stream that can be played back.",
                code="SOURCE_NO_PLAYABLE_STREAM",
                retryable=False,
            )

        requested = next((fmt for fmt in formats if fmt.format_id == format_id), None)
        if format_id and requested is None:
            raise VyDrillError(
                "That format is not available for this item.",
                code="INPUT_INVALID_OPTION",
            )

        cap = min(max_height or LEGACY_MAX_HEIGHT, LEGACY_MAX_HEIGHT)
        safe = [fmt for fmt in videos if _legacy_video_can_copy(fmt)]
        safe_combined = [
            fmt
            for fmt in safe
            if fmt.kind == MediaKind.VIDEO and _legacy_audio_can_copy(fmt)
        ]
        safe_video_only = [fmt for fmt in safe if fmt.kind == MediaKind.VIDEO_ONLY]
        within = [fmt for fmt in safe if (fmt.height or 0) <= cap]
        within_combined = [
            fmt
            for fmt in safe_combined
            if (fmt.height or 0) <= cap
        ]
        within_video_only = [
            fmt
            for fmt in safe_video_only
            if (fmt.height or 0) <= cap
        ]

        # An explicitly requested compatible stream is honoured.  Otherwise a
        # combined H.264/AAC file wins over a separate pair: it can be
        # relayed immediately, while the pair has to be prepared in full
        # before an old WebView can play it.
        if requested is not None and requested in within:
            chosen = requested
        elif within_combined:
            chosen = _best_video(within_combined)
        elif within_video_only:
            chosen = _best_video(within_video_only)
        elif safe_combined:
            chosen = _best_video(safe_combined)
        elif safe_video_only:
            chosen = _best_video(safe_video_only)
        else:
            # No directly playable profile exists.  Pick the least demanding
            # source that can be scaled and re-encoded by the compatibility
            # writer rather than refusing playback outright.
            within_cap = [fmt for fmt in videos if (fmt.height or 0) <= cap]
            chosen = _best_video(within_cap or videos)

        if chosen.kind == MediaKind.VIDEO:
            audio = None
            selector = chosen.format_id
        else:
            audio = _best_audio(formats)
            if audio is None:
                raise SourceError(
                    "This source did not offer an audio track that can be played back.",
                    code="SOURCE_NO_PLAYABLE_STREAM",
                    retryable=False,
                )
            selector = f"{chosen.format_id}+{audio.format_id}"
        return chosen, audio, selector

    # -- live streaming ------------------------------------------------------

    def _live_plan(
        self,
        video: MediaFormat,
        audio: MediaFormat | None,
        *,
        audio_enhance: str | None = None,
        audio_bitrate: str | None = None,
        legacy: bool = False,
    ) -> list[str] | None:
        """Return the FFmpeg codec arguments for a live stream.

        The two streams have to end up in a container a browser can play
        back. An MP4 carrying H.264 and AAC needs no re-encoding at all, so
        the copy is instant and costs no processor. When the source offers
        something else — VP9 video, Opus audio — the stream is re-encoded on
        the way past, which costs processor time but still starts playing
        straight away.

        ``None`` means the pair cannot be played back this way, and the
        caller falls back to fetching the whole thing first.

        The arguments are:

        ``-c:v copy`` / ``-c:a copy``
            No re-encoding: the source's own bytes are carried over.
        ``-c:v libx264``
            The video is re-encoded to H.264, the one codec every browser
            plays back.
        ``-c:a aac``
            The audio is re-encoded to AAC, the one audio codec every MP4
            player plays back.

        When the user asks for the audio to be **enhanced**, the audio is
        re-encoded even if the source's own codec could have been copied:
        the loudness has to be levelled, and a copied stream cannot be
        filtered. The bitrate it is carried at is then the one that was
        asked for rather than the source's own.
        """
        video_args: list[str]
        if legacy:
            if _legacy_video_can_copy(video):
                video_args = ["-c:v", "copy"]
            elif self._encoder_available("libx264"):
                video_args = [
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "23",
                    "-pix_fmt",
                    "yuv420p",
                    "-profile:v",
                    "baseline",
                    "-level:v",
                    "3.1",
                    "-vf",
                    "scale=-2:'min(360,ih)'",
                    "-r",
                    "30",
                ]
            else:
                return None
        elif _codec_matches(video.vcodec, MP4_VIDEO_CODECS) and _is_progressive(video):
            video_args = ["-c:v", "copy"]
        elif self._encoder_available("libx264"):
            video_args = [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
            ]
        else:
            return None

        # A combined stream carries its own sound, and the source's own
        # bitrate is then the one the format reports.
        source_rate = audio.abr if audio is not None else video.abr
        # The loudness filter leaves its output at the very high rate it
        # measures the true peak at, so the rate the source carried is put
        # back explicitly. Without it the stream would carry audio at
        # twice the rate it had, for no gain at all.
        sample_rate = audio.asr if audio is not None else video.asr
        audio_args: list[str] | None
        if legacy and audio is None and not _legacy_audio_can_copy(video):
            if not self._encoder_available("aac"):
                return None
            audio_args = ["-c:a", "aac", "-b:a", "128k"]
        else:
            audio_args = self._audio_plan(
                audio,
                audio_enhance,
                audio_bitrate,
                source_rate=source_rate,
                sample_rate=sample_rate,
                legacy=legacy,
            )
        if audio_args is None:
            return None

        return [*video_args, *audio_args]

    def _audio_plan(
        self,
        audio: MediaFormat | None,
        audio_enhance: str | None,
        audio_bitrate: str | None,
        *,
        source_rate: float | None = None,
        sample_rate: int | None = None,
        legacy: bool = False,
    ) -> list[str] | None:
        """Return the FFmpeg arguments for the audio of a live stream.

        The audio is re-encoded when it has to be: a copied stream cannot
        be filtered, and it cannot be carried at a different rate either.
        It is copied — which is instant and loses nothing — when neither
        was asked for.
        """
        filter_chain = audio_filter_for(audio_enhance)
        wanted_rate = (audio_bitrate or "").strip()

        if filter_chain or wanted_rate:
            # The source already carries the rate that was asked for, so
            # there is nothing to gain by re-encoding it — unless the
            # loudness has to be levelled, which always needs an
            # encoder.
            already_high_enough = (
                not filter_chain
                and wanted_rate
                and source_rate is not None
                and source_rate >= int(wanted_rate)
            )
            if not already_high_enough:
                if not self._encoder_available("aac"):
                    return None
                args = ["-c:a", "aac", "-b:a", _stream_bitrate(audio_bitrate)]
                if filter_chain:
                    args += ["-af", filter_chain]
                if sample_rate and sample_rate > 0:
                    args += ["-ar", str(int(sample_rate))]
                return args

        if audio is None:
            # A combined stream that carries its own audio: the audio is
            # copied over, which is instant and loses nothing.
            return ["-c:a", "copy"]

        if _codec_matches(audio.acodec, MP4_AUDIO_CODECS):
            return ["-c:a", "copy"]
        if legacy:
            if self._encoder_available("aac"):
                return ["-c:a", "aac", "-b:a", "128k"]
            return None
        if self._encoder_available("aac"):
            return ["-c:a", "aac", "-b:a", _stream_bitrate(audio_bitrate)]
        return None

    def _encoder_available(self, name: str) -> bool:
        """Whether the installed FFmpeg can use this encoder."""
        if self.capabilities is None:
            return False
        try:
            snapshot = self.capabilities()
        except Exception:  # pragma: no cover - defensive
            return False
        encoders = getattr(snapshot, "encoders", None) or set()
        return name.lower() in encoders

    def _refresh_for_retry(
        self,
        session: StreamSession,
        adapter: SourceAdapter,
        max_height: int | None,
        legacy: bool = False,
    ) -> tuple[MediaFormat, MediaFormat | None, MediaInfo] | None:
        """Extract the item afresh, so the writer gets a usable address.

        The source hands out a signed address that is only valid for a
        while, and some sources only let the extractor itself open it. A new
        extraction produces a new address, and the extraction asks for one
        that another program may open.

        ``None`` means the retry is not possible — the item could not be
        read again, or it no longer offers the streams the session was
        opened with.

        The second element of the tuple is ``None`` when the source now
        offers a **combined** stream: one file that carries both a picture
        and a sound, which is read as a single input.
        """
        try:
            # A fresh extraction is required: the remembered one is the very
            # address the source refused.
            info = self._playback_info(session.url, adapter, fresh=True)
        except Exception as exc:
            logger.info(
                f"live stream could not be re-extracted: {exc}",
                extra={"component": "stream", "correlation_id": session.id},
            )
            return None

        chosen: MediaFormat | None
        audio: MediaFormat | None
        if legacy:
            chosen, audio, _ = self._choose_legacy_format(
                info, format_id=session.format_id, max_height=max_height
            )
        else:
            chosen, audio, _ = self._choose_format(
                info, format_id=session.format_id, max_height=max_height
            )
        if chosen is None:
            return None
        if chosen.kind == MediaKind.VIDEO:
            # The source now offers a combined stream, which is read as one
            # input rather than as a pair.
            return chosen, None, info
        if audio is None:
            return None
        return chosen, audio, info

    def _start_audio(
        self,
        session: StreamSession,
        audio: MediaFormat,
        info: MediaInfo,
        adapter: SourceAdapter,
        *,
        audio_enhance: str | None = None,
        audio_bitrate: str | None = None,
        fragmented: bool = True,
        legacy: bool = False,
    ) -> None:
        """Write an audio-only fragmented MP4 as the track arrives.

        This path is used when the source's codec cannot be played directly,
        or when the sound has to be levelled or carried at a chosen rate. No
        video input is opened at all, so the data used is only the audio
        track.
        """

        def worker() -> None:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                target = self.cache_dir / f"{session.id}.mp4"
                session.local_path = target

                ffmpeg = self._ffmpeg_path()
                if ffmpeg is None:
                    raise SourceError(
                        "FFmpeg is not available, so the audio stream cannot be prepared.",
                        code="SOURCE_ADAPTER_UNAVAILABLE",
                        retryable=False,
                    )

                current_audio, current_info = audio, info
                for attempt in (1, 2):
                    plan = self._audio_plan(
                        current_audio,
                        audio_enhance,
                        audio_bitrate,
                        source_rate=current_audio.abr,
                        sample_rate=current_audio.asr,
                        legacy=legacy,
                    )
                    if plan is None:
                        raise SourceError(
                            "This audio track cannot be carried for playback.",
                            code="SOURCE_NO_PLAYABLE_STREAM",
                            retryable=False,
                        )

                    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
                    command += self._input_arguments(
                        current_audio, current_info, session.start_seconds
                    )
                    command += ["-map", "0:a:0"]
                    command += plan
                    if fragmented:
                        command += [
                            "-movflags",
                            "frag_keyframe+empty_moov+default_base_moof",
                        ]
                        command += ["-frag_duration", str(FRAGMENT_DURATION)]
                    else:
                        command += ["-movflags", "+faststart"]
                    command += ["-flush_packets", "1"]
                    command += ["-progress", "pipe:1", "-nostats"]
                    command += ["-f", "mp4", str(target)]

                    logger.info(
                        f"music-only stream: {' '.join(command)}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )

                    process = subprocess.Popen(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    session.process = process

                    complaints: list[bytes] = []
                    log_path = target.with_suffix(".ffmpeg.log")
                    drain = threading.Thread(
                        target=self._drain_output,
                        args=(process, complaints, log_path),
                        name=f"vydrill-audio-log-{session.id[:8]}",
                        daemon=True,
                    )
                    drain.start()

                    reader = threading.Thread(
                        target=self._read_progress,
                        args=(session, process),
                        name=f"vydrill-audio-progress-{session.id[:8]}",
                        daemon=True,
                    )
                    reader.start()

                    code = process.wait()
                    drain.join(timeout=5)

                    if session.stopping:
                        logger.info(
                            "music-only stream stopped with the session",
                            extra={"component": "stream", "correlation_id": session.id},
                        )
                        return
                    if code == 0:
                        break

                    detail = b"".join(complaints).decode("utf-8", errors="replace").strip()
                    reason = _exit_reason(code)
                    logger.warning(
                        f"music-only stream writer stopped: {reason} {detail[:400]}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )

                    if attempt == 1 and _is_access_denied(detail):
                        refreshed = self._playback_info(session.url, adapter, fresh=True)
                        replacement = next(
                            (
                                fmt
                                for fmt in refreshed.formats
                                if fmt.format_id == current_audio.format_id
                                and fmt.kind == MediaKind.AUDIO_ONLY
                                and not fmt.has_drm
                            ),
                            None,
                        )
                        if replacement is not None:
                            current_audio, current_info = replacement, refreshed
                            continue

                    raise SourceError(
                        f"The audio stream could not be prepared: {reason}"
                        + (f" — {detail[:200]}" if detail else ""),
                        code="SOURCE_NO_PLAYABLE_STREAM",
                        retryable=False,
                    )

                session.ext = "mp4"
                session.content_type = "audio/mp4"
                session.size_bytes = target.stat().st_size
                session.percent = 100.0
                if session.status == "preparing":
                    session.status = "ready"
                self._emit(session.id, "stream.ready", session.to_dict())

            except Exception as exc:
                if session.stopping:
                    logger.info(
                        f"music-only stream stopped with the session: {exc}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )
                    return
                session.status = "error"
                session.error = _failure_message(exc, adapter)
                logger.warning(
                    f"music-only stream failed: {exc}",
                    extra={"component": "stream", "correlation_id": session.id},
                )
                self._emit(session.id, "stream.failed", session.to_dict())
            finally:
                session.process = None

        threading.Thread(
            target=worker,
            name=f"vydrill-audio-{session.id[:8]}",
            daemon=True,
        ).start()

    def _start_live(
        self,
        session: StreamSession,
        video: MediaFormat,
        audio: MediaFormat | None,
        info: MediaInfo,
        adapter: SourceAdapter,
        *,
        max_height: int | None = DEFAULT_MAX_HEIGHT,
        audio_enhance: str | None = None,
        audio_bitrate: str | None = None,
        fragmented: bool = True,
        legacy: bool = False,
    ) -> None:
        """Write the streams into a fragmented MP4 as they arrive.

        The file is *fragmented*: the header is written first and the media
        follows in small pieces. That is what makes it playable while it is
        still being written — a plain MP4 keeps its header at the end and
        cannot be played until the last byte is there.

        ``audio`` is ``None`` when the source offers a **combined** stream —
        one file that already carries both a picture and a sound. Such a
        file is read as a single input, and its two tracks are taken from
        that one input rather than from a pair.
        """
        # The writer always produces an MP4, even when the source offered a
        # different container.  The extension in the playback URL must name
        # the bytes that are served, or Android's media stack may choose the
        # wrong extractor before it reads them.
        session.ext = "mp4"
        session.content_type = "audio/mp4" if session.audio_only else "video/mp4"

        def worker() -> None:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                target = self.cache_dir / f"{session.id}.mp4"
                session.local_path = target

                ffmpeg = self._ffmpeg_path()
                if ffmpeg is None:
                    raise SourceError(
                        "FFmpeg is not available, so the stream cannot be prepared.",
                        code="SOURCE_ADAPTER_UNAVAILABLE",
                        retryable=False,
                    )

                # The address of the streams is held in local names of
                # its own: a retry replaces them, and the names of the
                # enclosing function belong to it.
                current_video, current_audio, current_info = video, audio, info

                for attempt in (1, 2):
                    plan = self._live_plan(
                        current_video,
                        current_audio,
                        audio_enhance=audio_enhance,
                        audio_bitrate=audio_bitrate,
                        legacy=legacy,
                    )
                    if plan is None:
                        raise SourceError(
                            "This source cannot be played back while it is being fetched.",
                            code="SOURCE_NO_PLAYABLE_STREAM",
                            retryable=False,
                        )

                    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
                    command += self._input_arguments(
                        current_video, current_info, session.start_seconds
                    )
                    if current_audio is None:
                        # A combined stream: both tracks are in the one
                        # input that was just opened.
                        command += ["-map", "0:v:0", "-map", "0:a:0"]
                    else:
                        command += self._input_arguments(
                            current_audio, current_info, session.start_seconds
                        )
                        command += ["-map", "0:v:0", "-map", "1:a:0"]
                    command += plan
                    if fragmented:
                        # ``empty_moov`` writes the header up front and
                        # ``default_base_moof`` gives every fragment its own
                        # header, which makes the file playable while it grows.
                        # ``frag_keyframe`` starts every fragment on a key frame,
                        # so the player can enter the stream at any point of it.
                        command += [
                            "-movflags",
                            "frag_keyframe+empty_moov+default_base_moof",
                        ]
                        command += ["-frag_duration", str(FRAGMENT_DURATION)]
                    else:
                        # The compatibility player needs an ordinary, seekable
                        # MP4.  Its index is moved to the front when the file
                        # is complete, so an old WebView can start it.
                        command += ["-movflags", "+faststart"]
                    # Without this the writer holds the bytes back in its own
                    # buffer and the file only appears on the disk at the end.
                    command += ["-flush_packets", "1"]
                    command += ["-progress", "pipe:1", "-nostats"]
                    command += ["-f", "mp4", str(target)]

                    logger.info(
                        f"live stream: {' '.join(command)}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )

                    process = subprocess.Popen(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    session.process = process

                    # FFmpeg's diagnostics are drained as they arrive: a pipe
                    # nobody reads fills up, and then FFmpeg stops. The last
                    # lines are also written next to the stream, so a failure
                    # can be read afterwards.
                    complaints: list[bytes] = []
                    log_path = target.with_suffix(".ffmpeg.log")
                    drain = threading.Thread(
                        target=self._drain_output,
                        args=(process, complaints, log_path),
                        name=f"vydrill-stream-log-{session.id[:8]}",
                        daemon=True,
                    )
                    drain.start()

                    reader = threading.Thread(
                        target=self._read_progress,
                        args=(session, process),
                        name=f"vydrill-stream-progress-{session.id[:8]}",
                        daemon=True,
                    )
                    reader.start()

                    code = process.wait()
                    drain.join(timeout=5)

                    if session.stopping:
                        # The session was closed while the writer was running.
                        # That is the user's decision, not a failure.
                        logger.info(
                            "live stream stopped with the session",
                            extra={"component": "stream", "correlation_id": session.id},
                        )
                        return

                    if code == 0:
                        break

                    detail = b"".join(complaints).decode("utf-8", errors="replace").strip()
                    reason = _exit_reason(code)
                    logger.warning(
                        f"live stream writer stopped: {reason} {detail[:400]}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )

                    # The source refused the address it handed out. The
                    # address has expired, or it is one that only the
                    # extractor itself may open. A fresh extraction gives a
                    # new address — and, when that is what went wrong, one
                    # from a client that hands them out freely.
                    if attempt == 1 and _is_access_denied(detail):
                        refreshed = self._refresh_for_retry(
                            session, adapter, max_height, legacy=legacy
                        )
                        if refreshed is not None:
                            current_video, current_audio, current_info = refreshed
                            logger.info(
                                "live stream retrying with a freshly extracted address",
                                extra={"component": "stream", "correlation_id": session.id},
                            )
                            continue

                    raise SourceError(
                        f"The stream could not be prepared: {reason}"
                        + (f" — {detail[:200]}" if detail else ""),
                        code="SOURCE_NO_PLAYABLE_STREAM",
                        retryable=False,
                    )

                session.size_bytes = target.stat().st_size
                session.percent = 100.0
                if session.status == "preparing":
                    session.status = "ready"
                self._emit(session.id, "stream.ready", session.to_dict())

            except Exception as exc:
                if session.stopping:
                    # The session was closed while the writer was running.
                    logger.info(
                        f"live stream stopped with the session: {exc}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )
                    return
                session.status = "error"
                session.error = _failure_message(exc, adapter)
                logger.warning(
                    f"live stream failed: {exc}",
                    extra={"component": "stream", "correlation_id": session.id},
                )
                self._emit(session.id, "stream.failed", session.to_dict())
            finally:
                session.process = None

        threading.Thread(
            target=worker,
            name=f"vydrill-stream-{session.id[:8]}",
            daemon=True,
        ).start()

    def _read_progress(self, session: StreamSession, process: Any) -> None:
        """Follow FFmpeg's progress report and update the session.

        The session becomes **ready** as soon as there is enough of the
        stream on the disk to play: the player does not have to wait for the
        whole video, only for the first seconds of it.
        """
        stream = process.stdout
        if stream is None:
            return
        duration = session.duration or 0.0
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                key, _, value = line.partition("=")
                if key == "out_time_us" and duration > 0:
                    with contextlib.suppress(ValueError):
                        session.percent = min(99.0, int(value) / (duration * 1_000_000) * 100)
                elif key == "total_size" and session.local_path is not None:
                    with contextlib.suppress(ValueError):
                        session.size_bytes = int(value)
                self._promote_if_playable(session)
        except Exception:  # pragma: no cover - defensive
            return

    @staticmethod
    def _promote_if_playable(session: StreamSession) -> None:
        """Make the session playable once enough of the stream has arrived."""
        if (
            session.status != "preparing"
            or session.mode != "live"
            or session.local_path is None
        ):
            return
        try:
            size = session.local_path.stat().st_size
        except OSError:
            return
        if size < LIVE_READY_BYTES:
            return
        session.status = "ready"
        session.size_bytes = size
        logger.info(
            f"stream is playable: {size} bytes",
            extra={"component": "stream", "correlation_id": session.id},
        )

    @staticmethod
    def _drain_output(
        process: Any,
        complaints: list[bytes],
        log_path: Path | None = None,
    ) -> None:
        """Read FFmpeg's diagnostics so that its pipe never fills up.

        The last few lines are kept in memory for the error message, and all
        of them are written to a log file next to the stream, so a failure
        can be looked at afterwards.
        """
        stream = process.stderr
        if stream is None:
            return
        try:
            with log_path.open("wb") if log_path is not None else contextlib.nullcontext() as handle:
                for raw in iter(stream.readline, b""):
                    # Only the last few lines are kept: the message that
                    # matters is the one at the end.
                    complaints.append(raw)
                    if len(complaints) > 20:
                        complaints.pop(0)
                    if handle is not None:
                        with contextlib.suppress(OSError):
                            handle.write(raw)
        except Exception:  # pragma: no cover - defensive
            return

    def _input_arguments(
        self, fmt: MediaFormat, info: MediaInfo, start_seconds: float = 0.0
    ) -> list[str]:
        """Return the FFmpeg arguments that read one upstream stream.

        The headers the source handed out with the format are replayed:
        several sites refuse a request that arrives without their referer
        or their user agent.

        ``start_seconds`` seeks into the stream before it is read, so a
        session that opens at a position starts there instead of fetching
        everything that came before it.
        """
        arguments: list[str] = []
        headers = _headers_for(info, fmt)
        if headers:
            block = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
            arguments += ["-headers", block]
        if start_seconds > 0:
            arguments += ["-ss", f"{start_seconds:.3f}"]
        arguments += ["-i", fmt.url]
        return arguments

    def _ffmpeg_path(self) -> str | None:
        """Return the FFmpeg binary, when it is known."""
        if self.binaries is None:
            return None
        try:
            return str(self.binaries.ffmpeg_path())
        except Exception:
            return None

    # -- preparation ---------------------------------------------------------

    def _start_prepare(
        self,
        session: StreamSession,
        adapter: SourceAdapter,
        selector: str,
        *,
        audio_only: bool = False,
        legacy: bool = False,
    ) -> None:
        """Fetch and merge the selected streams in the background."""
        # The merge target is MP4.  The final file can refine the extension
        # once the writer has finished, but the URL must already carry a
        # meaningful media extension while the session is being prepared.
        session.ext = "mp4"
        session.content_type = "audio/mp4" if audio_only else "video/mp4"

        def worker() -> None:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                template = str(self.cache_dir / session.id) + ".%(ext)s"

                options = adapter.prepare_stream_options(
                    url=session.url,
                    format_selector=selector,
                    outtmpl=template,
                    merge_format="mp4",
                    on_progress=self._progress_reporter(session),
                    ffmpeg_location=self._ffmpeg_location(),
                )
                if not options:
                    raise SourceError(
                        "This source cannot be prepared for playback.",
                        code="SOURCE_NO_PLAYABLE_STREAM",
                        retryable=False,
                    )

                try:
                    import yt_dlp
                except ImportError as exc:  # pragma: no cover
                    raise SourceError(
                        "yt-dlp is not available in the VyDrill engine.",
                        code="SOURCE_ADAPTER_UNAVAILABLE",
                        retryable=False,
                    ) from exc

                with yt_dlp.YoutubeDL(options) as ydl:
                    ydl.download([session.url])

                produced = self._find_prepared_file(session.id)
                if produced is None:
                    raise SourceError(
                        "The source returned no playable file.",
                        code="SOURCE_NO_PLAYABLE_STREAM",
                        retryable=False,
                    )
                if session.stopping or session.cancel_event.is_set():
                    return

                if legacy:
                    # A merged source file can still use a newer H.264 profile
                    # or an audio codec that the early Android media stack
                    # cannot decode.  Convert it to the conservative
                    # progressive H.264/AAC form that an old WebView needs.
                    # Audio-only sessions receive the same AAC guarantee.
                    produced = self._make_legacy_compatible(
                        session,
                        produced,
                        audio_only=audio_only,
                    )

                session.local_path = produced
                session.size_bytes = produced.stat().st_size
                session.ext = produced.suffix.lstrip(".").lower() or "mp4"
                session.content_type = (
                    self._audio_content_type(session.ext)
                    if audio_only
                    else content_type_for(session.ext)
                )
                session.status = "ready"
                session.percent = 100.0
                self._emit(session.id, "stream.ready", session.to_dict())

            except Exception as exc:
                if session.stopping or session.cancel_event.is_set():
                    logger.info(
                        f"stream preparation stopped with the session: {exc}",
                        extra={"component": "stream", "correlation_id": session.id},
                    )
                    return
                session.status = "error"
                session.error = _failure_message(exc, adapter)
                logger.warning(
                    f"stream preparation failed: {exc}",
                    extra={"component": "stream", "correlation_id": session.id},
                )
                self._emit(session.id, "stream.failed", session.to_dict())

        threading.Thread(
            target=worker,
            name=f"vydrill-stream-{session.id[:8]}",
            daemon=True,
        ).start()

    def _make_legacy_compatible(
        self,
        session: StreamSession,
        produced: Path,
        *,
        audio_only: bool = False,
    ) -> Path:
        """Convert a prepared file to the old-WebView compatibility profile.

        Video is progressive H.264/AAC at no more than 360p/30 frames, with
        the index moved to the front.  An audio-only file is ordinary
        progressive AAC in an MP4 container.  Both are the common
        denominator that Android's early media stack can decode reliably.
        """
        ffmpeg = self._ffmpeg_path()
        if ffmpeg is None:
            raise SourceError(
                "FFmpeg is not available, so the compatibility copy cannot be prepared.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            )
        if not self._encoder_available("aac") or (
            not audio_only and not self._encoder_available("libx264")
        ):
            raise SourceError(
                "This build cannot create the compatibility copy needed by the old WebView.",
                code="SOURCE_ADAPTER_UNAVAILABLE",
                retryable=False,
            )

        suffix = "-legacy-audio.mp4" if audio_only else "-legacy.mp4"
        target = self.cache_dir / f"{session.id}{suffix}"
        command = [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(produced),
        ]
        if audio_only:
            command += [
                "-map",
                "0:a:0",
                "-vn",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
            ]
        else:
            command += [
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-profile:v",
                "baseline",
                "-level:v",
                "3.1",
                "-vf",
                "scale=-2:'min(360,ih)'",
                "-r",
                "30",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
            ]
        command += [
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(target),
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        session.process = process
        started_at = time.monotonic()
        while process.poll() is None:
            if session.cancel_event.is_set() or session.stopping:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                raise RuntimeError("The compatibility copy was cancelled.")
            if time.monotonic() - started_at > PREPARE_TIMEOUT_SECONDS:
                session.cancel_event.set()
                process.terminate()
                raise RuntimeError(
                    "The compatibility copy exceeded its fifteen-minute deadline."
                )
            time.sleep(0.2)
        details = b""
        if process.stderr is not None:
            details = process.stderr.read() or b""
        if process.returncode != 0:
            detail = details.decode("utf-8", errors="replace").strip()
            raise SourceError(
                "The compatibility copy could not be created: "
                + (detail[:240] if detail else "FFmpeg stopped unexpectedly."),
                code="SOURCE_NO_PLAYABLE_STREAM",
                retryable=False,
            )
        session.process = None
        with contextlib.suppress(OSError):
            produced.unlink()
        return target

    def _progress_reporter(self, session: StreamSession) -> Callable[[dict[str, Any]], None]:
        """Build a yt-dlp progress hook that updates the session."""
        started_at = time.monotonic()

        def hook(data: dict[str, Any]) -> None:
            if session.cancel_event.is_set() or session.stopping:
                raise RuntimeError("The playback preparation was cancelled.")
            if time.monotonic() - started_at > PREPARE_TIMEOUT_SECONDS:
                session.cancel_event.set()
                raise RuntimeError(
                    "The playback preparation exceeded its fifteen-minute deadline."
                )
            status = data.get("status")
            if status == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                downloaded = data.get("downloaded_bytes") or 0
                if total:
                    session.percent = min(99.0, downloaded / total * 100.0)
            elif status == "finished":
                session.percent = 99.0

        return hook

    def _ffmpeg_location(self) -> str | None:
        """Return the exact FFmpeg executable for yt-dlp, when it is known.

        yt-dlp accepts either a folder or an executable.  The executable is
        required by Android, where FFmpeg is packaged as
        ``libffmpegbin.so``: from that exact name yt-dlp derives the sibling
        ``libffprobebin.so`` used for probing.
        """
        if self.binaries is None:
            return None
        try:
            return str(self.binaries.ffmpeg_path())
        except Exception:
            return None

    def _find_prepared_file(self, session_id: str) -> Path | None:
        """Find the merged file the preparation produced.

        The lookup is a literal prefix match inside the cache directory, never
        a glob: a session id is generated by VyDrill and never contains a glob
        metacharacter, but the prefix rule keeps the two consistent.
        """
        prefix = f"{session_id}."
        try:
            entries = sorted(self.cache_dir.iterdir())
        except OSError:
            return None
        best: Path | None = None
        best_size = -1
        for entry in entries:
            if not entry.name.startswith(prefix) or not entry.is_file():
                continue
            if entry.suffix.lower() in {".part", ".ytdl", ".temp", ".json"}:
                continue
            size = entry.stat().st_size
            if size > best_size:
                best = entry
                best_size = size
        return best if best_size > 0 else None

    # -- helpers -------------------------------------------------------------

    def _remove_cached_file(self, session: StreamSession) -> None:
        """Stop the writer, if there is one, and delete the file it wrote.

        The session is marked as stopping first, so the writer knows that
        it was asked to stop rather than having failed.
        """
        session.stopping = True
        session.cancel_event.set()
        process = session.process
        if process is not None:
            with contextlib.suppress(Exception):
                process.terminate()
                process.wait(timeout=5)
            session.process = None

        if session.local_path is None:
            return
        with contextlib.suppress(OSError):
            session.local_path.unlink()
        with contextlib.suppress(OSError):
            session.local_path.with_suffix(".ffmpeg.log").unlink()

    def _evict_oldest(self) -> None:
        """Close the oldest sessions when too many are open."""
        while len(self._sessions) > MAX_SESSIONS:
            oldest = min(self._sessions.values(), key=lambda item: item.created_at)
            self._sessions.pop(oldest.id, None)
            self._remove_cached_file(oldest)

    def _emit(self, session_id: str, event_type: str, payload: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(session_id, event_type, payload)
        except Exception:  # pragma: no cover - defensive
            logger.debug("stream event sink failed", extra={"component": "stream"})


def _failure_message(exc: Exception, adapter: SourceAdapter) -> str:
    """Return the message shown to the user when playback cannot start.

    A source that withheld its streams fails with a message that names the
    symptom but not the cause. The adapter's own wording names the missing
    piece, so it is used whenever the failure is the challenge-solver one.
    """
    from ..source_adapters.translate import translate_error

    code = getattr(exc, "code", None)
    if code == "SOURCE_CHALLENGE_FAILED":
        return adapter.challenge_failure_message()

    translated = translate_error(exc, source_label="The source")
    if translated.code == "SOURCE_CHALLENGE_FAILED":
        return adapter.challenge_failure_message()
    return str(exc)[:400]


def _exit_reason(code: int) -> str:
    """Describe why a writer process stopped.

    A process killed by a signal reports a negative code, and the signal
    says more than the number alone: a broken pipe means the reader went
    away, a terminate means somebody asked it to stop.
    """
    if code < 0:
        try:
            name = signal.Signals(-code).name
        except ValueError:  # pragma: no cover - unusual signal
            name = f"signal {-code}"
        if name == "SIGPIPE":
            return "the reader stopped before the stream was finished."
        if name in {"SIGTERM", "SIGINT"}:
            return "the writer was stopped."
        if name == "SIGKILL":
            return "the writer was killed — the machine may be out of memory."
        return f"the writer was stopped by {name}."
    return f"the writer stopped with the exit code {code}."


def _is_access_denied(detail: str) -> bool:
    """Whether the source refused the address the writer was given.

    The answer comes as *"403 Forbidden"* — or the longer *"Server returned
    403 Forbidden (access denied)"* — and it means the address is not usable:
    it has expired, or the source only lets its own extractor open it.
    Either way, a fresh extraction is worth trying.
    """
    lowered = detail.lower()
    return "403" in lowered or "forbidden" in lowered or "access denied" in lowered


def _best_audio(formats: list[MediaFormat]) -> MediaFormat | None:
    """Return the best audio track among the formats.

    A track that can be carried into an MP4 without being re-encoded is
    preferred, when there is one: copying the bytes is instant and loses
    nothing, while re-encoding costs processor time and quality. Among
    tracks of the same kind, the highest bitrate wins.
    """
    candidates = [
        fmt
        for fmt in formats
        if fmt.kind == MediaKind.AUDIO_ONLY and not fmt.has_drm
    ]
    if not candidates:
        return None
    playable = [
        fmt for fmt in candidates if _codec_matches(fmt.acodec, MP4_AUDIO_CODECS)
    ]
    if playable:
        return max(playable, key=lambda fmt: fmt.abr or 0)
    return max(candidates, key=lambda fmt: fmt.abr or 0)


def _is_progressive(fmt: MediaFormat) -> bool:
    """Whether a source format is one progressively downloadable file.

    HLS addresses are playlists made from many transport-stream fragments.
    Copying one into a fragmented MP4 can lose the H.264 parameter sets on
    some FFmpeg builds, leaving a file that looks valid but cannot be
    decoded.  A progressive source avoids that demuxer boundary.
    """
    protocol = (fmt.protocol or "").strip().lower()
    return protocol not in {"m3u8", "m3u8_native"}


def _best_video(formats: list[MediaFormat]) -> MediaFormat:
    """Return the best video format, preferring a progressive source on ties.

    Resolution remains the primary choice.  When two streams have the same
    resolution, the progressive one is preferred because it can be copied
    without the HLS-to-fragmented-MP4 conversion that can corrupt the H.264
    parameter sets.
    """
    return max(
        formats,
        key=lambda fmt: ((fmt.height or 0), 1 if _is_progressive(fmt) else 0),
    )


def _codec_matches(codec: str | None, allowed: frozenset[str]) -> bool:
    """Whether a codec name is one a browser can play back.

    The names come from the source, so they carry the usual decorations:
    ``avc1.640028``, ``mp4a.40.2``, ``opus``. Only the part before the first
    dot says which codec it is.
    """
    if not codec:
        return False
    name = codec.strip().lower()
    if not name or name in {"none", "unknown"}:
        return False
    return name.split(".", 1)[0] in allowed


def _legacy_video_can_copy(fmt: MediaFormat) -> bool:
    """Whether an old Android WebView can decode this video unchanged.

    Baseline and Main H.264 at up to 360p/30 frames are the conservative
    common denominator.  A missing frame rate or profile is treated as
    unknown rather than assumed to be safe.
    """
    extension = (fmt.ext or "").lower().lstrip(".")
    if extension not in {"mp4", "m4v"}:
        return False
    if not _is_progressive(fmt):
        return False
    if not _codec_matches(fmt.vcodec, MP4_VIDEO_CODECS):
        return False
    if not fmt.height or fmt.height > LEGACY_MAX_HEIGHT:
        return False
    if not fmt.fps or fmt.fps > LEGACY_MAX_FPS:
        return False

    codec = (fmt.vcodec or "").strip().lower()
    if codec.startswith("avc1."):
        profile = codec.split(".", 1)[1][:2].upper()
        if profile not in {"42", "4D"}:
            return False
    return True


def _legacy_audio_can_copy(fmt: MediaFormat) -> bool:
    """Whether this format's own audio is safe for an old WebView."""
    if fmt.kind == MediaKind.VIDEO_ONLY:
        # The audio is a separate stream and is checked on its own.
        return True
    return _codec_matches(fmt.acodec, MP4_AUDIO_CODECS)


def _selector_for(info: MediaInfo, chosen: MediaFormat) -> str:
    """Return the yt-dlp selector that reproduces ``chosen``.

    A combined stream is selected on its own. A video-only stream is paired
    with the best audio stream the source offers.
    """
    if chosen.kind == MediaKind.VIDEO:
        return chosen.format_id

    selector = chosen.format_id
    audio_only = [
        fmt for fmt in info.formats if fmt.kind == MediaKind.AUDIO_ONLY and not fmt.has_drm
    ]
    if audio_only:
        best_audio = _best_audio(audio_only)
        if best_audio is not None:
            selector = f"{chosen.format_id}+{best_audio.format_id}"
    return selector


def _headers_for(info: MediaInfo, chosen: MediaFormat) -> dict[str, str]:
    """Return the headers the source expects for this stream.

    Some sites refuse a request that does not carry the referer or the
    user agent they handed out with the format, so the headers yt-dlp
    discovered are replayed.
    """
    headers: dict[str, str] = {}
    raw_formats = info.raw.get("formats") if isinstance(info.raw, dict) else None
    if isinstance(raw_formats, list):
        for raw in raw_formats:
            if not isinstance(raw, dict):
                continue
            if str(raw.get("format_id")) != chosen.format_id:
                continue
            discovered = raw.get("http_headers")
            if isinstance(discovered, dict):
                headers = {str(k): str(v) for k, v in discovered.items()}
            break

    # A direct-file extraction can keep its headers at the top level. That
    # is the only place they exist when yt-dlp reports no ``formats`` list.
    if not headers and isinstance(info.raw, dict):
        discovered = info.raw.get("http_headers")
        if isinstance(discovered, dict):
            headers = {str(k): str(v) for k, v in discovered.items()}
    return headers


__all__ = [
    "BROWSER_AUDIO_CODECS",
    "BROWSER_CONTAINERS",
    "DEFAULT_MAX_HEIGHT",
    "MP4_AUDIO_CODECS",
    "MP4_VIDEO_CODECS",
    "StreamService",
    "StreamSession",
    "content_type_for",
]
