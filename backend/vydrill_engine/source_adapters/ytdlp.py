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
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse

from ..diagnostics.logging import get_logger
from ..domain.errors import SourceError, VyDrillError
from ..domain.models import MediaInfo, PlaylistInfo
from ..platform.js_runtime import js_runtimes_option
from .base import SourceAdapter
from .translate import (
    build_media_info,
    build_playlist_info,
    detect_storyboard_only,
    single_item_playlist,
    translate_error,
)

logger = get_logger("adapter")


class JsFailureKind(StrEnum):
    """The kinds of extraction failure that affect JavaScript-runtime retry."""

    JS_CHALLENGE = "js_challenge"
    ACCESS_RESTRICTED = "access_restricted"
    OTHER = "other"


#: Stable error codes emitted by :func:`translate_error` for a real
#: JavaScript challenge.
_JS_CHALLENGE_CODES = frozenset({"SOURCE_CHALLENGE_FAILED"})

#: Stable error codes that describe an access or permission restriction. A
#: runtime cannot grant permission, so these failures are never bypassed by
#: trying a different extraction mode.
_ACCESS_RESTRICTION_CODES = frozenset(
    {
        "SOURCE_ACCESS_RESTRICTED",
        "SOURCE_AGE_RESTRICTED",
        "SOURCE_AUTH_REQUIRED",
        "SOURCE_COPYRIGHT_BLOCKED",
        "SOURCE_DRM_PROTECTED",
        "SOURCE_GEO_BLOCKED",
        "SOURCE_LOGIN_REQUIRED",
        "SOURCE_MEMBERS_ONLY",
        "SOURCE_PERMISSION_DENIED",
        "SOURCE_POLICY_DENIED",
        "SOURCE_PRIVATE",
    }
)

#: Access controls that must win even when another part of the same message
#: happens to mention a challenge.
_ACCESS_RESTRICTION_MARKERS = (
    "private video",
    "video is private",
    "media is private",
    "private content",
    "is private",
    "age-restricted",
    "age restricted",
    "confirm your age",
    "age verification",
    "members-only",
    "members only",
    "join this channel",
    "drm",
    "copyright",
    "geo-block",
    "geo block",
    "geo-blocked",
    "geo blocked",
    "geo-restricted",
    "geo restricted",
    "not available in your country",
    "not available in your location",
    "not available from your location",
    "blocked in your country",
)

#: Sign-in and login wording that requires credentials rather than a
#: JavaScript runtime.
_GENERIC_ACCESS_MARKERS = (
    "sign in",
    "sign-in",
    "signin",
    "log in",
    "login required",
    "login-required",
    "login is required",
    "requires login",
    "authentication required",
    "requires authentication",
    "account required",
)

#: The one sign-in-like failure that is explicitly a bot challenge. The
#: source asks for a browser challenge to be completed, rather than merely
#: refusing access to the media.
_BOT_CHALLENGE_MARKERS = (
    "not a bot",
    "not-a-bot",
    "non-bot",
    "bot confirmation",
)

#: Failures that say the source withheld its playable streams or could not
#: run the JavaScript needed to reveal them.
_JS_CHALLENGE_MARKERS = (
    "only images are available",
    "only images available",
    "only storyboard",
    "storyboard",
    "requested format is not available",
    "requested format is unavailable",
    "challenge solving failed",
    "nsig extraction failed",
    "signature extraction failed",
    "javascript challenge",
    "java script challenge",
    "js challenge",
)


def _exception_messages(exc: BaseException) -> list[str]:
    """Return the lower-case messages from an exception and its causes."""
    messages: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc

    while current is not None and id(current) not in seen:
        seen.add(id(current))
        message = str(current).strip()
        if message:
            messages.append(message.lower())
        current = current.__cause__ if current.__cause__ is not None else current.__context__

    return messages


def _contains_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def classify_js_failure(exc: BaseException) -> JsFailureKind:
    """Classify an extraction failure for JavaScript-runtime retry.

    The distinction is deliberately conservative: only a genuine JavaScript
    challenge may be retried with the runtime. Access controls (private,
    age-restricted, members-only, DRM, copyright and geo-blocked media) and
    arbitrary extraction failures are returned unchanged.

    A translated :class:`SourceError` code is used when it is available. Its
    original cause is inspected as well because combined yt-dlp messages can
    contain both an access-control marker and challenge wording; the access
    marker wins in that case.
    """
    messages = _exception_messages(exc)
    combined = "\n".join(messages)
    original = "\n".join(messages[1:])

    if _contains_any(combined, _ACCESS_RESTRICTION_MARKERS):
        return JsFailureKind.ACCESS_RESTRICTED

    if isinstance(exc, SourceError) and exc.code in _ACCESS_RESTRICTION_CODES:
        return JsFailureKind.ACCESS_RESTRICTED

    if _contains_any(combined, _BOT_CHALLENGE_MARKERS):
        return JsFailureKind.JS_CHALLENGE

    if isinstance(exc, SourceError) and exc.code in _JS_CHALLENGE_CODES:
        # A translated challenge message may mention signing in as one
        # possible remedy. Only treat sign-in in the original yt-dlp
        # error as an access restriction.
        if _contains_any(original, _GENERIC_ACCESS_MARKERS):
            return JsFailureKind.ACCESS_RESTRICTED
        return JsFailureKind.JS_CHALLENGE

    if _contains_any(combined, _GENERIC_ACCESS_MARKERS):
        return JsFailureKind.ACCESS_RESTRICTED

    if _contains_any(combined, _JS_CHALLENGE_MARKERS):
        return JsFailureKind.JS_CHALLENGE

    return JsFailureKind.OTHER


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

    #: How many follow-up videos are asked for.
    #:
    #: The source's own "up next" list runs to hundreds of items. The player
    #: only ever needs the first few — it moves on to the next one when the
    #: video ends — and every item that is fetched is an entry the interface
    #: has to draw. A short list is enough, and it keeps the screen quick.
    max_related_entries: int = 30

    #: The lists the source may answer with when asked what follows a video.
    #:
    #: ``RDMM`` is the source's own "My Mix" radio, ``RD`` the older "radio"
    #: of the video. The source still serves the first one as a list of
    #: items, while the second is sometimes answered with the single video
    #: alone — so both are tried, in this order.
    radio_list_prefixes: tuple[str, ...] = ("RDMM", "RD")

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

    def _base_opts(
        self,
        cancel_event: threading.Event | None = None,
        *,
        use_js_runtime: bool = True,
    ) -> dict[str, Any]:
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
        #
        # The runtime is not free of consequences, though: telling yt-dlp to
        # use it makes it prefer the player clients whose stream addresses
        # carry the "n" throttle token. The addresses those clients hand out
        # are only ever opened by the extractor itself — anything else, FFmpeg
        # or the bridge included, is refused by the CDN with "403 Forbidden".
        # A stream that has to be opened by somebody else therefore asks for
        # an extraction *without* the runtime, and only falls back to it when
        # the source refuses to list its streams at all.
        if use_js_runtime:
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
        use_js_runtime: bool = True,
    ) -> dict[str, Any]:
        """Run one yt-dlp extraction and return the raw info dictionary."""
        self._require_yt_dlp()
        opts = self._base_opts(cancel_event, use_js_runtime=use_js_runtime)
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

        # A source that withholds its streams answers with a storyboard —
        # a ladder of still pictures — instead of the video. yt-dlp logs a
        # warning about it and carries on, so the failure would otherwise
        # surface much later as "Requested format is not available", with
        # nothing in between to explain it.
        if detect_storyboard_only(raw):
            raise SourceError(
                self.challenge_failure_message(),
                code="SOURCE_CHALLENGE_FAILED",
                retryable=True,
            )

        return raw

    def challenge_failure_message(self) -> str:
        """Explain what is missing when a source withheld its streams.

        The message names the specific piece that is absent on this machine,
        because the underlying failure — "Only images are available for
        download" — is the same whether the cause is a missing runtime, a
        missing solver or a source that wants the user to sign in.
        """
        from ..platform.js_runtime import challenge_solver_health, detect_js_runtime

        runtime = detect_js_runtime(self.js_runtime_path)
        solver = challenge_solver_health()

        fixes: list[str] = []
        if runtime is None:
            fixes.append(
                "Install a JavaScript runtime (Node.js 22 or newer, Deno, Bun "
                "or QuickJS), or point VyDrill at one in Settings."
            )
        elif not runtime.supported:
            fixes.append(
                f"The detected {runtime.name} is too old for yt-dlp "
                f"({runtime.version}); install a newer one."
            )
        if not solver["available"]:
            fixes.append(
                f"Install the challenge solver: pip install {solver['package']}"
            )
        if not fixes:
            fixes.append(
                "If the source asks you to sign in, set the cookies source in "
                "Settings — VyDrill will not bypass the sign-in itself."
            )

        return (
            f"{self.source_label} returned only still images instead of a video. "
            "Its JavaScript challenge could not be solved, so the real streams "
            "were withheld. "
            + " ".join(fixes)
        )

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

    def discover_for_playback(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo:
        """Return metadata whose stream addresses another program may open.

        A stream is read by FFmpeg or relayed by the bridge, not by the
        extractor that discovered it. The two need different addresses.

        YouTube's CDN refuses an address that carries the "n" throttle token
        when it is opened by anything but the extractor that obtained it —
        the answer is *"403 Forbidden"*, and the video never plays. Those
        addresses are the ones yt-dlp produces when the JavaScript runtime
        is enabled, because the runtime is what makes it choose the player
        clients that require the token.

        So the extraction is done **without** the runtime first, which yields
        the addresses of a client that hands them out freely. The runtime is
        still used as a fallback, for the sources that refuse to list their
        streams at all without a JavaScript engine.
        """
        extractor_only = False
        try:
            raw = self._extract(
                url,
                noplaylist=True,
                cancel_event=cancel_event,
                use_js_runtime=False,
            )
        except Exception as exc:
            if classify_js_failure(exc) is not JsFailureKind.JS_CHALLENGE:
                raise
            # The source withheld its streams behind a JavaScript challenge.
            # Only this failure may be retried with the runtime; access
            # restrictions remain non-bypassable.
            raw = self._extract(url, noplaylist=True, cancel_event=cancel_event)
            extractor_only = True

        if raw.get("_type") == "playlist":
            entries = raw.get("entries") or []
            first = next((e for e in entries if e), None)
            if first is None:
                raise translate_error(
                    RuntimeError("playlist contains no playable items"),
                    source_label=self.source_label,
                )
            raw = first
        if extractor_only:
            # The runtime fallback commonly returns a CDN address carrying a
            # throttle token.  Only yt-dlp itself may open that address, so
            # the streaming layer must fetch it into the cache instead of
            # relaying it or handing it to FFmpeg.
            raw["_vydrill_extractor_only"] = True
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
            # A watch link that carries a ``list`` parameter resolves to the
            # video itself, with the list of its siblings beside it. That
            # list is what the player needs to move on to the next item.
            siblings = raw.get("playlist")
            if isinstance(siblings, list) and siblings:
                return build_playlist_info(
                    {
                        "_type": "playlist",
                        "id": raw.get("playlist_id"),
                        "title": raw.get("playlist_title") or raw.get("title"),
                        "entries": siblings,
                    },
                    adapter_key=self.capabilities.key,
                    url=url,
                    entry_url=self.playlist_entry_url,
                )
            # A single item was given — present it as a one-item playlist.
            info = build_media_info(raw, adapter_key=self.capabilities.key)
            return single_item_playlist(
                info, url=url, adapter_key=self.capabilities.key
            )
        return build_playlist_info(
            raw,
            adapter_key=self.capabilities.key,
            url=url,
            entry_url=self.playlist_entry_url,
        )

    def discover_related(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> PlaylistInfo:
        """Return the videos the source offers as a follow-up to this one.

        A single video has no playlist of its own, so the player needs
        something else to move on to. The source itself provides it: a watch
        link that carries a radio list parameter resolves to the items the
        source puts next to the video — which is exactly what "play the next
        video" means.

        The source is not always willing to hand that list over in the same
        shape, so more than one address is tried. The ``RDMM`` radio — the
        source's own "My Mix" — is asked for first; the older ``RD`` radio is
        the second try, because the source is known to answer it with the
        single video rather than with a list. The first answer that really is
        a list is used, and the player moves on by itself.

        The list begins with the video itself, which is left out: the player
        has already shown it.
        """
        candidates = self._radio_urls(url)
        if not candidates:
            raise VyDrillError(
                "This source does not offer a list of videos to move on to.",
                code="SOURCE_NO_PLAYABLE_STREAM",
            )

        raw: dict[str, Any] | None = None
        for candidate in candidates:
            try:
                found = self._extract(
                    candidate,
                    noplaylist=False,
                    extract_flat="in_playlist",
                    playlistend=self.max_related_entries,
                    cancel_event=cancel_event,
                )
            except Exception:
                # This address was refused. The next one is tried; if none
                # of them answers, the failure is reported below.
                if cancel_event is not None and cancel_event.is_set():
                    raise
                continue
            if found.get("_type") == "playlist" and (found.get("entries") or []):
                raw = found
                break

        if raw is None:
            raise VyDrillError(
                "This source does not offer a list of videos to move on to.",
                code="SOURCE_NO_PLAYABLE_STREAM",
            )

        entries = [entry for entry in (raw.get("entries") or []) if entry]
        # The radio begins with the video that was asked about.
        source_key = self._video_key(url)
        related = [
            entry
            for entry in entries
            if str(entry.get("id") or "") != source_key
        ]
        if not related:
            related = entries[1:]

        return build_playlist_info(
            {
                "_type": "playlist",
                "id": raw.get("playlist_id"),
                "title": raw.get("playlist_title") or "Up next",
                "entries": related,
            },
            adapter_key=self.capabilities.key,
            url=url,
            entry_url=self.playlist_entry_url,
        )

    @staticmethod
    def _video_key(url: str) -> str:
        """Return the identifier the source knows the video by."""
        try:
            parsed = urlparse(url)
        except ValueError:
            return ""
        query = parse_qs(parsed.query or "")
        for name in ("v", "video_id"):
            values = query.get(name)
            if values:
                return str(values[0])
        # A ``youtu.be`` link carries the identifier in the path.
        if "youtu.be" in (parsed.netloc or ""):
            return parsed.path.strip("/").split("/")[0]
        return ""

    def _radio_urls(self, url: str) -> list[str]:
        """Return the addresses that may hold the videos that follow this one.

        The source's own radio is asked for by name, so that it knows which
        video the list is meant for. Two radios exist and the source is not
        consistent about them: the ``RDMM`` radio — "My Mix" — is still
        served as a list of items, while the older ``RD`` radio is sometimes
        answered with the single video alone. Both are tried, the first one
        first.

        A link that already names a list of its own keeps that list: the
        user asked for it, and it is the list the player should walk.
        """
        key = self._video_key(url)
        if not key:
            return []
        parsed = urlparse(url)
        query = parse_qs(parsed.query or "")
        candidates: list[str] = []
        if "list" in query:
            candidates.append(url)
        for prefix in self.radio_list_prefixes:
            candidate = _with_list_parameter(url, f"{prefix}{key}")
            if candidate not in candidates:
                candidates.append(candidate)
        return candidates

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

    def discover_any_for_playback(
        self, url: str, *, cancel_event: threading.Event | None = None
    ) -> MediaInfo | PlaylistInfo:
        """Like :meth:`discover_any`, but with addresses another program may open.

        The player reads the media with FFmpeg, not with the extractor that
        discovered it, so it needs the addresses that the source hands out
        freely. See :meth:`discover_for_playback` for why the JavaScript
        runtime makes the difference.
        """
        noplaylist = not self.is_playlist_url(url)
        extractor_only = False
        try:
            raw = self._extract(
                url,
                noplaylist=noplaylist,
                extract_flat=False if noplaylist else "in_playlist",
                playlistend=None if noplaylist else self.max_playlist_entries,
                cancel_event=cancel_event,
                use_js_runtime=False,
            )
        except Exception as exc:
            if classify_js_failure(exc) is not JsFailureKind.JS_CHALLENGE:
                raise
            # Retry only a genuine JavaScript challenge. Authentication and
            # permission failures are not bypassed by changing the runtime.
            raw = self._extract(
                url,
                noplaylist=noplaylist,
                extract_flat=False if noplaylist else "in_playlist",
                playlistend=None if noplaylist else self.max_playlist_entries,
                cancel_event=cancel_event,
            )
            extractor_only = True
        if raw.get("_type") == "playlist":
            return build_playlist_info(raw, adapter_key=self.capabilities.key, url=url)
        if extractor_only:
            raw["_vydrill_extractor_only"] = True
        return build_media_info(raw, adapter_key=self.capabilities.key)

    # -- download options ---------------------------------------------------

    def download_options(self, info: MediaInfo, config: Any) -> dict[str, Any]:
        """Translate a :class:`JobConfig` into yt-dlp options.

        The base options are included, because the download re-extracts the
        video: yt-dlp runs the site's player JavaScript again to work out the
        real stream URLs. Without the JavaScript runtime in these options the
        source answers with a ladder of still pictures instead of the video,
        and the transfer fails with *"Requested format is not available"*.

        That is the same failure the discovery path used to have, and it is
        why the runtime has to be named in **both** sets of options.
        """
        opts = self._base_opts()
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

    def prepare_stream_options(
        self,
        *,
        url: str,
        format_selector: str,
        outtmpl: str,
        merge_format: str = "mp4",
        on_progress: Any = None,
        ffmpeg_location: str | None = None,
    ) -> dict[str, Any]:
        """Build the yt-dlp options used to prepare a stream for playback.

        The streams are fetched once and merged into ``outtmpl`` so that the
        bridge can serve the result from disk. The engine never re-encodes:
        the merge copies both streams into the container, so the quality is
        exactly what the source offered.
        """
        opts = self._base_opts()
        opts.update(
            {
                "format": format_selector,
                "outtmpl": outtmpl,
                "merge_output_format": merge_format,
                "noplaylist": True,
                "overwrites": True,
                "continuedl": True,
                "windowsfilenames": True,
                "restrictfilenames": False,
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
                "no_color": True,
                "logger": _QuietLogger(),
            }
        )
        if ffmpeg_location:
            opts["ffmpeg_location"] = ffmpeg_location
        if on_progress is not None:
            opts["progress_hooks"] = [lambda data: on_progress(data)]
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


def _with_list_parameter(url: str, list_id: str) -> str:
    """Return the link with its list parameter set to this list.

    A list of the source's own is named by a query parameter, and a link
    that already carries one has it replaced — the list that is asked for is
    the one that is meant.
    """
    parsed = urlparse(url)
    pairs = [
        (name, value)
        for name, value in parse_qsl(parsed.query or "", keep_blank_values=True)
        if name != "list"
    ]
    pairs.append(("list", list_id))
    return urlunparse(parsed._replace(query=urlencode(pairs)))


def _check_cancel(data: dict[str, Any], cancel_event: threading.Event) -> None:
    """Raise inside yt-dlp's progress hook when cancellation is requested."""
    if cancel_event.is_set():
        raise DownloadError("Cancelled by user")


class _QuietLogger:
    """Route yt-dlp's own output into VyDrill's structured log.

    yt-dlp prints to stdout by default. The desktop shell does not reserve
    stdout, but a stray progress line would still corrupt the terminal the
    user is looking at, so every message is handed to the engine's log.
    """

    def debug(self, message: str) -> None:
        logger.debug(message)

    def info(self, message: str) -> None:
        logger.info(message)

    def warning(self, message: str) -> None:
        logger.warning(message)

    def error(self, message: str) -> None:
        logger.error(message)
