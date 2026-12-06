"""Android service startup regression tests."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import parse_qs, urlsplit

import pytest
from p4a_hook import (
    PERMISSION_ELEMENTS,
    _copy_java_sources,
    _ensure_permissions,
    _patch_webview_loader,
    _replace_required,
    target_package,
    youtube_only_build,
)
from vydrill_mobile import entry

from vydrill_desktop.bridge import BridgeServer


class FakeSettingsRepository:
    """Record the Android staging output directory."""

    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def set(self, key: str, value: object) -> None:
        self.values[key] = value


class FakeApplication:
    """Minimal application surface used by the Android entry point."""

    def __init__(self) -> None:
        self.settings_repo = FakeSettingsRepository()
        self.stream = object()
        self.started = False
        self.stopped = False
        self.event_sink = None

    def set_event_sink(self, sink) -> None:
        self.event_sink = sink

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True


class FakeBridge:
    """Bridge double whose tokenized URL mirrors the production contract."""

    token = "android-session-token"
    url = f"http://127.0.0.1:5000/?token={token}"
    clean_url = "http://127.0.0.1:5000/"

    def __init__(self, *_args, **_kwargs) -> None:
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def publish_event(self, _job_id: str, _event_type: str, _payload: dict[str, object]) -> None:
        return None


def test_android_startup_keeps_the_media_authorization_token(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """The WebView must start with the token needed by native media requests."""
    static_dir = tmp_path / "static"
    (static_dir / "legacy").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    (static_dir / "legacy" / "index.html").write_text("<html></html>", encoding="utf-8")

    application = FakeApplication()
    assets_module = ModuleType("vydrill_desktop.assets")
    assets_module.resolve_static_dir = lambda: static_dir
    bridge_module = ModuleType("vydrill_desktop.bridge")
    bridge_module.BridgeServer = FakeBridge
    bootstrap_module = ModuleType("vydrill_engine.application.bootstrap")
    bootstrap_module.build_application = lambda **_kwargs: application
    server_module = ModuleType("vydrill_engine.ipc.server")
    server_module.IpcServer = lambda _application: object()

    monkeypatch.setitem(sys.modules, "vydrill_desktop.assets", assets_module)
    monkeypatch.setitem(sys.modules, "vydrill_desktop.bridge", bridge_module)
    monkeypatch.setitem(sys.modules, "vydrill_engine.application.bootstrap", bootstrap_module)
    monkeypatch.setitem(sys.modules, "vydrill_engine.ipc.server", server_module)
    monkeypatch.setattr(entry, "_configure_tls_trust", lambda: None)
    monkeypatch.setattr(entry, "_wait_for_health", lambda: True)
    monkeypatch.setattr(entry, "_bridge", None)
    monkeypatch.setattr(entry, "_application", None)

    data_root = tmp_path / "data"
    config_root = tmp_path / "config"
    output_dir = tmp_path / "output"
    url = entry.start_service(str(data_root), str(config_root), str(output_dir))

    query = parse_qs(urlsplit(url).query)
    assert query["token"] == [FakeBridge.token]
    assert url != FakeBridge.clean_url
    assert application.settings_repo.values["output_dir"] == str(output_dir)
    assert application.started

    # A repeated startup must preserve the same authorized URL.
    assert entry.start_service(str(data_root), str(config_root), str(output_dir)) == url

    entry.stop_service()
    assert application.stopped


def test_android_shell_and_python_bridge_share_the_session_token(
    monkeypatch,
) -> None:
    """The Java shell's token must be the token accepted by the bridge."""
    monkeypatch.setenv("VYDRILL_BRIDGE_TOKEN", "shared-android-token")
    bridge = BridgeServer(object())

    assert bridge.token == "shared-android-token"
    assert parse_qs(urlsplit(bridge.url).query)["token"] == ["shared-android-token"]


def test_android_activity_publishes_the_shared_bridge_token() -> None:
    """The token must be exported before python-for-android starts Python."""
    repo_root = Path(__file__).resolve().parents[2]
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")

    assert 'BRIDGE_TOKEN_ENV = "VYDRILL_BRIDGE_TOKEN"' in activity_source
    assert "nativeSetenv(BRIDGE_TOKEN_ENV, bridgeToken)" in activity_source
    assert "static void loadBridgeUrl()" in activity_source


def test_android_download_service_publication_is_retried_after_a_refusal(
    monkeypatch,
) -> None:
    """A transient native refusal must not leave a queued job unprotected."""
    attempts: list[bool] = []

    def publish(active: bool, **_kwargs) -> bool:
        attempts.append(active)
        return len(attempts) > 1

    monkeypatch.setenv("VYDRILL_NATIVE_URL", "http://127.0.0.1:1/")
    monkeypatch.setattr(
        "vydrill_engine.platform.android.set_download_active",
        publish,
    )
    monkeypatch.setattr(entry, "_download_jobs", {})
    monkeypatch.setattr(entry, "_download_service_signature", None)

    entry._publish_android_download_state(
        "job-1",
        "job.created",
        {"title": "A download"},
    )
    entry._publish_android_download_state(
        "job-1",
        "job.started",
        {"title": "A download"},
    )

    assert attempts == [True, True]


def test_android_download_timeout_cancels_the_active_transfers(
    monkeypatch,
) -> None:
    """Android's data-sync timeout must stop the jobs it protected."""
    cancelled_workers: list[str] = []
    cancelled_jobs: list[str] = []

    class WorkerPool:
        def cancel(self, job_id: str) -> bool:
            cancelled_workers.append(job_id)
            return True

    class Jobs:
        def cancel(self, job_id: str) -> bool:
            cancelled_jobs.append(job_id)
            return True

    application = type("Application", (), {"worker_pool": WorkerPool(), "jobs": Jobs()})()
    monkeypatch.setattr(entry, "_application", application)
    monkeypatch.setattr(entry, "_download_jobs", {"job-1": {"state": "DOWNLOADING"}})

    entry._cancel_downloads_after_native_timeout()

    assert cancelled_workers == ["job-1"]
    assert cancelled_jobs == ["job-1"]


def test_download_timeout_monitor_handles_each_new_event_and_keeps_running(
    monkeypatch,
) -> None:
    """A sticky timeout flag would miss a second Android 15 expiry."""
    event_ids = iter([1, 1, 2])
    waits = iter([False, False, False, True])
    cancellations: list[int] = []

    class StopEvent:
        def wait(self, _timeout: float) -> bool:
            return next(waits)

    monkeypatch.setattr(entry, "_download_timeout_stop", StopEvent())
    monkeypatch.setattr(entry, "_download_timeout_event_id", 0)
    monkeypatch.setattr(
        entry,
        "_download_jobs",
        {"job-1": {"state": "DOWNLOADING"}},
    )
    monkeypatch.setattr(
        entry,
        "_cancel_downloads_after_native_timeout",
        lambda: cancellations.append(entry._download_timeout_event_id),
    )
    monkeypatch.setattr(
        "vydrill_engine.platform.android.download_timeout_event_id",
        lambda: next(event_ids),
    )

    entry._monitor_download_service_timeout()

    assert cancellations == [1, 2]
    assert entry._download_timeout_event_id == 2


def test_required_source_replacement_is_idempotent_and_fail_closed() -> None:
    """A p4a upgrade must not silently produce a partial lifecycle patch."""
    patched = _replace_required(
        "before old after",
        "old",
        "new",
        description="test anchor",
    )
    assert patched == "before new after"
    assert (
        _replace_required(
            patched,
            "old",
            "new",
            description="test anchor",
        )
        == patched
    )
    with pytest.raises(RuntimeError, match="test anchor"):
        _replace_required(
            patched,
            "missing",
            "replacement",
            description="test anchor",
        )

    # A replacement may extend the original block.  The completed form must
    # be detected before the old substring so a second hook pass is harmless.
    extended = _replace_required(
        "before old after",
        "old",
        "old\nnew",
        description="extended test anchor",
    )
    assert _replace_required(
        extended,
        "old",
        "old\nnew",
        description="extended test anchor",
    ) == extended
    assert extended.count("new") == 1


def test_p4a_hook_guards_the_process_scoped_python_lifecycle() -> None:
    """The generated bootstrap must start CPython once per Android process."""
    repo_root = Path(__file__).resolve().parents[2]
    hook_source = (repo_root / "apps/Mobile_apk/p4a_hook.py").read_text(encoding="utf-8")

    assert "_patch_python_activity(dist_dir)" in hook_source
    assert "process-scoped Python lifecycle patch" in hook_source
    assert "startPythonEngine = !mPythonEngineStarted" in hook_source
    assert "Ignoring a stale Activity bootstrap" in hook_source
    assert "ASSET_UNPACK_LOCK" in hook_source
    assert "Destroying one Activity must not kill them" in hook_source
    assert "onWebViewHistoryChanged" in hook_source
    assert "doUpdateVisitedHistory" in hook_source


def test_p4a_hook_keeps_the_webview_layout_parameters_type_safe() -> None:
    """AbsoluteLayout must not receive generic ViewGroup parameters."""
    repo_root = Path(__file__).resolve().parents[2]
    hook_source = (repo_root / "apps/Mobile_apk/p4a_hook.py").read_text(encoding="utf-8")
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")

    assert "new AbsoluteLayout.LayoutParams(" in hook_source
    assert "mWebView.setLayoutParams(new ViewGroup.LayoutParams(" not in activity_source
    assert "AbsoluteLayout-specific WebView parameters" in activity_source


def test_p4a_hook_adds_each_missing_permission_independently() -> None:
    """One permission supplied by p4a must not hide all the others."""
    existing = (
        '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />\n'
    )
    manifest = (
        "<manifest>\n"
        + existing
        + "    <application android:label=\"VyDrill\" />\n"
        + "</manifest>\n"
    )

    patched = _ensure_permissions(manifest)

    for element in PERMISSION_ELEMENTS:
        assert patched.count(element) == 1
    assert (
        patched.count('android:name="android.permission.FOREGROUND_SERVICE"') == 1
    )

    # A second hook pass must not duplicate any declaration.
    assert _ensure_permissions(patched) == patched


def test_p4a_hook_replaces_the_clean_webview_url(tmp_path: Path) -> None:
    """The generated loader must open the tokenized URL, not the clean one."""
    loader = (
        tmp_path
        / "src/main/java/org/kivy/android/WebViewLoader.java"
    )
    loader.parent.mkdir(parents=True)
    loader.write_text(
        'PythonActivity.mActivity.loadUrl("http://127.0.0.1:5000/");\n',
        encoding="utf-8",
    )

    _patch_webview_loader(tmp_path)

    patched = loader.read_text(encoding="utf-8")
    assert "com.vydrill.mobile.VyDrillActivity.loadBridgeUrl();" in patched
    assert 'loadUrl("http://127.0.0.1:5000/")' not in patched

    # A second hook pass must remain harmless.
    _patch_webview_loader(tmp_path)
    assert loader.read_text(encoding="utf-8") == patched


def test_p4a_hook_uses_the_package_of_the_application_being_built(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """The YouTube application must carry its own package everywhere."""
    monkeypatch.setenv("VYDRILL_ANDROID_PACKAGE", "com.vydrill.youtube")
    assert target_package() == "com.vydrill.youtube"

    loader = tmp_path / "src/main/java/org/kivy/android/WebViewLoader.java"
    loader.parent.mkdir(parents=True)
    loader.write_text(
        'PythonActivity.mActivity.loadUrl("http://127.0.0.1:5000/");\n',
        encoding="utf-8",
    )

    _patch_webview_loader(tmp_path)

    patched = loader.read_text(encoding="utf-8")
    assert "com.vydrill.youtube.VyDrillActivity.loadBridgeUrl();" in patched
    assert "com.vydrill.mobile" not in patched


def test_p4a_hook_rewrites_the_java_sources_for_the_youtube_application(
    tmp_path: Path,
) -> None:
    """Both applications must run the same code under their own package."""
    _copy_java_sources(tmp_path, "com.vydrill.youtube")

    java_root = tmp_path / "src/main/java/com/vydrill/youtube"
    activity = (java_root / "VyDrillActivity.java").read_text(encoding="utf-8")
    assert activity.startswith("package com.vydrill.youtube;")
    assert "com.vydrill.mobile" not in activity

    provider = (java_root / "VyDrillFileProvider.java").read_text(encoding="utf-8")
    assert '"com.vydrill.youtube.files"' in provider

    service = (java_root / "VyDrillService.java").read_text(encoding="utf-8")
    assert '"com.vydrill.youtube.action.PLAY"' in service


def test_p4a_hook_reports_the_youtube_only_build(
    monkeypatch,
) -> None:
    """The engine must learn from the build that it serves YouTube only."""
    monkeypatch.delenv("VYDRILL_YOUTUBE_ONLY", raising=False)
    assert youtube_only_build() is False

    monkeypatch.setenv("VYDRILL_YOUTUBE_ONLY", "1")
    assert youtube_only_build() is True

    monkeypatch.setenv("VYDRILL_YOUTUBE_ONLY", "0")
    assert youtube_only_build() is False


def test_android_activity_passes_the_youtube_only_marker_to_the_engine() -> None:
    """The Activity must tell the engine which application it belongs to."""
    repo_root = Path(__file__).resolve().parents[2]
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")

    assert 'YOUTUBE_ONLY_ENV = "VYDRILL_YOUTUBE_ONLY"' in activity_source
    assert 'YOUTUBE_ONLY_META_DATA = "com.vydrill.youtube_only"' in activity_source
    assert 'nativeSetenv(YOUTUBE_ONLY_ENV, youtubeOnlyBuild() ? "1" : "0")' in activity_source
    assert "info.metaData.get(YOUTUBE_ONLY_META_DATA)" in activity_source


def test_python_startup_failure_is_published_for_the_android_shell(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """A Python exception must become a status the user can be shown."""
    status_file = tmp_path / "vydrill_startup.json"
    monkeypatch.setenv(entry.STARTUP_STATUS_ENV, str(status_file))
    monkeypatch.setattr(
        entry,
        "_android_roots",
        lambda: (str(tmp_path / "data"), str(tmp_path / "config"), str(tmp_path / "output")),
    )

    def fail_start(*_args, **_kwargs):
        raise RuntimeError("the packaged frontend is missing")

    monkeypatch.setattr(entry, "start_service", fail_start)

    assert entry.main() == 1
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["state"] == "error"
    assert status["error_type"] == "RuntimeError"
    assert "frontend is missing" in status["message"]


def test_packaged_entrypoint_propagates_the_startup_exit_code(
    monkeypatch,
) -> None:
    """The p4a interpreter must receive a nonzero startup status."""
    repo_root = Path(__file__).resolve().parents[2]
    packaged_main = repo_root / "apps/Mobile_apk/python/main.py"
    monkeypatch.setattr(entry, "main", lambda: 7)

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(packaged_main), run_name="__main__")

    assert caught.value.code == 7


def test_android_activity_watches_python_startup_status() -> None:
    """The shell must have a visible error path for a failed Python start."""
    repo_root = Path(__file__).resolve().parents[2]
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")

    assert 'STARTUP_STATUS_ENV = "VYDRILL_STARTUP_STATUS"' in activity_source
    assert "checkStartupStatus()" in activity_source
    assert "showStartupError(" in activity_source
    assert "new AlertDialog.Builder(this)" in activity_source
    assert 'setNegativeButton("Retry"' in activity_source


def test_android_native_helpers_cover_fullscreen_notifications_and_wake_lock() -> None:
    """The native shell must contain each lifecycle hook used by the engine."""
    repo_root = Path(__file__).resolve().parents[2]
    java_root = repo_root / "apps/Mobile_apk/java/com/vydrill/mobile"
    activity = (java_root / "VyDrillActivity.java").read_text(encoding="utf-8")
    native_server = (java_root / "NativeControlServer.java").read_text(encoding="utf-8")
    service = (java_root / "VyDrillService.java").read_text(encoding="utf-8")

    assert "public static void loadBridgeUrl()" in activity
    assert "setNativeFullscreenBlocking(boolean active)" in activity
    assert "setDecorFitsSystemWindows(false)" in activity
    assert "requestNotificationPermissionIfNeeded()" in activity
    assert "vydrill:native-fullscreen" in activity
    assert "if (nativeFullscreen)" in activity

    assert 'path.equals("fullscreen")' in native_server
    assert "setFullscreen(requiredBoolean" in native_server
    assert "requestNotificationPermissionIfNeeded()" in native_server

    assert "PowerManager.PARTIAL_WAKE_LOCK" in service
    assert "return START_NOT_STICKY;" in service


def test_android_notification_commands_survive_activity_destruction() -> None:
    """A foreground playback service must still control the retained WebView."""
    repo_root = Path(__file__).resolve().parents[2]
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")

    assert "private static volatile WebView mediaWebView;" in activity_source
    assert "final WebView webView = mediaWebView;" in activity_source
    assert "mediaWebView = null;" not in activity_source
    assert "currentActivity = null;" in activity_source


def test_android_shell_uses_predictive_back_and_a_real_process_restart() -> None:
    """Back and Retry must work on current Android without a second interpreter."""
    repo_root = Path(__file__).resolve().parents[2]
    activity_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/VyDrillActivity.java"
    ).read_text(encoding="utf-8")
    hook_source = (repo_root / "apps/Mobile_apk/p4a_hook.py").read_text(encoding="utf-8")

    assert "OnBackInvokedCallback" in activity_source
    assert "registerOnBackInvokedCallback" in activity_source
    assert "Api33BackNavigation.unregister" in activity_source
    assert "shouldInterceptBack()" in activity_source
    assert "updateBackCallbackState()" in activity_source
    assert "onWebViewHistoryChanged()" in activity_source
    assert "handleBackRequested()" in activity_source
    assert "handleLegacyRootBackRequested()" in activity_source
    assert "KeyEvent.KEYCODE_BACK" in activity_source
    assert "android:enableOnBackInvokedCallback=\"true\"" in hook_source
    assert "doUpdateVisitedHistory" in hook_source
    assert "AlarmManager" in activity_source
    assert "android.os.Process.killProcess" in activity_source
    assert "createBridgeToken()" in activity_source
    assert "private static volatile String bridgeToken;" in activity_source


def test_android_services_avoid_duplicate_audio_focus_and_handle_fgs_timeout() -> None:
    """Chromium owns audio focus; Android 15 must be able to stop data sync."""
    repo_root = Path(__file__).resolve().parents[2]
    java_root = repo_root / "apps/Mobile_apk/java/com/vydrill/mobile"
    playback = (java_root / "VyDrillService.java").read_text(encoding="utf-8")
    downloads = (java_root / "VyDrillDownloadService.java").read_text(encoding="utf-8")
    native_server = (java_root / "NativeControlServer.java").read_text(encoding="utf-8")

    assert "AudioManager" not in playback
    assert "requestAudioFocus" not in playback
    assert "setSessionActivity(activityPendingIntent())" in playback
    assert "EXTRA_SESSION_ID" in playback
    assert "onTimeout(int startId, int fgsId)" in downloads
    assert "markDownloadTimedOut()" in downloads
    assert "timeout_event_id" in native_server
    assert "AtomicLong" in native_server
    assert "isForegroundServiceStartEligible()" in native_server
    assert "startAndAwaitForegroundService" in native_server
    assert "acknowledgeForegroundServiceStart" in native_server
    assert "ANDROID_FOREGROUND_SERVICE_START_TIMEOUT" in native_server
    assert "acknowledgeForegroundServiceStart" in playback
    assert "acknowledgeForegroundServiceStart" in downloads
    assert playback.index("startForeground(") < playback.index(
        "acknowledgeForegroundServiceStart"
    )
    assert downloads.index("startForeground(") < downloads.index(
        "acknowledgeForegroundServiceStart"
    )


def test_android_native_helpers_cover_picture_in_picture_and_downloads() -> None:
    """The native shell must expose the complete PiP and download lifecycle."""
    repo_root = Path(__file__).resolve().parents[2]
    java_root = repo_root / "apps/Mobile_apk/java/com/vydrill/mobile"
    activity = (java_root / "VyDrillActivity.java").read_text(encoding="utf-8")
    native_server = (java_root / "NativeControlServer.java").read_text(encoding="utf-8")
    downloads = (java_root / "VyDrillDownloadService.java").read_text(encoding="utf-8")

    assert 'path.equals("picture-in-picture")' in native_server
    assert "setPictureInPicture(requiredBoolean" in native_server
    assert "setDownloadsActive(request.json)" in native_server

    assert "PackageManager.FEATURE_PICTURE_IN_PICTURE" in activity
    assert "enterPictureInPictureMode(params)" in activity
    assert "awaitNativePictureInPictureState" in activity
    assert "vydrill:native-picture-in-picture" in activity
    assert "onPictureInPictureModeChanged" in activity

    assert "PowerManager.PARTIAL_WAKE_LOCK" in downloads
    assert "FOREGROUND_SERVICE_TYPE_DATA_SYNC" in downloads
    assert "stopDownloadService" in downloads


def test_native_control_startup_failure_is_clean_and_retryable() -> None:
    """A native endpoint failure must not leave a half-started socket behind."""
    repo_root = Path(__file__).resolve().parents[2]
    native_source = (
        repo_root / "apps/Mobile_apk/java/com/vydrill/mobile/NativeControlServer.java"
    ).read_text(encoding="utf-8")

    assert "private volatile boolean available;" in native_source
    assert "serverSocket = null;" in native_source
    assert "token = null;" in native_source
    assert "deleteConfiguration();" in native_source
    assert "public boolean isAvailable()" in native_source
