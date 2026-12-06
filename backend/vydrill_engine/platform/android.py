"""Android-specific services used by the shared VyDrill engine.

The Android shell owns the parts of the operating system that Python cannot
reach directly: the Storage Access Framework, the clipboard, scoped-storage
export and the foreground playback service.  ``VyDrillActivity`` exposes
those operations through a small, token-protected loopback HTTP endpoint.

This module is the Python side of that endpoint.  It is deliberately isolated
from the desktop code: every function is a no-op outside Android, and the
desktop implementations keep their existing behaviour.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

#: JSON file written by the Android activity before Python starts.
CONFIG_ENV = "VYDRILL_NATIVE_CONFIG"

#: Direct URL of the native control endpoint.  The activity sets this through
#: ``nativeSetenv`` immediately before the Python thread is created.
URL_ENV = "VYDRILL_NATIVE_URL"

#: Per-process secret that protects the loopback control endpoint.
TOKEN_ENV = "VYDRILL_NATIVE_TOKEN"

#: Exact path to the FFmpeg executable packaged in the APK.
#:
#: python-for-android installs native executables as ABI-specific shared
#: libraries such as ``libffmpegbin.so``.  The activity exports their exact
#: paths so the shared engine does not have to guess the device's ABI layout.
FFMPEG_PATH_ENV = "VYDRILL_ANDROID_FFMPEG_PATH"

#: Exact path to the FFprobe executable packaged in the APK.
FFPROBE_PATH_ENV = "VYDRILL_ANDROID_FFPROBE_PATH"

#: Exact path to the QuickJS executable packaged in the APK.
JS_RUNTIME_PATH_ENV = "VYDRILL_ANDROID_JS_RUNTIME_PATH"

#: ABI-specific directory containing the application's native libraries.
NATIVE_LIBRARY_DIR_ENV = "VYDRILL_ANDROID_NATIVE_LIBRARY_DIR"

#: How long ordinary native calls may take.
DEFAULT_TIMEOUT_SECONDS = 30.0

#: A document picker can stay open for as long as the user needs.
PICKER_TIMEOUT_SECONDS = 900.0

#: Copying a completed media file can take a while on a slow device.
EXPORT_TIMEOUT_SECONDS = 1800.0


class AndroidNativeError(RuntimeError):
    """Raised when an Android native operation fails.

    Native failures keep their stable code, retry guidance, HTTP-style status
    and diagnostic details.  The IPC layer can therefore surface an Android
    refusal without flattening it into a generic internal error.
    """

    code = "ANDROID_NATIVE_ERROR"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool | None = None,
        status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.status = status
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Render the native error without losing its HTTP-style status."""
        value: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
        }
        if self.status is not None:
            value["status"] = self.status
        return value


def _native_error(
    payload: Any,
    *,
    fallback_code: str,
    fallback_message: str,
    fallback_status: int,
    default_retryable: bool = False,
) -> AndroidNativeError:
    """Build an error from either the structured or legacy native envelope."""
    if not isinstance(payload, dict):
        message = str(payload) if payload else fallback_message
        return AndroidNativeError(
            message,
            code=fallback_code,
            retryable=default_retryable,
            status=fallback_status,
        )

    message_value = payload.get("message")
    message = str(message_value) if message_value else fallback_message
    code_value = payload.get("code")
    code = str(code_value) if code_value else fallback_code
    retryable_value = payload.get("retryable")
    retryable = (
        retryable_value
        if isinstance(retryable_value, bool)
        else default_retryable
    )
    status_value = payload.get("status")
    try:
        status = int(status_value) if status_value is not None else fallback_status
    except (TypeError, ValueError):
        status = fallback_status
    details_value = payload.get("details")
    details = dict(details_value) if isinstance(details_value, dict) else {}
    return AndroidNativeError(
        message,
        code=code,
        retryable=retryable,
        status=status,
        details=details,
    )


def _native_config() -> dict[str, Any]:
    """Read the native configuration written by ``VyDrillActivity``."""
    config_path = os.environ.get(CONFIG_ENV, "").strip()
    if not config_path:
        return {}
    try:
        raw = Path(config_path).read_text(encoding="utf-8")
        value = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def native_endpoint() -> tuple[str, str] | None:
    """Return the native endpoint URL and token, when Android is present."""
    config = _native_config()
    url = str(os.environ.get(URL_ENV, "") or config.get("url", "")).strip()
    token = str(os.environ.get(TOKEN_ENV, "") or config.get("token", "")).strip()
    if not url or not token:
        return None
    return url.rstrip("/"), token


def native_request(
    method: str,
    endpoint: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Call one native operation and return its JSON object.

    Proxy settings are deliberately ignored: the endpoint is a loopback
    address inside the application process and must never be sent through a
    host proxy.
    """
    endpoint_info = native_endpoint()
    if endpoint_info is None:
        raise AndroidNativeError(
            "The Android native service is not available.",
            code="ANDROID_NATIVE_UNAVAILABLE",
            retryable=True,
            status=503,
        )
    base_url, token = endpoint_info

    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/{endpoint.lstrip('/')}",
        data=body,
        method=method.upper(),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-VyDrill-Native-Token": token,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(detail)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        error_payload = parsed.get("error") if isinstance(parsed, dict) else None
        raise _native_error(
            error_payload,
            fallback_code="ANDROID_NATIVE_HTTP_ERROR",
            fallback_message=f"HTTP {exc.code}",
            fallback_status=exc.code,
            default_retryable=exc.code >= 500,
        ) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise AndroidNativeError(
            f"Could not reach the Android native service: {exc}",
            code="ANDROID_NATIVE_UNREACHABLE",
            retryable=True,
            status=503,
        ) from exc

    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise AndroidNativeError(
            "The Android native service returned invalid JSON.",
            code="ANDROID_NATIVE_INVALID_RESPONSE",
            retryable=False,
            status=502,
        ) from exc
    if not isinstance(value, dict):
        raise AndroidNativeError(
            "The Android native service returned an invalid response.",
            code="ANDROID_NATIVE_INVALID_RESPONSE",
            retryable=False,
            status=502,
        )
    if value.get("ok") is False:
        raise _native_error(
            value.get("error"),
            fallback_code="ANDROID_NATIVE_OPERATION_FAILED",
            fallback_message="Android native operation failed.",
            fallback_status=500,
        )
    return value


def select_file(kind: str = "media", title: str = "Choose a file") -> str | None:
    """Copy a user-selected document into app storage and return its path."""
    result = native_request(
        "POST",
        "pick-file",
        {"kind": kind, "title": title},
        timeout=PICKER_TIMEOUT_SECONDS,
    )
    path = str(result.get("path", "")).strip()
    return path or None


def select_directory(title: str = "Choose a folder") -> str | None:
    """Choose an export folder and return its app-owned staging path."""
    result = native_request(
        "POST",
        "pick-directory",
        {"title": title},
        timeout=PICKER_TIMEOUT_SECONDS,
    )
    path = str(result.get("path", "")).strip()
    return path or None


def read_clipboard_text() -> str | None:
    """Read text from the Android clipboard."""
    result = native_request("GET", "clipboard")
    text = result.get("text")
    return str(text) if isinstance(text, str) else None


def write_clipboard_text(text: str) -> bool:
    """Put text on the Android clipboard."""
    result = native_request("POST", "clipboard", {"text": text})
    return bool(result.get("ok", False))


def reveal_file(path: str) -> bool:
    """Open a completed file with an Android application."""
    result = native_request("POST", "reveal", {"path": path})
    return bool(result.get("ok", False))


def share_file(path: str) -> bool:
    """Open Android's share sheet for a completed file."""
    result = native_request("POST", "share", {"path": path})
    return bool(result.get("ok", False))


def export_completed_file(path: str | Path) -> str | None:
    """Export a completed file to public Downloads or the chosen SAF folder.

    The engine keeps an app-owned copy for its library and verification.  This
    function makes the user-visible copy without requiring broad storage
    permission on modern Android.
    """
    target = Path(path)
    if not target.is_file():
        return None
    result = native_request(
        "POST",
        "export",
        {"path": str(target)},
        timeout=EXPORT_TIMEOUT_SECONDS,
    )
    exported = str(result.get("exported_path", "") or result.get("uri", "")).strip()
    return exported or None


def set_playback_active(
    active: bool,
    *,
    playing: bool | None = None,
    title: str | None = None,
    session_id: str | None = None,
    position: float | None = None,
) -> bool:
    """Tell Android what the WebView's real media state is.

    The foreground service follows the media element itself rather than the
    mere existence of a backend session.  A paused or ended stream therefore
    releases Android's playback resources immediately.  The session id and
    the explicit title let Android distinguish a new untitled item from the
    item that was playing before it, and the reported position is what
    Android's media surfaces start their running clock from.
    """
    payload: dict[str, Any] = {
        "active": bool(active),
        "playing": bool(active if playing is None else playing),
        "title": str(title or "")[:300],
        "session_id": str(session_id or "")[:300],
    }
    if position is not None and position >= 0:
        payload["position_seconds"] = float(position)
    result = native_request("POST", "playback", payload)
    return bool(result.get("ok", False))


def native_picture_in_picture_status() -> dict[str, Any]:
    """Return Android's activity-level Picture-in-Picture capability and state."""
    result = native_request("GET", "picture-in-picture")
    return {
        "ok": bool(result.get("ok", False)),
        "supported": bool(result.get("supported", False)),
        "active": bool(result.get("active", False)),
    }


def set_native_picture_in_picture(active: bool) -> dict[str, Any]:
    """Enter or leave Android's activity-level Picture-in-Picture mode."""
    result = native_request("POST", "picture-in-picture", {"active": bool(active)})
    return {
        "ok": bool(result.get("ok", False)),
        "supported": bool(result.get("supported", False)),
        "active": bool(result.get("active", False)),
    }


def set_download_active(
    active: bool,
    *,
    count: int = 0,
    title: str | None = None,
    percent: float = 0.0,
) -> bool:
    """Tell Android whether background download work needs a foreground service."""
    payload: dict[str, Any] = {
        "active": bool(active),
        "count": max(0, int(count)),
        "percent": max(0.0, min(100.0, float(percent))),
    }
    if title:
        payload["title"] = str(title)[:300]
    result = native_request("POST", "downloads", payload)
    return bool(result.get("ok", False))


def download_timeout_event_id() -> int:
    """Return Android's monotonically increasing data-sync timeout event id."""
    result = native_request("GET", "downloads/timeout")
    try:
        return max(0, int(result.get("timeout_event_id", 0) or 0))
    except (TypeError, ValueError):
        return 0


def set_fullscreen(active: bool) -> dict[str, Any]:
    """Enter or leave Android's native fullscreen mode.

    Android's WebView does not provide a dependable browser Fullscreen API.
    The native shell therefore owns the system bars and tells the interface
    when their real state changes.
    """
    result = native_request("POST", "fullscreen", {"active": bool(active)})
    return {
        "ok": bool(result.get("ok", False)),
        "supported": bool(result.get("supported", True)),
        "active": bool(result.get("active", False)),
    }


__all__ = [
    "AndroidNativeError",
    "download_timeout_event_id",
    "export_completed_file",
    "native_endpoint",
    "native_picture_in_picture_status",
    "native_request",
    "read_clipboard_text",
    "reveal_file",
    "select_directory",
    "select_file",
    "set_download_active",
    "set_fullscreen",
    "set_native_picture_in_picture",
    "set_playback_active",
    "share_file",
    "write_clipboard_text",
]
