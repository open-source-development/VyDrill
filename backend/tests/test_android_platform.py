"""Tests for the Android-specific platform integration."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from _support import fake_executable, install_probe_stub

from vydrill_engine.application.job_service import JobService
from vydrill_engine.domain.models import JobConfig, MediaInfo
from vydrill_engine.platform import android, binaries, dialogs, js_runtime, paths
from vydrill_engine.streaming.stream_service import StreamService


@pytest.fixture(autouse=True)
def _probe_the_test_doubles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the engine's version probe read what a test double recorded.

    The packaged QuickJS keeps the file name the Android build gives it, so
    a Windows runner cannot start the double; the probe reads the version it
    recorded instead.
    """
    install_probe_stub(monkeypatch)


@pytest.fixture(autouse=True)
def _clean_android_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("P4A_BOOTSTRAP", raising=False)
    monkeypatch.delenv("ANDROID_APP_PATH", raising=False)
    monkeypatch.delenv(paths.DOWNLOAD_DIR_ENV, raising=False)
    monkeypatch.delenv(android.CONFIG_ENV, raising=False)
    monkeypatch.delenv(android.URL_ENV, raising=False)
    monkeypatch.delenv(android.TOKEN_ENV, raising=False)
    monkeypatch.delenv(android.FFMPEG_PATH_ENV, raising=False)
    monkeypatch.delenv(android.FFPROBE_PATH_ENV, raising=False)
    monkeypatch.delenv(android.JS_RUNTIME_PATH_ENV, raising=False)
    monkeypatch.delenv(android.NATIVE_LIBRARY_DIR_ENV, raising=False)


def test_android_is_detected_from_the_p4a_environment(monkeypatch) -> None:
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")

    assert paths.detect_platform() == "android"


def test_android_downloads_use_the_app_owned_staging_root(
    tmp_path: Path, monkeypatch
) -> None:
    staging = tmp_path / "external" / "VyDrill" / "downloads"
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv(paths.DOWNLOAD_DIR_ENV, str(staging))

    assert paths.default_download_dir() == staging.resolve()


def test_android_binaries_are_found_in_the_private_bin_folder(
    tmp_path: Path, monkeypatch
) -> None:
    app_path = tmp_path / "app"
    binary_dir = app_path / ".bin"
    binary_dir.mkdir(parents=True)
    ffmpeg = fake_executable(binary_dir / "ffmpeg", "ffmpeg version 8.0.1")
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv("ANDROID_APP_PATH", str(app_path))

    manager = binaries.BinaryManager()
    status = manager.status(binaries.FFMPEG)

    assert status.found is True
    assert status.path == str(ffmpeg.resolve())


@pytest.mark.skipif(
    os.name == "nt", reason="Symlinks require elevated privileges on Windows"
)
def test_android_binaries_keep_their_invocation_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    """The reported FFmpeg path must still be named ``ffmpeg``.

    python-for-android exposes its native executable as
    ``lib/<abi>/libffmpegbin.so`` and creates ``.bin/ffmpeg`` as the
    executable symlink.  Resolving that symlink would leave yt-dlp looking
    for ``ffmpeg`` in the native-library directory, where it does not exist.
    """
    app_path = tmp_path / "app"
    binary_dir = app_path / ".bin"
    binary_dir.mkdir(parents=True)
    native = tmp_path / "lib" / "x86_64" / "libffmpegbin.so"
    native.parent.mkdir(parents=True)
    fake_executable(native, "ffmpeg version 8.0.1")
    ffmpeg = binary_dir / "ffmpeg"
    ffmpeg.symlink_to(native)
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv("ANDROID_APP_PATH", str(app_path))

    manager = binaries.BinaryManager()
    status = manager.status(binaries.FFMPEG)

    assert status.found is True
    assert status.path == str(ffmpeg.absolute())
    assert Path(status.path).parent == binary_dir
    assert Path(status.path).resolve() == native.resolve()


def test_android_binaries_use_the_exact_packaged_paths(
    tmp_path: Path, monkeypatch
) -> None:
    """The activity exports ABI-correct executables for the shared engine."""
    native_dir = tmp_path / "lib" / "x86_64"
    native_dir.mkdir(parents=True)
    ffmpeg = fake_executable(native_dir / "libffmpegbin.so", "ffmpeg version 8.0.1")
    ffprobe = fake_executable(native_dir / "libffprobebin.so", "ffprobe version 8.0.1")
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv(android.NATIVE_LIBRARY_DIR_ENV, str(native_dir))
    monkeypatch.setenv(android.FFMPEG_PATH_ENV, str(ffmpeg))
    monkeypatch.setenv(android.FFPROBE_PATH_ENV, str(ffprobe))

    manager = binaries.BinaryManager()

    assert manager.status(binaries.FFMPEG).path == str(ffmpeg.absolute())
    assert manager.status(binaries.FFPROBE).path == str(ffprobe.absolute())


def test_android_binaries_fall_back_to_the_native_library_directory(
    tmp_path: Path, monkeypatch
) -> None:
    """The native-library directory is enough to find the packaged tools."""
    native_dir = tmp_path / "lib" / "arm64-v8a"
    native_dir.mkdir(parents=True)
    ffmpeg = fake_executable(native_dir / "libffmpegbin.so", "ffmpeg version 8.0.1")
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv(android.NATIVE_LIBRARY_DIR_ENV, str(native_dir))

    manager = binaries.BinaryManager()

    assert manager.status(binaries.FFMPEG).path == str(ffmpeg.absolute())


def test_packaged_android_quickjs_is_detected_from_its_exact_path(
    tmp_path: Path, monkeypatch
) -> None:
    """QuickJS is a shared library with an executable entry point in the APK."""
    native_dir = tmp_path / "lib" / "x86_64"
    native_dir.mkdir(parents=True)
    quickjs = fake_executable(
        native_dir / "libquickjsbin.so",
        "quickjs-ng 0.18.0",
    )
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setenv(android.JS_RUNTIME_PATH_ENV, str(quickjs))

    status = js_runtime.detect_js_runtime()

    assert status is not None
    assert status.name == "quickjs"
    assert status.path == str(quickjs.absolute())
    assert status.version == "quickjs-ng 0.18.0"
    assert status.supported is True
    assert js_runtime.js_runtimes_option() == {
        "quickjs": {"path": str(quickjs.absolute())}
    }


def test_ytdlp_receives_the_exact_packaged_ffmpeg_path(
    tmp_path: Path, monkeypatch
) -> None:
    """yt-dlp needs the file name to derive ``libffprobebin.so`` correctly."""
    packaged = tmp_path / "lib" / "x86_64" / "libffmpegbin.so"

    class _Binaries:
        def ffmpeg_path(self) -> str:
            return str(packaged)

    class _Adapter:
        def download_options(self, info, config) -> dict:
            return {}

    class _YoutubeDL:
        options: ClassVar[dict] = {}

        def __init__(self, options: dict) -> None:
            type(self).options = options

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def download(self, urls) -> None:
            template = self.options["outtmpl"]
            Path(template.replace("%(ext)s", "mp4")).write_bytes(b"media")

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=_YoutubeDL))

    service = object.__new__(JobService)
    service.binaries = _Binaries()  # type: ignore[assignment]
    info = MediaInfo(source_key="test", url="https://example.test/video", title="Video")
    config = JobConfig(url=info.url, output_dir=str(tmp_path), container="mp4")
    job = SimpleNamespace(id="job-1")
    output = tmp_path / "video.mp4"

    produced = service._download(
        _Adapter(),  # type: ignore[arg-type]
        info,
        config,
        output,
        job,  # type: ignore[arg-type]
        threading.Event(),
    )

    assert produced == output
    assert _YoutubeDL.options["ffmpeg_location"] == str(packaged)

    streaming = StreamService(
        registry=None,  # type: ignore[arg-type]
        cache_dir=tmp_path / "streams",
        binaries=_Binaries(),
    )
    assert streaming._ffmpeg_location() == str(packaged)


def test_quickjs_ng_zero_versions_are_supported() -> None:
    assert js_runtime._is_supported("quickjs", "0.18.0") is True
    assert js_runtime._is_supported("quickjs", "0.11.0") is False
    assert js_runtime._is_supported("quickjs", "2024.1.1") is True


def test_android_dialogs_use_the_native_bridge(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []
    monkeypatch.setenv("P4A_BOOTSTRAP", "webview")
    monkeypatch.setattr(
        android,
        "select_directory",
        lambda title: calls.append(("directory", title)) or "/staging/folder",
    )
    monkeypatch.setattr(
        android,
        "select_file",
        lambda kind, title: calls.append(("file", (kind, title))) or "/cache/input.mp4",
    )

    assert dialogs.select_directory("Folder") == "/staging/folder"
    assert dialogs.select_file("Media", "media") == "/cache/input.mp4"
    assert calls == [("directory", "Folder"), ("file", ("media", "Media"))]


def test_native_configuration_can_supply_the_endpoint(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "native.json"
    config.write_text(
        json.dumps({"url": "http://127.0.0.1:45678", "token": "secret"}),
        encoding="utf-8",
    )
    monkeypatch.setenv(android.CONFIG_ENV, str(config))

    assert android.native_endpoint() == ("http://127.0.0.1:45678", "secret")


def test_native_fullscreen_is_forwarded_to_the_android_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Python side must report the real state chosen by Android."""
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, payload: dict[str, object]):
        calls.append((method, path, payload))
        return {"ok": True, "supported": True, "active": True}

    monkeypatch.setattr(android, "native_request", request)

    assert android.set_fullscreen(True) == {
        "ok": True,
        "supported": True,
        "active": True,
    }
    assert calls == [("POST", "fullscreen", {"active": True})]


def test_native_structured_errors_keep_their_code_status_and_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A native refusal must not be flattened into a generic exception."""
    monkeypatch.setenv(android.URL_ENV, "http://127.0.0.1:45678")
    monkeypatch.setenv(android.TOKEN_ENV, "secret")
    body = json.dumps(
        {
            "ok": False,
            "error": {
                "code": "ANDROID_FOREGROUND_SERVICE_INELIGIBLE",
                "message": "VyDrill is not currently visible.",
                "retryable": True,
                "status": 409,
                "details": {"service": "download"},
            },
        }
    ).encode("utf-8")

    class FailingOpener:
        def open(self, _request, timeout: float):
            raise urllib.error.HTTPError(
                "http://127.0.0.1:45678/playback",
                409,
                "Conflict",
                {},
                io.BytesIO(body),
            )

    monkeypatch.setattr(
        android.urllib.request,
        "build_opener",
        lambda *_handlers: FailingOpener(),
    )

    with pytest.raises(android.AndroidNativeError) as caught:
        android.native_request("POST", "playback", {"active": True})

    error = caught.value
    assert isinstance(error, RuntimeError)
    assert error.code == "ANDROID_FOREGROUND_SERVICE_INELIGIBLE"
    assert error.retryable is True
    assert error.status == 409
    assert error.details == {"service": "download"}
    assert error.to_dict() == {
        "code": "ANDROID_FOREGROUND_SERVICE_INELIGIBLE",
        "message": "VyDrill is not currently visible.",
        "retryable": True,
        "details": {"service": "download"},
        "status": 409,
    }


def test_download_timeout_event_id_is_numeric(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Python client reads Android's monotonic timeout event id."""
    monkeypatch.setattr(
        android,
        "native_request",
        lambda _method, _path: {"ok": True, "timeout_event_id": "7"},
    )

    assert android.download_timeout_event_id() == 7
