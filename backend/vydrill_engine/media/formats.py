"""Output format catalogue and FFmpeg capability gating (architecture §6).

The catalogue below describes the containers and codecs VyDrill can produce.
It is deliberately data-driven: every entry lists the FFmpeg *muxer* and
*encoder* names that implement it, and the UI only ever offers the entries
whose muxer and encoder are present in the installed FFmpeg build.

Nothing here promises a specific output. The intersection of

* what the **source** actually provides (the adapter's format inventory), and
* what the **local FFmpeg build** can actually produce (the capability
  snapshot)

determines the valid actions (architecture §6.4).
"""

from __future__ import annotations

from typing import Any

from .capabilities import CapabilitySnapshot

#: Audio output formats offered by the UI.
#:
#: ``encoders`` lists candidate FFmpeg encoder names in preference order. The
#: first one the installed build actually supports is used, so the UI can only
#: ever offer a format this machine can produce.
#:
#: ``bitrates`` is the **ladder** the user picks from. It lists the rates the
#: format can carry; the capability probe then trims it to the rates the
#: installed build really delivers, because an encoder that has reached its
#: ceiling silently ignores a higher request.
#:
#: Note on bitrates: MPEG-1 Layer III (MP3) tops out at **320 kbps** — there
#: is no valid 640 kbps MP3. Higher rates are offered where the codec
#: genuinely supports them (AAC, WMA), alongside lossless FLAC and WAV.
AUDIO_OUTPUT_FORMATS: dict[str, dict[str, Any]] = {
    "mp3": {
        "encoders": ["libmp3lame", "libshine", "mp3"],
        "muxer": "mp3",
        "label": "MP3",
        "bitrates": ["128", "192", "256", "320"],
        "default_bitrate": "320",
        "max_bitrate": "320",
        "lossless": False,
        "note": "MPEG-1 Layer III supports up to 320 kbps. For higher bitrates use AAC, FLAC or WAV.",
    },
    "m4a": {
        "encoders": ["aac"],
        "muxer": "ipod",
        "label": "M4A (AAC)",
        "bitrates": ["128", "192", "256", "320", "640", "1024"],
        "default_bitrate": "256",
        "max_bitrate": "1024",
        "lossless": False,
        "note": "AAC in an MP4 container. A rate above the source's is produced by re-encoding; FLAC keeps every bit of the original.",
    },
    "aac": {
        "encoders": ["aac"],
        "muxer": "adts",
        "label": "AAC",
        "bitrates": ["128", "192", "256", "320", "640", "1024"],
        "default_bitrate": "256",
        "max_bitrate": "1024",
        "lossless": False,
        "note": "Raw AAC stream. A rate above the source's is produced by re-encoding; FLAC keeps every bit of the original.",
    },
    "wav": {
        "encoders": ["pcm_s16le", "pcm_s24le"],
        "muxer": "wav",
        "label": "WAV (lossless)",
        "bitrates": [],
        "default_bitrate": None,
        "max_bitrate": None,
        "lossless": True,
        "note": "Uncompressed PCM. Large files, no quality loss — the genuine way to keep more than the source has.",
    },
    "flac": {
        "encoders": ["flac"],
        "muxer": "flac",
        "label": "FLAC (lossless)",
        "bitrates": [],
        "default_bitrate": None,
        "max_bitrate": None,
        "lossless": True,
        "note": "Lossless compression. Larger than lossy formats but bit-perfect — the genuine way to keep more than the source has.",
    },
    "opus": {
        "encoders": ["libopus"],
        "muxer": "opus",
        "label": "Opus",
        "bitrates": ["64", "96", "128", "192", "256"],
        "default_bitrate": "160",
        "max_bitrate": "256",
        "lossless": False,
        "note": "Best quality per bit for speech and music. A rate above the source's is produced by re-encoding.",
    },
    "ogg": {
        "encoders": ["libvorbis"],
        "muxer": "ogg",
        "label": "OGG Vorbis",
        "bitrates": ["128", "192", "240"],
        "default_bitrate": "192",
        "max_bitrate": "240",
        "lossless": False,
        "note": "Vorbis in an OGG container. A rate above the source's is produced by re-encoding.",
    },
    "wma": {
        "encoders": ["wmav2"],
        "muxer": "asf",
        "label": "WMA",
        "bitrates": ["128", "192", "320", "640"],
        "default_bitrate": "192",
        "max_bitrate": "640",
        "lossless": False,
        "note": "Windows Media Audio. A rate above the source's is produced by re-encoding.",
    },
}

#: The bitrate ladder each audio encoder is measured against.
#:
#: The ladder is deliberately generous: the probe walks it from the bottom
#: and stops at the first rate the encoder refuses, so the ceiling it finds
#: belongs to the installed build rather than to this table. ``muxer`` is
#: only the container the probe writes into.
AUDIO_BITRATE_LADDERS: dict[str, dict[str, Any]] = {
    "aac": {"muxer": "ipod", "rates": [128, 192, 256, 320, 640, 1024]},
    "libmp3lame": {"muxer": "mp3", "rates": [128, 192, 256, 320]},
    "libshine": {"muxer": "mp3", "rates": [128, 192, 256, 320]},
    "mp3": {"muxer": "mp3", "rates": [128, 192, 256, 320]},
    "libopus": {"muxer": "opus", "rates": [64, 96, 128, 192, 256]},
    "libvorbis": {"muxer": "ogg", "rates": [128, 192, 240]},
    "wmav2": {"muxer": "asf", "rates": [128, 192, 320, 640]},
}


def advertised_audio_bitrate_ladders(
    capabilities: CapabilitySnapshot,
) -> dict[str, dict[str, Any]]:
    """Return only the bitrate ladders for encoders the build advertises.

    Calibration is deliberately restricted to encoders that appeared in the
    capability table. Probing an absent encoder only spends part of the
    startup budget on a subprocess that is certain to fail.
    """
    advertised = {encoder.lower() for encoder in capabilities.encoders}
    return {
        encoder: spec
        for encoder, spec in AUDIO_BITRATE_LADDERS.items()
        if encoder.lower() in advertised
    }


#: Video output containers.
#:
#: ``muxers`` lists the FFmpeg muxer names that write the container.
#: ``video_codecs`` / ``audio_codecs`` list the codec *keys* from
#: :data:`VIDEO_CODECS` that the container accepts.
VIDEO_CONTAINERS: list[dict[str, Any]] = [
    {
        "key": "mp4",
        "label": "MP4",
        "muxers": ["mp4"],
        "video_codecs": ["copy", "h264", "hevc", "av1", "vp9", "mpeg4"],
        "audio_codecs": ["copy", "aac", "mp3", "opus", "ac3"],
        "note": "The most compatible container. Works on phones, TVs and browsers.",
    },
    {
        "key": "mkv",
        "label": "MKV (Matroska)",
        "muxers": ["matroska"],
        "video_codecs": ["copy", "h264", "hevc", "av1", "vp9", "vp8", "mpeg4", "mpeg2"],
        "audio_codecs": ["copy", "aac", "mp3", "opus", "vorbis", "flac", "ac3", "pcm"],
        "note": "Accepts almost every codec. The safest choice for archival.",
    },
    {
        "key": "webm",
        "label": "WebM",
        "muxers": ["webm"],
        "video_codecs": ["copy", "vp9", "vp8", "av1"],
        "audio_codecs": ["copy", "opus", "vorbis"],
        "note": "Open web format. Video must be VP8, VP9 or AV1.",
    },
    {
        "key": "mov",
        "label": "MOV (QuickTime)",
        "muxers": ["mov"],
        "video_codecs": ["copy", "h264", "hevc", "prores"],
        "audio_codecs": ["copy", "aac", "pcm", "mp3"],
        "note": "Apple container. ProRes is available for editing workflows.",
    },
    {
        "key": "avi",
        "label": "AVI",
        "muxers": ["avi"],
        "video_codecs": ["copy", "mpeg4", "h264", "mjpeg"],
        "audio_codecs": ["copy", "mp3", "pcm", "ac3"],
        "note": "Legacy container with wide device support.",
    },
    {
        "key": "mpg",
        "label": "MPEG (MPG)",
        "muxers": ["mpeg", "mpeg2video"],
        "video_codecs": ["copy", "mpeg2", "h264"],
        "audio_codecs": ["copy", "mp2", "mp3", "aac"],
        "note": "Broadcast-style MPEG program stream.",
    },
    {
        "key": "flv",
        "label": "FLV",
        "muxers": ["flv"],
        "video_codecs": ["copy", "h264", "flv"],
        "audio_codecs": ["copy", "mp3", "aac"],
        "note": "Legacy Flash container; useful for legacy workflows only.",
    },
    {
        "key": "m4v",
        "label": "M4V",
        "muxers": ["mp4", "ipod"],
        "video_codecs": ["copy", "h264", "hevc"],
        "audio_codecs": ["copy", "aac"],
        "note": "Apple's video container. H.264/HEVC with AAC.",
    },
    {
        "key": "3gp",
        "label": "3GP",
        "muxers": ["3gp"],
        "video_codecs": ["copy", "h264", "mpeg4"],
        "audio_codecs": ["copy", "aac", "amr"],
        "note": "Legacy mobile container.",
    },
]

#: Video codecs offered for transcoding.
#:
#: ``encoders`` lists candidate FFmpeg encoder names in preference order.
#: ``license`` flags encoders that are GPL-only, because the default LGPL
#: FFmpeg build cannot provide them (architecture §11.3).
VIDEO_CODECS: list[dict[str, Any]] = [
    {
        "key": "copy",
        "label": "Copy (no re-encode)",
        "encoders": [],
        "license": "n/a",
        "note": "Keeps the source streams untouched. Instant, no quality loss.",
    },
    {
        "key": "h264",
        "label": "H.264 / AVC",
        "encoders": ["libx264", "libopenh264", "h264_videotoolbox", "h264_nvenc"],
        "license": "GPL (libx264) / BSD (libopenh264)",
        "note": "The most compatible video codec. libx264 requires a GPL FFmpeg build.",
    },
    {
        "key": "hevc",
        "label": "H.265 / HEVC",
        "encoders": ["libx265", "hevc_videotoolbox", "hevc_nvenc"],
        "license": "GPL (libx265)",
        "note": "Smaller files at the same quality. libx265 requires a GPL FFmpeg build.",
    },
    {
        "key": "av1",
        "label": "AV1",
        "encoders": ["libsvtav1", "libaom-av1", "librav1e", "av1_nvenc"],
        "license": "BSD / LGPL",
        "note": "Modern royalty-free codec. Encoding is slow but very efficient.",
    },
    {
        "key": "vp9",
        "label": "VP9",
        "encoders": ["libvpx-vp9", "libvpx"],
        "license": "BSD",
        "note": "Good compression, widely supported for web playback.",
    },
    {
        "key": "vp8",
        "label": "VP8",
        "encoders": ["libvpx"],
        "license": "BSD",
        "note": "Older but very widely supported web codec.",
    },
    {
        "key": "mpeg4",
        "label": "MPEG-4 Part 2",
        "encoders": ["mpeg4"],
        "license": "LGPL",
        "note": "Legacy codec kept for maximum device compatibility.",
    },
    {
        "key": "mpeg2",
        "label": "MPEG-2",
        "encoders": ["mpeg2video"],
        "license": "LGPL",
        "note": "Broadcast standard video codec.",
    },
    {
        "key": "mjpeg",
        "label": "Motion JPEG",
        "encoders": ["mjpeg"],
        "license": "LGPL",
        "note": "Frame-per-picture codec. Large files, easy to edit.",
    },
    {
        "key": "prores",
        "label": "Apple ProRes",
        "encoders": ["prores_ks", "prores_aw", "prores"],
        "license": "LGPL",
        "note": "Editing-grade intermediate codec. Very large files.",
    },
    {
        "key": "flv",
        "label": "FLV1",
        "encoders": ["flv"],
        "license": "LGPL",
        "note": "Legacy Flash video codec.",
    },
]

#: Audio codec keys usable inside a video container.
AUDIO_CODECS: list[dict[str, Any]] = [
    {"key": "copy", "label": "Copy (no re-encode)", "encoders": [], "license": "n/a"},
    {"key": "aac", "label": "AAC", "encoders": ["aac"], "license": "LGPL"},
    {"key": "mp3", "label": "MP3", "encoders": ["libmp3lame", "libshine", "mp3"], "license": "LGPL"},
    {
        "key": "opus",
        "label": "Opus",
        "encoders": ["libopus"],
        "license": "BSD",
    },
    {
        "key": "vorbis",
        "label": "Vorbis",
        "encoders": ["libvorbis"],
        "license": "LGPL",
    },
    {"key": "flac", "label": "FLAC", "encoders": ["flac"], "license": "LGPL"},
    {"key": "ac3", "label": "AC3", "encoders": ["ac3"], "license": "LGPL"},
    {"key": "mp2", "label": "MP2", "encoders": ["mp2"], "license": "LGPL"},
    {"key": "pcm", "label": "PCM (uncompressed)", "encoders": ["pcm_s16le"], "license": "LGPL"},
    {"key": "amr", "label": "AMR-NB", "encoders": ["libopencore_amrnb"], "license": "LGPL"},
]


def resolve_encoder(capabilities: CapabilitySnapshot, candidates: list[str]) -> str | None:
    """Return the first encoder in ``candidates`` this build supports."""
    for encoder in candidates:
        if encoder.lower() in capabilities.encoders:
            return encoder
    return None


def resolve_audio_encoder(capabilities: CapabilitySnapshot, format_key: str) -> str | None:
    """Return the encoder this machine can actually use for an audio format."""
    spec = AUDIO_OUTPUT_FORMATS.get(format_key)
    if not spec:
        return None
    return resolve_encoder(capabilities, list(spec["encoders"]))


def available_audio_formats(capabilities: CapabilitySnapshot) -> dict[str, dict[str, Any]]:
    """Return only the audio formats the installed FFmpeg can produce.

    The bitrate ladder of each format is trimmed to the rates the installed
    encoder really delivers. An encoder that has reached its ceiling ignores
    a higher request, so offering the rate would produce a file that does
    not match its label.
    """
    result: dict[str, dict[str, Any]] = {}
    for key, spec in AUDIO_OUTPUT_FORMATS.items():
        encoder = resolve_audio_encoder(capabilities, key)
        if not encoder or spec["muxer"] not in capabilities.muxers:
            continue
        bitrates = _reachable_bitrates(spec, encoder, capabilities)
        payload = {**spec, "encoder": encoder, "bitrates": bitrates}
        if bitrates:
            # The default and the ceiling are the ones the build can reach.
            if spec.get("default_bitrate") not in bitrates:
                payload["default_bitrate"] = bitrates[-1]
            payload["max_bitrate"] = bitrates[-1]
        result[key] = payload
    return result


def _reachable_bitrates(
    spec: dict[str, Any],
    encoder: str,
    capabilities: CapabilitySnapshot,
) -> list[str]:
    """Return the bitrates of a format the installed build can deliver."""
    bitrates = [str(rate) for rate in spec.get("bitrates") or []]
    if spec.get("lossless") or not bitrates:
        return bitrates

    ceiling = capabilities.audio_ceiling(encoder)
    if ceiling is None:
        # The encoder was not measured — the catalogue's ladder stands.
        return bitrates
    return [rate for rate in bitrates if int(rate) <= ceiling]


def available_video_containers(capabilities: CapabilitySnapshot) -> list[dict[str, Any]]:
    """Return only the video containers the installed FFmpeg can mux."""
    result: list[dict[str, Any]] = []
    for spec in VIDEO_CONTAINERS:
        muxer = next((m for m in spec["muxers"] if m in capabilities.muxers), None)
        if muxer is None:
            continue
        result.append({**spec, "muxer": muxer})
    return result


def available_video_codecs(
    capabilities: CapabilitySnapshot,
    container: str | None = None,
) -> list[dict[str, Any]]:
    """Return the video codecs this build can encode.

    When ``container`` is given, only codecs that container accepts are
    returned (architecture §6.3: never offer a combination that cannot be muxed).
    """
    allowed: set[str] | None = None
    if container:
        for spec in VIDEO_CONTAINERS:
            if spec["key"] == container:
                allowed = set(spec["video_codecs"])
                break

    result: list[dict[str, Any]] = []
    for spec in VIDEO_CODECS:
        if spec["key"] == "copy":
            result.append(dict(spec))
            continue
        if allowed is not None and spec["key"] not in allowed:
            continue
        encoder = resolve_encoder(capabilities, list(spec["encoders"]))
        if encoder is None:
            continue
        result.append({**spec, "encoder": encoder})
    return result


def available_audio_codecs(
    capabilities: CapabilitySnapshot,
    container: str | None = None,
) -> list[dict[str, Any]]:
    """Return the audio codecs this build can encode for a container."""
    allowed: set[str] | None = None
    if container:
        for spec in VIDEO_CONTAINERS:
            if spec["key"] == container:
                allowed = set(spec["audio_codecs"])
                break

    result: list[dict[str, Any]] = []
    for spec in AUDIO_CODECS:
        if spec["key"] == "copy":
            result.append(dict(spec))
            continue
        if allowed is not None and spec["key"] not in allowed:
            continue
        encoder = resolve_encoder(capabilities, list(spec["encoders"]))
        if encoder is None:
            continue
        result.append({**spec, "encoder": encoder})
    return result
