package com.vydrill.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;
import android.widget.Toast;

import org.json.JSONObject;
import org.kivy.android.PythonActivity;

import java.io.File;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.ArrayDeque;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * The Android entry point for VyDrill.
 *
 * <p>python-for-android starts the embedded Python interpreter and loads the
 * production web application from the protected loopback bridge.  This
 * activity adds the operating-system integration that a desktop shell does
 * not need: a native control endpoint, document pickers, a foreground
 * playback service and Android's scoped-storage export rules.</p>
 */
public class VyDrillActivity extends PythonActivity {
    private static final String TAG = "VyDrillActivity";

    private static final int REQUEST_OPEN_FILE = 4101;
    private static final int REQUEST_OPEN_DIRECTORY = 4102;
    private static final int REQUEST_STORAGE_PERMISSION = 4103;
    private static final int REQUEST_NOTIFICATION_PERMISSION = 4104;
    private static final int REQUEST_RESTART = 4105;
    private static final long PICKER_TIMEOUT_SECONDS = 900L;

    private static final String FFMPEG_PATH_ENV = "VYDRILL_ANDROID_FFMPEG_PATH";
    private static final String FFPROBE_PATH_ENV = "VYDRILL_ANDROID_FFPROBE_PATH";
    private static final String JS_RUNTIME_PATH_ENV = "VYDRILL_ANDROID_JS_RUNTIME_PATH";
    private static final String NATIVE_LIBRARY_DIR_ENV =
            "VYDRILL_ANDROID_NATIVE_LIBRARY_DIR";
    private static final String ANDROID_SDK_INT_ENV = "VYDRILL_ANDROID_SDK_INT";
    private static final String BRIDGE_TOKEN_ENV = "VYDRILL_BRIDGE_TOKEN";
    private static final String STARTUP_STATUS_ENV = "VYDRILL_STARTUP_STATUS";
    private static final String READY_TIMEOUT_ENV = "VYDRILL_READY_TIMEOUT_SECONDS";
    private static final String STARTUP_STATUS_FILE = "vydrill_startup.json";
    private static final long STARTUP_STATUS_POLL_MS = 250L;
    private static final long ASSET_STARTUP_WATCHDOG_MS = 120_000L;
    private static final long ENGINE_READY_TIMEOUT_SECONDS = 90L;
    private static final long ENGINE_STARTUP_MARGIN_MS = 60_000L;
    /** How long after a ready engine the rendered-interface check waits. */
    private static final long BLANK_PAGE_CHECK_DELAY_MS = 20_000L;
    /** How many WebView console messages are kept for failure reports. */
    private static final int CONSOLE_MESSAGE_LIMIT = 12;
    /** How much of one console message is kept for a failure report. */
    private static final int CONSOLE_MESSAGE_LENGTH = 300;
    /** Preference that records whether the first-run permissions were asked. */
    private static final String FIRST_RUN_PERMISSIONS_KEY = "vydrill_permissions_asked";
    /** Manifest entry that marks the YouTube-only build. */
    private static final String YOUTUBE_ONLY_META_DATA = "com.vydrill.youtube_only";
    /** The environment variable the engine reads to serve YouTube only. */
    private static final String YOUTUBE_ONLY_ENV = "VYDRILL_YOUTUBE_ONLY";

    private static volatile VyDrillActivity currentActivity;

    /**
     * When the playback foreground service last went away.
     *
     * <p>A playlist that moves from one track to the next passes through a
     * short gap in which no media is playing: the ended track releases the
     * service before the next one has opened. If the window went hidden in
     * that gap — the screen being off, another application in front — the
     * WebView would suspend the page precisely while the next track is being
     * opened, and the transition would fail with a fetch error. The grace
     * window keeps the view tree reported visible for a few seconds after
     * the service stops, which bridges the gap; a user who actually stopped
     * playback loses nothing, because a paused or hidden page costs almost
     * nothing for that long.</p>
     */
    private static final long PLAYBACK_GRACE_MS = 30_000L;
    private static volatile long playbackServiceStoppedAt;

    /**
     * The WebView that owns the foreground media element.
     *
     * <p>This reference intentionally outlives the Activity.  Android may
     * destroy the Activity while a foreground playback service keeps the
     * process alive.  The notification's transport controls must still be
     * able to reach the media element in that case.</p>
     */
    private static volatile WebView mediaWebView;

    private final Object pickerLock = new Object();
    private static final SecureRandom secureRandom = new SecureRandom();
    private PendingResult pendingPicker;
    private static volatile String bridgeToken;
    private File startupStatusFile;
    private Handler startupHandler;
    private long startupDeadline;
    private boolean startupDialogShown;
    private boolean engineDeadlineArmed;

    /** The activity is currently visible and may show a permission dialog. */
    private volatile boolean resumed;
    /** A notification permission request is waiting for the activity to resume. */
    private boolean notificationPermissionPending;
    /** Android was already asked for notification permission in this process. */
    private boolean notificationPermissionRequested;
    /** Android's native fullscreen mode is currently active. */
    private volatile boolean nativeFullscreen;
    /** Android's activity-level Picture-in-Picture mode is currently active. */
    private volatile boolean nativePictureInPicture;
    /** Coordinates the native Picture-in-Picture state change with its caller. */
    private final Object nativePictureInPictureLock = new Object();
    /** The latest safe-area insets, in pixels. */
    private int safeInsetLeft;
    private int safeInsetTop;
    private int safeInsetRight;
    private int safeInsetBottom;
    /**
     * The root view that owns the safe-area padding.
     *
     * <p>python-for-android installs its {@code AbsoluteLayout} directly as
     * the activity content view.  A wrapper is needed so the insets can be
     * applied around the WebView without shrinking or moving the media
     * element's own layout box.</p>
     */
    private FrameLayout safeAreaRoot;
    /** Whether the asynchronously-created WebView has been configured. */
    private boolean webViewConfigured;
    /** Whether the safe-area root is currently being installed. */
    private boolean installingSafeAreaRoot;
    /** The API 33 predictive-back callback, kept as Object for older devices. */
    private Object backInvokedCallback;
    /** The time of the most recent Back press used for double-to-exit. */
    private long lastBackClick;
    /** The view Android's WebView placed fullscreen through the HTML5 API. */
    private View html5FullscreenView;
    /** The black container that carries the HTML5 fullscreen view. */
    private FrameLayout html5FullscreenContainer;
    /** Android's callback that ends the HTML5 fullscreen session. */
    private WebChromeClient.CustomViewCallback html5FullscreenCallback;
    /** The most recent WebView console messages, oldest first. */
    private final ArrayDeque<String> consoleMessages = new ArrayDeque<>();
    private final Object consoleLock = new Object();
    /** Whether the one-time rendered-interface check has been scheduled. */
    private boolean blankPageCheckScheduled;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private final Runnable startupStatusWatcher = new Runnable() {
        @Override
        public void run() {
            checkStartupStatus();
        }
    };

    /**
     * Wait for python-for-android to create its WebView.
     *
     * <p>The base activity creates the WebView only after its private files
     * have been unpacked.  Calling the configuration code directly from
     * {@code onCreate} therefore reaches a null WebView and silently leaves
     * the real one unconfigured.</p>
     */
    private final Runnable webViewConfigurationWatcher = new Runnable() {
        @Override
        public void run() {
            if (isFinishing() || isDestroyed()) {
                return;
            }
            if (mWebView != null && mLayout != null) {
                installSafeAreaRoot();
                configureWebView();
                return;
            }
            mainHandler.postDelayed(this, 100L);
        }
    };

    /** Result carried from an Android activity callback to the native server. */
    private static final class PendingResult {
        final CountDownLatch latch = new CountDownLatch(1);
        volatile String value;
        volatile String error;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        boolean engineAlreadyStarted = hasPythonEngineStarted();
        currentActivity = this;
        bridgeToken = createBridgeToken();
        startupStatusFile = new File(getFilesDir(), STARTUP_STATUS_FILE);
        if (!engineAlreadyStarted) {
            deleteStartupStatus();
        }

        NativeControlServer nativeServer =
                NativeControlServer.getInstance(getApplicationContext());
        try {
            nativeServer.start();
        } catch (Exception exc) {
            Log.e(TAG, "Could not start the Android native service.", exc);
        }

        startupDeadline = SystemClock.elapsedRealtime() + ASSET_STARTUP_WATCHDOG_MS;
        super.onCreate(savedInstanceState);
        configureEdgeToEdge();

        startupHandler = new Handler(Looper.getMainLooper());
        startupHandler.post(startupStatusWatcher);
        // The base activity creates its WebView asynchronously, after the
        // packaged Python files have been unpacked.  Watch for it instead of
        // trying to configure a WebView that does not exist yet.
        mainHandler.post(webViewConfigurationWatcher);

        if (!nativeServer.isAvailable()) {
            Toast.makeText(
                    this,
                    "Android file, clipboard, and background-playback integration is unavailable.",
                    Toast.LENGTH_LONG
            ).show();
        }
    }

    /**
     * Draw the WebView edge to edge while keeping the interface clear of
     * Android's status bar, navigation controls and display cutout.
     *
     * Android 15 enforces edge-to-edge for target SDK 35 and newer.  Older
     * releases need the equivalent layout flags.  The actual safe area is
     * applied to the root content container when the system reports its
     * insets.
     */
    private void configureEdgeToEdge() {
        Window window = getWindow();
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        if (Build.VERSION.SDK_INT >= 29) {
            window.setNavigationBarContrastEnforced(false);
        }
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false);
        } else {
            window.getDecorView().setSystemUiVisibility(
                    window.getDecorView().getSystemUiVisibility()
                            | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
            );
        }
    }

    /**
     * Configure the media and inset behaviour of python-for-android's WebView.
     *
     * <p>This method is called only after the base activity has created the
     * real WebView.  The watcher above waits for that point, so no settings
     * are accidentally applied to a temporary or missing view.</p>
     */
    private void configureWebView() {
        if (mWebView == null || mLayout == null) {
            return;
        }
        if (webViewConfigured) {
            return;
        }
        webViewConfigured = true;

        WebSettings settings = mWebView.getSettings();
        // The user starts playback with an explicit control.  Once that media
        // element has been started, Android may continue it while the app is
        // in the background and may begin the next playlist item by itself.
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        mWebView.setBackgroundColor(Color.BLACK);
        // Keep the media target separate from the visible Activity.  A
        // foreground service can outlive an Activity that Android destroyed,
        // and its notification buttons still have to reach this element.
        // Every new Activity installs its own WebView, so the retained
        // reference must follow the visible one: a WebView left over from a
        // destroyed Activity would let the notification's Play and Pause
        // buttons drive a page the user can no longer see.
        if (currentActivity == this) {
            mediaWebView = mWebView;
        }
        // A WebChromeClient is required for Chromium's own video
        // Picture-in-Picture path.  The native activity fallback remains
        // available when the WebView does not implement it.  This client
        // also implements the HTML5 fullscreen contract: without
        // onShowCustomView a page's requestFullscreen() call does nothing
        // at all in a WebView, so the interface's browser-API fallback
        // would leave a dead fullscreen button behind.
        mWebView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(android.webkit.ConsoleMessage message) {
                if (message != null) {
                    recordConsoleMessage(message.message());
                }
                return super.onConsoleMessage(message);
            }

            @Override
            public void onShowCustomView(View view, CustomViewCallback callback) {
                enterHtml5Fullscreen(view, callback);
            }

            @Override
            public void onHideCustomView() {
                exitHtml5Fullscreen();
            }
        });
        // Keep p4a's AbsoluteLayout-specific WebView parameters.  Replacing
        // them with generic ViewGroup.LayoutParams makes AbsoluteLayout cast
        // fail during the first measurement on current Android releases.

        getWindow().getDecorView().setOnSystemUiVisibilityChangeListener(
                new View.OnSystemUiVisibilityChangeListener() {
                    @Override
                    public void onSystemUiVisibilityChange(int visibility) {
                        if (safeAreaRoot != null) {
                            safeAreaRoot.requestApplyInsets();
                        } else if (mWebView != null) {
                            mWebView.requestApplyInsets();
                        }
                    }
                }
        );
        if (safeAreaRoot != null) {
            safeAreaRoot.requestApplyInsets();
        }
        updateBackCallbackState();
    }

    /**
     * Install the root view once python-for-android has published its layout.
     *
     * <p>Android calls this hook after the base activity's asynchronous
     * {@code setContentView(mLayout)}.  Wrapping that layout here gives the
     * safe-area insets a stable parent whose padding can be changed without
     * altering the WebView's own box.</p>
     */
    @Override
    public void onContentChanged() {
        super.onContentChanged();
        if (mWebView == null || mLayout == null || safeAreaRoot != null) {
            return;
        }
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                installSafeAreaRoot();
                configureWebView();
            }
        });
    }

    /** Move p4a's layout into a root that can carry the safe-area padding. */
    private void installSafeAreaRoot() {
        if (safeAreaRoot != null || installingSafeAreaRoot) {
            return;
        }
        if (mWebView == null || mLayout == null) {
            return;
        }
        ViewParentHolder holder = new ViewParentHolder(mLayout);
        if (!holder.hasParent()) {
            return;
        }

        installingSafeAreaRoot = true;
        try {
            // The root also keeps Chromium's media pipeline alive while the
            // playback service protects the process: Android reports the
            // window as hidden when the screen turns off or another
            // application comes forward, and Chromium pauses a video element
            // in a hidden window — an audio element keeps playing, which is
            // why music survives but a film does not. While the foreground
            // playback service owns the process, the media is exactly what
            // the service is protecting, so the visibility handed down the
            // view tree stays "visible" and the film continues the way the
            // music always has. When playback pauses or ends, the service is
            // released and the ordinary visibility reporting returns.
            FrameLayout root = new FrameLayout(this) {
                @Override
                public void dispatchWindowVisibilityChanged(int visibility) {
                    if (visibility != View.VISIBLE && isPlaybackProtected()) {
                        super.dispatchWindowVisibilityChanged(View.VISIBLE);
                        return;
                    }
                    super.dispatchWindowVisibilityChanged(visibility);
                }
            };
            root.setBackgroundColor(Color.BLACK);
            root.setClipToPadding(true);
            root.setFitsSystemWindows(false);
            root.setLayoutParams(new ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
            ));

            holder.removeFromParent();
            root.addView(mLayout, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
            ));
            safeAreaRoot = root;
            root.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
                @Override
                public WindowInsets onApplyWindowInsets(View view, WindowInsets insets) {
                    updateSafeArea(insets);
                    applySafeArea();
                    return insets;
                }
            });
            setContentView(root);
            root.requestApplyInsets();
        } finally {
            installingSafeAreaRoot = false;
        }
    }

    /** Small helper that keeps the p4a layout's parent handling explicit. */
    private static final class ViewParentHolder {
        private final View view;

        ViewParentHolder(View view) {
            this.view = view;
        }

        boolean hasParent() {
            return view.getParent() instanceof ViewGroup;
        }

        void removeFromParent() {
            ViewGroup parent = (ViewGroup) view.getParent();
            parent.removeView(view);
        }
    }

    /** Remember the system bars, cutout and keyboard insets. */
    private void updateSafeArea(WindowInsets insets) {
        if (insets == null) {
            return;
        }
        if (Build.VERSION.SDK_INT >= 30) {
            int bars = WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout();
            safeInsetLeft = insets.getInsets(bars).left;
            safeInsetTop = insets.getInsets(bars).top;
            safeInsetRight = insets.getInsets(bars).right;
            safeInsetBottom = Math.max(
                    insets.getInsets(bars).bottom,
                    insets.getInsets(WindowInsets.Type.ime()).bottom
            );
        } else {
            safeInsetLeft = insets.getSystemWindowInsetLeft();
            safeInsetTop = insets.getSystemWindowInsetTop();
            safeInsetRight = insets.getSystemWindowInsetRight();
            safeInsetBottom = Math.max(
                    insets.getSystemWindowInsetBottom(),
                    insets.getStableInsetBottom()
            );
        }
    }

    /**
     * Put the safe area around the WebView, or remove it in fullscreen.
     *
     * <p>The padding belongs to the root container rather than to the WebView
     * itself.  Padding a WebView changes the size of its layout viewport and
     * can move fixed-position controls or the media element; padding the
     * parent keeps the page's viewport intact while still keeping every
     * control clear of the bars, cutout and keyboard.</p>
     */
    private void applySafeArea() {
        if (mWebView != null && mWebView.getPaddingLeft() != 0) {
            mWebView.setPadding(0, 0, 0, 0);
        }
        if (safeAreaRoot == null) {
            return;
        }
        if (nativeFullscreen || nativePictureInPicture) {
            safeAreaRoot.setPadding(0, 0, 0, 0);
            return;
        }
        safeAreaRoot.setPadding(
                safeInsetLeft,
                safeInsetTop,
                safeInsetRight,
                safeInsetBottom
        );
    }

    /** Create or reuse the process-wide token for the shared bridge. */
    private static synchronized String createBridgeToken() {
        if (bridgeToken != null && bridgeToken.length() > 0) {
            return bridgeToken;
        }
        byte[] randomBytes = new byte[32];
        secureRandom.nextBytes(randomBytes);
        bridgeToken = Base64.encodeToString(
                randomBytes,
                Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING
        );
        return bridgeToken;
    }

    /**
     * Open the bridge with its media authorization token.
     *
     * <p>python-for-android's generated loader normally opens a tokenless
     * local URL.  The token is shared with Python through the environment,
     * so the WebView and Android's native media stack authorize the same
     * session.</p>
     */
    public static void loadBridgeUrl() {
        VyDrillActivity activity = currentActivity;
        if (activity == null || activity.bridgeToken == null) {
            Log.w(TAG, "No visible Activity is available for the bridge URL.");
            return;
        }
        PythonActivity.loadUrl(
                "http://127.0.0.1:5000/?token=" + Uri.encode(activity.bridgeToken)
        );
    }

    /** Remove a stale startup result before a new Python process starts. */
    private void deleteStartupStatus() {
        if (startupStatusFile == null) {
            return;
        }
        startupStatusFile.delete();
        new File(startupStatusFile.getParentFile(), STARTUP_STATUS_FILE + ".tmp").delete();
    }

    /** Read the current Python startup status, if one has been published. */
    private JSONObject readStartupStatus() {
        if (startupStatusFile == null || !startupStatusFile.isFile()) {
            return null;
        }
        FileInputStream input = null;
        try {
            long length = startupStatusFile.length();
            if (length <= 0L || length > 16_384L) {
                return null;
            }
            byte[] data = new byte[(int) length];
            input = new FileInputStream(startupStatusFile);
            int offset = 0;
            while (offset < data.length) {
                int count = input.read(data, offset, data.length - offset);
                if (count < 0) {
                    return null;
                }
                offset += count;
            }
            return new JSONObject(new String(data, StandardCharsets.UTF_8));
        } catch (Exception exc) {
            return null;
        } finally {
            if (input != null) {
                try {
                    input.close();
                } catch (Exception ignored) {
                }
            }
        }
    }

    /** Watch Python's startup result and turn a failure into a visible dialog. */
    private void checkStartupStatus() {
        if (startupHandler == null || startupDialogShown || isFinishing()) {
            return;
        }
        JSONObject status = readStartupStatus();
        if (status != null) {
            String state = status.optString("state", "");
            if ("ready".equals(state)) {
                startupHandler.removeCallbacks(startupStatusWatcher);
                scheduleBlankPageCheck();
                return;
            }
            if ("starting".equals(state) && !engineDeadlineArmed) {
                // The asset-unpack phase and the Python engine phase have
                // different deadlines.  Python publishes "starting" before
                // its imports and bridge setup, so arm the engine deadline
                // only after that phase is known to have begun.
                engineDeadlineArmed = true;
                startupDeadline = SystemClock.elapsedRealtime()
                        + TimeUnit.SECONDS.toMillis(ENGINE_READY_TIMEOUT_SECONDS)
                        + ENGINE_STARTUP_MARGIN_MS;
            }
            if ("error".equals(state)) {
                showStartupError(
                        status.optString("message", ""),
                        status.optString("error_type", "")
                );
                return;
            }
        }
        if (SystemClock.elapsedRealtime() >= startupDeadline) {
            long timeoutSeconds = engineDeadlineArmed
                    ? TimeUnit.MILLISECONDS.toSeconds(
                            TimeUnit.SECONDS.toMillis(ENGINE_READY_TIMEOUT_SECONDS)
                                    + ENGINE_STARTUP_MARGIN_MS
                    )
                    : TimeUnit.MILLISECONDS.toSeconds(ASSET_STARTUP_WATCHDOG_MS);
            showStartupError(
                    "The VyDrill engine did not finish starting within "
                            + timeoutSeconds + " seconds.",
                    "StartupTimeout"
            );
            return;
        }
        startupHandler.postDelayed(startupStatusWatcher, STARTUP_STATUS_POLL_MS);
    }

    /** Show a retryable error instead of leaving the user on a blank WebView. */
    private void showStartupError(String message, String errorType) {
        if (startupDialogShown || isFinishing()) {
            return;
        }
        startupDialogShown = true;
        if (startupHandler != null) {
            startupHandler.removeCallbacks(startupStatusWatcher);
        }
        String detail = message == null ? "" : message.trim();
        if (detail.length() == 0 && errorType != null && errorType.length() > 0) {
            detail = "The engine reported " + errorType + ".";
        }
        if (detail.length() == 0) {
            detail = "The VyDrill engine could not be started.";
        }
        String console = consoleReport();
        if (console.length() > 0) {
            detail = detail + "\n\n" + console;
        }
        new AlertDialog.Builder(this)
                .setTitle("VyDrill could not start")
                .setMessage(detail)
                .setCancelable(false)
                .setPositiveButton("Exit", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        finishAffinity();
                        android.os.Process.killProcess(android.os.Process.myPid());
                    }
                })
                .setNegativeButton("Retry", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        retryStartup();
                    }
                })
                .show();
    }

    /**
     * Restart the whole application process after a failed engine start.
     *
     * <p>CPython cannot be initialized a second time inside one Android
     * process.  A new Activity in the failed process would therefore reuse
     * the broken interpreter rather than retry it.  The system AlarmManager
     * receives a PendingIntent before this process is killed; Android then
     * starts VyDrill in a fresh process after the alarm fires.</p>
     */
    private void retryStartup() {
        try {
            Intent restart = new Intent(this, getClass());
            restart.setAction("com.vydrill.mobile.action.RESTART");
            restart.addFlags(
                    Intent.FLAG_ACTIVITY_NEW_TASK
                            | Intent.FLAG_ACTIVITY_CLEAR_TASK
            );
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) {
                flags |= PendingIntent.FLAG_IMMUTABLE;
            }
            PendingIntent pendingIntent = PendingIntent.getActivity(
                    this,
                    REQUEST_RESTART,
                    restart,
                    flags
            );
            AlarmManager alarms = (AlarmManager) getSystemService(ALARM_SERVICE);
            if (alarms == null) {
                throw new IllegalStateException("Android did not provide an alarm service.");
            }
            alarms.set(
                    AlarmManager.ELAPSED_REALTIME,
                    SystemClock.elapsedRealtime() + 500L,
                    pendingIntent
            );
            Toast.makeText(this, "Restarting VyDrill…", Toast.LENGTH_SHORT).show();
            finishAffinity();
            android.os.Process.killProcess(android.os.Process.myPid());
        } catch (Exception exc) {
            Log.e(TAG, "Could not retry the VyDrill startup.", exc);
            showStartupError(
                    "VyDrill could not schedule a clean restart: "
                            + String.valueOf(exc.getMessage()),
                    "RestartFailed"
            );
        }
    }

    /**
     * Load VyDrill's bundled crypto library before python-for-android loads
     * the SSL library.
     *
     * <p>Android API 21 and 22 predate linker namespaces and contain private
     * {@code libcrypto.so}/{@code libssl.so} implementations.  The bundled
     * OpenSSL libraries use unique names, and loading crypto first guarantees
     * that the SSL library resolves that exact build on every supported
     * Android release.</p>
     *
     * <p>After p4a has loaded CPython, the Android compatibility loader
     * preloads packaged Python extensions on API 21/22, where the platform
     * otherwise places data-directory modules in an incompatible linker
     * namespace.</p>
     */
    @Override
    public void loadLibraries() {
        System.loadLibrary("crypto.vydrill");
        super.loadLibraries();
        PythonExtensionLoader.prepare(this, new File(getAppRoot()));
    }

    /**
     * Supply the Android-owned paths and native endpoint before p4a creates
     * the Python thread.  The base class calls this method after native
     * libraries have loaded and immediately before it starts Python.
     */
    @Override
    public String getEntryPoint(String searchDir) {
        File filesDir = getFilesDir();
        File dataRoot = new File(filesDir, "vydrill");
        File externalRoot = getExternalFilesDir(null);
        File downloadRoot = new File(
                externalRoot != null ? externalRoot : dataRoot,
                externalRoot != null ? "VyDrill/downloads" : "downloads"
        );
        File nativeConfig = new File(filesDir, "vydrill_native.json");
        startupStatusFile = new File(filesDir, STARTUP_STATUS_FILE);
        deleteStartupStatus();
        ensureDirectory(dataRoot);
        ensureDirectory(downloadRoot);

        NativeControlServer server = NativeControlServer.getInstance(getApplicationContext());
        PythonActivity.nativeSetenv("HOME", filesDir.getAbsolutePath());
        PythonActivity.nativeSetenv("VYDRILL_DATA_ROOT", dataRoot.getAbsolutePath());
        PythonActivity.nativeSetenv("VYDRILL_CONFIG_ROOT", dataRoot.getAbsolutePath());
        PythonActivity.nativeSetenv("VYDRILL_DOWNLOAD_DIR", downloadRoot.getAbsolutePath());
        PythonActivity.nativeSetenv("VYDRILL_NATIVE_CONFIG", nativeConfig.getAbsolutePath());
        PythonActivity.nativeSetenv(STARTUP_STATUS_ENV, startupStatusFile.getAbsolutePath());
        PythonActivity.nativeSetenv(
                READY_TIMEOUT_ENV,
                Long.toString(ENGINE_READY_TIMEOUT_SECONDS)
        );
        PythonActivity.nativeSetenv("VYDRILL_NATIVE_URL", server.getUrl());
        PythonActivity.nativeSetenv("VYDRILL_NATIVE_TOKEN", server.getToken());
        PythonActivity.nativeSetenv("VYDRILL_PORTABLE", "0");
        PythonActivity.nativeSetenv(BRIDGE_TOKEN_ENV, bridgeToken);
        PythonActivity.nativeSetenv(ANDROID_SDK_INT_ENV, Integer.toString(Build.VERSION.SDK_INT));
        PythonActivity.nativeSetenv(YOUTUBE_ONLY_ENV, youtubeOnlyBuild() ? "1" : "0");
        configureNativeTools();
        return super.getEntryPoint(searchDir);
    }

    /**
     * Whether this application serves YouTube and nothing else.
     *
     * <p>The YouTube player is a separate application built from the same
     * sources.  Its manifest carries one entry that marks it, so the engine
     * can refuse every other source instead of quietly opening it.</p>
     */
    private boolean youtubeOnlyBuild() {
        try {
            PackageManager manager = getPackageManager();
            if (manager == null) {
                return false;
            }
            android.content.pm.ApplicationInfo info = manager.getApplicationInfo(
                    getPackageName(), PackageManager.GET_META_DATA);
            if (info == null || info.metaData == null) {
                return false;
            }
            Object value = info.metaData.get(YOUTUBE_ONLY_META_DATA);
            return value != null && "true".equalsIgnoreCase(String.valueOf(value));
        } catch (Exception exc) {
            Log.w(TAG, "Could not read the YouTube-only marker: " + exc);
            return false;
        }
    }

    /** Return the activity currently visible to the native control server. */
    static VyDrillActivity getCurrentActivity() {
        return currentActivity;
    }

    /** Record that the playback service has just gone away. */
    static void notePlaybackServiceStopped() {
        playbackServiceStoppedAt = SystemClock.elapsedRealtime();
    }

    /** Whether the playback service is running or has only just stopped. */
    static boolean isPlaybackProtected() {
        if (VyDrillService.isRunning()) {
            return true;
        }
        long stoppedAt = playbackServiceStoppedAt;
        return stoppedAt > 0L
                && SystemClock.elapsedRealtime() - stoppedAt < PLAYBACK_GRACE_MS;
    }

    /**
     * Whether Android currently permits this process to start a service.
     *
     * <p>Android 12 and newer refuse a foreground-service start from an
     * ineligible background state.  A new playback or download service must
     * therefore begin while the visible Activity owns the user's action.  An
     * already-running foreground service may still receive state updates
     * after the Activity has gone away.</p>
     */
    boolean isForegroundServiceStartEligible() {
        return resumed && !isFinishing() && !isDestroyed();
    }

    /** Open Android's document picker and wait for the user's selection. */
    String pickFileBlocking(String kind, String title) throws Exception {
        PendingResult result = new PendingResult();
        synchronized (pickerLock) {
            if (pendingPicker != null) {
                throw new IllegalStateException("Another document picker is already open.");
            }
            pendingPicker = result;
        }
        try {
            final Intent intent = buildFilePickerIntent(kind, title);
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        startActivityForResult(intent, REQUEST_OPEN_FILE);
                    } catch (Exception exc) {
                        synchronized (pickerLock) {
                            if (pendingPicker == result) {
                                result.error = String.valueOf(exc.getMessage());
                                pendingPicker = null;
                            }
                        }
                        result.latch.countDown();
                    }
                }
            });
            if (!result.latch.await(PICKER_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                throw new IllegalStateException("The document picker timed out.");
            }
            if (result.error != null) {
                throw new IllegalStateException(result.error);
            }
            return result.value;
        } finally {
            synchronized (pickerLock) {
                if (pendingPicker == result) {
                    pendingPicker = null;
                }
            }
        }
    }

    /** Open Android's folder picker and wait for the user's selection. */
    String pickDirectoryBlocking(String title) throws Exception {
        PendingResult result = new PendingResult();
        synchronized (pickerLock) {
            if (pendingPicker != null) {
                throw new IllegalStateException("Another document picker is already open.");
            }
            pendingPicker = result;
        }
        try {
            final Intent intent = buildDirectoryPickerIntent(title);
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        startActivityForResult(intent, REQUEST_OPEN_DIRECTORY);
                    } catch (Exception exc) {
                        synchronized (pickerLock) {
                            if (pendingPicker == result) {
                                result.error = String.valueOf(exc.getMessage());
                                pendingPicker = null;
                            }
                        }
                        result.latch.countDown();
                    }
                }
            });
            if (!result.latch.await(PICKER_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                throw new IllegalStateException("The folder picker timed out.");
            }
            if (result.error != null) {
                throw new IllegalStateException(result.error);
            }
            return result.value;
        } finally {
            synchronized (pickerLock) {
                if (pendingPicker == result) {
                    pendingPicker = null;
                }
            }
        }
    }

    /** Ask for legacy write permission and wait for the user's answer. */
    void requestLegacyStoragePermissionBlocking() throws Exception {
        if (Build.VERSION.SDK_INT >= 29) {
            return;
        }
        if (Build.VERSION.SDK_INT < 23
                || checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            return;
        }
        final PendingResult result = new PendingResult();
        synchronized (pickerLock) {
            if (pendingPicker != null) {
                throw new IllegalStateException("Another Android request is already open.");
            }
            pendingPicker = result;
        }
        try {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        requestPermissions(
                                new String[]{android.Manifest.permission.WRITE_EXTERNAL_STORAGE},
                                REQUEST_STORAGE_PERMISSION
                        );
                    } catch (Exception exc) {
                        result.error = String.valueOf(exc.getMessage());
                        result.latch.countDown();
                    }
                }
            });
            if (!result.latch.await(120L, TimeUnit.SECONDS)) {
                throw new IllegalStateException("The storage permission request timed out.");
            }
            if (Build.VERSION.SDK_INT >= 23
                    && checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                throw new SecurityException(
                        "Storage permission was not granted; the file could not be exported."
                );
            }
            return;
        } finally {
            synchronized (pickerLock) {
                if (pendingPicker == result) {
                    pendingPicker = null;
                }
            }
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent intent) {
        if (requestCode == REQUEST_OPEN_FILE || requestCode == REQUEST_OPEN_DIRECTORY) {
            PendingResult result;
            synchronized (pickerLock) {
                result = pendingPicker;
                pendingPicker = null;
            }
            if (result != null) {
                if (resultCode == Activity.RESULT_OK && intent != null && intent.getData() != null) {
                    result.value = intent.getData().toString();
                }
                result.latch.countDown();
            }
        } else if (requestCode == REQUEST_STORAGE_PERMISSION) {
            PendingResult result;
            synchronized (pickerLock) {
                result = pendingPicker;
                pendingPicker = null;
            }
            if (result != null) {
                result.latch.countDown();
            }
        }
        super.onActivityResult(requestCode, resultCode, intent);
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode,
            String[] permissions,
            int[] grantResults
    ) {
        if (requestCode == REQUEST_STORAGE_PERMISSION) {
            PendingResult result;
            synchronized (pickerLock) {
                result = pendingPicker;
                pendingPicker = null;
            }
            if (result != null) {
                result.latch.countDown();
            }
        } else if (requestCode == REQUEST_NOTIFICATION_PERMISSION) {
            notificationPermissionPending = false;
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        updateBackCallbackState();
        showNotificationPermissionIfPossible();
        requestFirstRunPermissionsIfPossible();
    }

    @Override
    protected void onPause() {
        resumed = false;
        super.onPause();
    }

    /**
     * Ask Android for notification permission when playback begins.
     *
     * Android 13 and newer require this permission for the foreground
     * playback notification to appear in the notification drawer.  The
     * playback service is started whether or not the user grants it: a
     * denied notification must not stop the media itself.
     */
    void requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT < 33
                || checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED) {
            return;
        }
        notificationPermissionPending = true;
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                showNotificationPermissionIfPossible();
            }
        });
    }

    /** Show Android's notification-permission dialog when it is safe to do so. */
    private void showNotificationPermissionIfPossible() {
        if (!notificationPermissionPending
                || notificationPermissionRequested
                || !resumed
                || isFinishing()) {
            return;
        }
        notificationPermissionRequested = true;
        try {
            requestPermissions(
                    new String[]{android.Manifest.permission.POST_NOTIFICATIONS},
                    REQUEST_NOTIFICATION_PERMISSION
            );
        } catch (Exception exc) {
            notificationPermissionPending = false;
            Log.w(TAG, "Could not request notification permission.", exc);
        }
    }

    /** Keep one WebView console message for the failure report. */
    private void recordConsoleMessage(String message) {
        if (message == null || message.length() == 0) {
            return;
        }
        synchronized (consoleLock) {
            if (consoleMessages.size() >= CONSOLE_MESSAGE_LIMIT) {
                consoleMessages.pollFirst();
            }
            consoleMessages.addLast(
                    message.length() > CONSOLE_MESSAGE_LENGTH
                            ? message.substring(0, CONSOLE_MESSAGE_LENGTH)
                            : message
            );
        }
    }

    /** Render the kept console messages, or an empty string when there are none. */
    private String consoleReport() {
        synchronized (consoleLock) {
            if (consoleMessages.isEmpty()) {
                return "";
            }
            StringBuilder builder = new StringBuilder();
            for (String message : consoleMessages) {
                if (builder.length() > 0) {
                    builder.append("\n");
                }
                builder.append("• ").append(message);
            }
            return builder.toString();
        }
    }

    /**
     * Show the HTML5 fullscreen view Android's WebView has handed over.
     *
     * <p>When the interface's browser-API fallback calls requestFullscreen(),
     * a WebView moves the fullscreen content into a view it passes here
     * instead of drawing it itself. Without this handler that view is never
     * shown and fullscreen appears to do nothing. The custom view is added
     * over everything in the window, the system bars are hidden through the
     * same path the native fullscreen command uses, and the page is told the
     * real state so its own layout follows.</p>
     */
    private void enterHtml5Fullscreen(View view, WebChromeClient.CustomViewCallback callback) {
        if (html5FullscreenView != null) {
            callback.onCustomViewHidden();
            return;
        }
        html5FullscreenView = view;
        html5FullscreenCallback = callback;
        FrameLayout container = new FrameLayout(this);
        container.setBackgroundColor(Color.BLACK);
        container.addView(view, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        html5FullscreenContainer = container;
        // The decor view of a normal application window is a FrameLayout, so
        // the fullscreen container can be added over everything else.
        ((ViewGroup) getWindow().getDecorView()).addView(
                container,
                new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                )
        );
        setNativeFullscreenOnUiThread(true);
    }

    /** Remove the HTML5 fullscreen view and restore the application window. */
    private void exitHtml5Fullscreen() {
        if (html5FullscreenContainer == null && html5FullscreenView == null) {
            return;
        }
        FrameLayout container = html5FullscreenContainer;
        View view = html5FullscreenView;
        html5FullscreenContainer = null;
        html5FullscreenView = null;
        if (container != null && container.getParent() instanceof ViewGroup) {
            ((ViewGroup) container.getParent()).removeView(container);
        }
        if (view != null && view.getParent() instanceof ViewGroup) {
            ((ViewGroup) view.getParent()).removeView(view);
        }
        WebChromeClient.CustomViewCallback callback = html5FullscreenCallback;
        html5FullscreenCallback = null;
        if (callback != null) {
            callback.onCustomViewHidden();
        }
        setNativeFullscreenOnUiThread(false);
    }

    /**
     * Verify once that the interface really rendered after the engine
     * reported itself ready.
     *
     * <p>A bridge that serves a page whose script has failed leaves the user
     * on a white screen with no visible reason: the engine is healthy, so no
     * startup dialog ever appears. A short while after the ready state the
     * rendered root is checked, and a page that produced nothing turns the
     * captured WebView console messages into a visible, retryable report
     * instead of a silent blank screen.</p>
     */
    private void scheduleBlankPageCheck() {
        if (blankPageCheckScheduled) {
            return;
        }
        blankPageCheckScheduled = true;
        mainHandler.postDelayed(new Runnable() {
            @Override
            public void run() {
                checkBlankPage();
            }
        }, BLANK_PAGE_CHECK_DELAY_MS);
    }

    /** Inspect the rendered interface once and report a blank page. */
    private void checkBlankPage() {
        WebView webView = mWebView;
        if (webView == null || isFinishing() || isDestroyed() || startupDialogShown) {
            return;
        }
        String url = webView.getUrl();
        if (url == null || !url.contains("127.0.0.1")) {
            // The p4a loader page is still in place; its own watchdog covers
            // a bridge that never came up.
            return;
        }
        webView.evaluateJavascript(
                "(function(){var root=document.getElementById('root');"
                        + "return (root&&root.childElementCount>0)?'rendered':'blank';})()",
                new android.webkit.ValueCallback<String>() {
                    @Override
                    public void onReceiveValue(String value) {
                        if (value != null && value.contains("blank") && !startupDialogShown) {
                            showStartupError(
                                    "The interface did not render. The web view reported:",
                                    "BlankInterface"
                            );
                        }
                    }
                }
        );
    }

    /**
     * Ask for the permissions the first launch can predict, once.
     *
     * <p>The interface asks for nothing while the user only browses and
     * streams. Android 13 keeps every notification — including the media
     * notification behind background playback — behind a runtime prompt, and
     * releases before Android 10 need the legacy storage grant before the
     * first export can write to the public Downloads folder. Asking once,
     * while the application is visible, avoids both a silent missing
     * notification and a prompt in the middle of a transfer.</p>
     */
    private void requestFirstRunPermissionsIfPossible() {
        if (isFinishing() || !resumed) {
            return;
        }
        SharedPreferences preferences = getSharedPreferences("vydrill", MODE_PRIVATE);
        if (preferences.getBoolean(FIRST_RUN_PERMISSIONS_KEY, false)) {
            return;
        }
        preferences.edit().putBoolean(FIRST_RUN_PERMISSIONS_KEY, true).apply();

        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED) {
                notificationPermissionPending = true;
                notificationPermissionRequested = false;
                showNotificationPermissionIfPossible();
            }
            return;
        }
        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                != PackageManager.PERMISSION_GRANTED) {
            // The same mutex serializes this with the export-time request, so
            // an early export can never put a second dialog in front of it.
            synchronized (pickerLock) {
                if (pendingPicker != null) {
                    return;
                }
                pendingPicker = new PendingResult();
            }
            requestPermissions(
                    new String[]{android.Manifest.permission.WRITE_EXTERNAL_STORAGE},
                    REQUEST_STORAGE_PERMISSION
            );
        }
    }

    /**
     * Enter or leave Android's native fullscreen mode.
     *
     * The native endpoint calls this from its request thread.  The actual
     * window and WebView changes are made on Android's UI thread, and the
     * caller waits until they have been applied.
     */
    void setNativeFullscreenBlocking(boolean active) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            setNativeFullscreenOnUiThread(active);
            return;
        }
        final CountDownLatch completed = new CountDownLatch(1);
        final Exception[] failure = {null};
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                try {
                    setNativeFullscreenOnUiThread(active);
                } catch (Exception exc) {
                    failure[0] = exc;
                } finally {
                    completed.countDown();
                }
            }
        });
        if (!completed.await(5L, TimeUnit.SECONDS)) {
            throw new IllegalStateException("Android did not apply fullscreen in time.");
        }
        if (failure[0] != null) {
            throw failure[0];
        }
    }

    /** Whether the native fullscreen mode is active. */
    boolean isNativeFullscreen() {
        return nativeFullscreen;
    }

    /** Apply the native fullscreen state on Android's UI thread. */
    private void setNativeFullscreenOnUiThread(boolean active) {
        nativeFullscreen = active;
        updateBackCallbackState();
        Window window = getWindow();
        View decor = window.getDecorView();
        if (active) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            // Fullscreen is a deliberate landscape experience: whether or
            // not the system's auto-rotate switch is on, the film fills the
            // wide axis of the screen while it lasts, and the ordinary
            // rotation behaviour returns when it ends.
            setRequestedOrientation(
                    android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            );
            if (Build.VERSION.SDK_INT >= 30) {
                android.view.WindowInsetsController controller = window.getInsetsController();
                if (controller != null) {
                    controller.hide(WindowInsets.Type.systemBars());
                    controller.setSystemBarsBehavior(
                            android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                    );
                }
            } else {
                decor.setSystemUiVisibility(
                        View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                );
            }
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            // The wide screen was fullscreen's own doing; the system's
            // rotation behaviour belongs to the user again.
            setRequestedOrientation(
                    android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
            );
            if (Build.VERSION.SDK_INT >= 30) {
                android.view.WindowInsetsController controller = window.getInsetsController();
                if (controller != null) {
                    controller.show(WindowInsets.Type.systemBars());
                }
            } else {
                decor.setSystemUiVisibility(
                        View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_VISIBLE
                );
            }
            if (safeAreaRoot != null) {
                safeAreaRoot.requestApplyInsets();
            } else if (mWebView != null) {
                mWebView.requestApplyInsets();
            }
        }
        applySafeArea();
        dispatchNativeFullscreen(active);
    }

    /** Tell the interface that Android's real fullscreen state changed. */
    private void dispatchNativeFullscreen(boolean active) {
        dispatchNativeBooleanState(
                "vydrill:native-fullscreen",
                "__vydrillNativeFullscreen",
                active
        );
    }

    /** Whether Android can put the activity in Picture-in-Picture mode. */
    boolean supportsNativePictureInPicture() {
        if (Build.VERSION.SDK_INT < 24) {
            return false;
        }
        return getPackageManager().hasSystemFeature(
                PackageManager.FEATURE_PICTURE_IN_PICTURE
        );
    }

    /** Whether the activity is currently in Android's PiP window. */
    boolean isNativePictureInPicture() {
        return nativePictureInPicture;
    }

    /**
     * Enter or leave Android's activity-level Picture-in-Picture mode.
     *
     * <p>Android 8 and newer expose the modern parameters API.  Android 7
     * introduced the mode itself and accepts the no-argument call.  The
     * method is executed on the UI thread because the native endpoint calls
     * it from its own request thread.</p>
     */
    void setNativePictureInPictureBlocking(boolean active) throws Exception {
        if (!supportsNativePictureInPicture()) {
            throw new IllegalStateException(
                    "This Android version does not support Picture-in-Picture."
            );
        }
        if (Looper.myLooper() == Looper.getMainLooper()) {
            setNativePictureInPictureOnUiThread(active);
            return;
        }
        final CountDownLatch completed = new CountDownLatch(1);
        final Exception[] failure = {null};
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                try {
                    setNativePictureInPictureOnUiThread(active);
                } catch (Exception exc) {
                    failure[0] = exc;
                } finally {
                    completed.countDown();
                }
            }
        });
        if (!completed.await(5L, TimeUnit.SECONDS)) {
            throw new IllegalStateException("Android did not apply Picture-in-Picture in time.");
        }
        if (failure[0] != null) {
            throw failure[0];
        }
        awaitNativePictureInPictureState(active, 5L);
    }

    /** Wait until Android reports the requested Picture-in-Picture state. */
    private void awaitNativePictureInPictureState(
            boolean expected,
            long timeoutSeconds
    ) throws Exception {
        long deadline = SystemClock.elapsedRealtime()
                + TimeUnit.SECONDS.toMillis(timeoutSeconds);
        synchronized (nativePictureInPictureLock) {
            while (nativePictureInPicture != expected) {
                long remaining = deadline - SystemClock.elapsedRealtime();
                if (remaining <= 0L) {
                    throw new IllegalStateException(
                            "Android did not enter or leave Picture-in-Picture in time."
                    );
                }
                try {
                    nativePictureInPictureLock.wait(remaining);
                } catch (InterruptedException exc) {
                    Thread.currentThread().interrupt();
                    throw exc;
                }
            }
        }
    }

    /** Apply Android's activity-level Picture-in-Picture state. */
    @SuppressWarnings("deprecation")
    private void setNativePictureInPictureOnUiThread(boolean active) {
        if (!supportsNativePictureInPicture()) {
            return;
        }
        if (active) {
            if (nativePictureInPicture) {
                return;
            }
            if (Build.VERSION.SDK_INT >= 26) {
                android.app.PictureInPictureParams params =
                        new android.app.PictureInPictureParams.Builder()
                                .setAspectRatio(new android.util.Rational(16, 9))
                                .build();
                // The parameters must be installed before the transition so
                // Android can size the first PiP window correctly.
                setPictureInPictureParams(params);
                if (!enterPictureInPictureMode(params)) {
                    throw new IllegalStateException(
                            "Android refused to enter Picture-in-Picture."
                    );
                }
            } else {
                enterPictureInPictureMode();
            }
            return;
        }

        if (Build.VERSION.SDK_INT >= 24 && isInPictureInPictureMode()) {
            // Android has no public "leave PiP" call.  Bringing this task to
            // the front is the supported way to restore the full activity.
            Intent restore = new Intent(this, getClass());
            restore.addFlags(
                    Intent.FLAG_ACTIVITY_REORDER_TO_FRONT
                            | Intent.FLAG_ACTIVITY_SINGLE_TOP
            );
            startActivity(restore);
        }
    }

    /** Tell the interface that Android's real Picture-in-Picture state changed. */
    private void dispatchNativePictureInPicture(boolean active) {
        dispatchNativeBooleanState(
                "vydrill:native-picture-in-picture",
                "__vydrillNativePictureInPicture",
                active
        );
    }

    /** Publish one native boolean state to the web page. */
    private void dispatchNativeBooleanState(
            final String eventName,
            final String propertyName,
            final boolean active
    ) {
        if (mWebView == null) {
            return;
        }
        String value = active ? "true" : "false";
        String script = "(function(){var active=" + value + ";"
                + "window['" + propertyName + "']=active;"
                + "var event;try{event=new CustomEvent('" + eventName + "',"
                + "{detail:{active:active}});}catch(error){event=document.createEvent('CustomEvent');"
                + "event.initCustomEvent('" + eventName + "',false,false,{active:active});}"
                + "window.dispatchEvent(event);})();";
        mWebView.evaluateJavascript(script, null);
    }

    /**
     * Carry a media command from Android's notification to the WebView.
     *
     * <p>The WebView owns the actual media element.  The service therefore
     * asks the retained WebView to play or pause that element instead of
     * trying to control a second, invisible player.</p>
     */
    static void dispatchMediaCommand(final String command) {
        final WebView webView = mediaWebView;
        if (webView == null
                || (!"play".equals(command) && !"pause".equals(command))) {
            return;
        }
        // The Activity may already have been destroyed while the playback
        // service is keeping the process alive.  The application main looper
        // and the retained WebView still provide a safe way to run the
        // command on the UI thread.
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            @Override
            public void run() {
                // Music-only playback uses an <audio> element, so the
                // selector has to reach it as well as <video>.
                String script = "(function(){var media=document.querySelector('video,audio');"
                        + "if(!media){return;}"
                        + "if('" + command + "'==='play'){"
                        + "var started=media.play();if(started&&started.catch){started.catch(function(){});}"
                        + "}else if('" + command + "'==='pause'){media.pause();}"
                        + "var event;try{event=new CustomEvent('vydrill:media-command',"
                        + "{detail:{command:'" + command + "'}});}catch(error){"
                        + "event=document.createEvent('CustomEvent');"
                        + "event.initCustomEvent('vydrill:media-command',false,false,"
                        + "{command:'" + command + "'});}"
                        + "window.dispatchEvent(event);})();";
                webView.evaluateJavascript(script, null);
            }
        });
    }

    /**
     * Apply VyDrill's Back policy on every Android release.
     *
     * <p>Android 13 and newer dispatch predictive Back through
     * {@code OnBackInvokedCallback}.  That callback is registered only while
     * native fullscreen or WebView history needs interception.  At the root
     * page Android therefore keeps its normal Back behaviour instead of
     * trapping the user inside the application.  Older releases retain the
     * double-tap root-Back path.</p>
     */
    private void handleBackRequested() {
        if (html5FullscreenView != null) {
            // The HTML5 fullscreen contract gives Back to the fullscreen
            // content first; leaving it restores both the view and the bars.
            exitHtml5Fullscreen();
            return;
        }
        if (nativeFullscreen) {
            setNativeFullscreenOnUiThread(false);
            return;
        }
        if (webViewHistoryNeedsBack()) {
            mWebView.goBack();
            return;
        }
        updateBackCallbackState();
    }

    /** Whether the WebView has a page that Back should return to. */
    private boolean webViewHistoryNeedsBack() {
        if (mWebView == null) {
            return false;
        }
        android.webkit.WebBackForwardList history = mWebView.copyBackForwardList();
        // The generated bootstrap first loads its local loader page and then
        // the bridge.  One earlier entry therefore belongs to startup rather
        // than to a user-visible application route.
        return history.getCurrentIndex() > 1;
    }

    /** Whether Back must be intercepted instead of using Android's root path. */
    private boolean shouldInterceptBack() {
        return nativeFullscreen || webViewHistoryNeedsBack();
    }

    /**
     * Register or remove the API 33 callback according to the current state.
     *
     * <p>Keeping the callback unregistered at the root page lets Android's
     * own Back dispatcher finish the Activity normally.  Fullscreen and real
     * WebView history are the only states in which VyDrill must consume the
     * gesture itself.</p>
     */
    private void updateBackCallbackState() {
        if (Build.VERSION.SDK_INT < 33) {
            return;
        }
        if (shouldInterceptBack()) {
            if (backInvokedCallback == null) {
                backInvokedCallback = Api33BackNavigation.register(
                        this,
                        new Runnable() {
                            @Override
                            public void run() {
                                handleBackRequested();
                            }
                        }
                );
            }
            return;
        }
        if (backInvokedCallback != null) {
            Api33BackNavigation.unregister(this, backInvokedCallback);
            backInvokedCallback = null;
        }
    }

    /** Receive history changes from the generated python-for-android WebView. */
    @Override
    protected void onWebViewHistoryChanged() {
        super.onWebViewHistoryChanged();
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                updateBackCallbackState();
            }
        });
    }

    /** Keep the legacy root-Back path on Android releases before API 33. */
    private void handleLegacyRootBackRequested() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastBackClick > 2000L) {
            lastBackClick = now;
            Toast.makeText(this, "Tap again to close VyDrill", Toast.LENGTH_LONG).show();
            return;
        }
        lastBackClick = now;
        finishAffinity();
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK
                && event.getAction() == KeyEvent.ACTION_DOWN
                && Build.VERSION.SDK_INT < 33) {
            if (shouldInterceptBack()) {
                handleBackRequested();
            } else {
                handleLegacyRootBackRequested();
            }
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    /** Keep the legacy key-up path from dispatching the same Back twice. */
    @Override
    public boolean onKeyUp(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK
                && event.getAction() == KeyEvent.ACTION_UP
                && Build.VERSION.SDK_INT < 33) {
            return true;
        }
        return super.onKeyUp(keyCode, event);
    }

    /** Compatibility entry point for Android releases before predictive Back. */
    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (shouldInterceptBack()) {
            handleBackRequested();
            return;
        }
        if (Build.VERSION.SDK_INT < 33) {
            handleLegacyRootBackRequested();
            return;
        }
        super.onBackPressed();
    }

    /** API-33-only registration kept in a separate class for old WebViews. */
    private static final class Api33BackNavigation {
        static Object register(Activity activity, Runnable action) {
            android.window.OnBackInvokedCallback callback =
                    new android.window.OnBackInvokedCallback() {
                        @Override
                        public void onBackInvoked() {
                            action.run();
                        }
                    };
            activity.getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                    callback
            );
            return callback;
        }

        static void unregister(Activity activity, Object callback) {
            if (callback instanceof android.window.OnBackInvokedCallback) {
                activity.getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(
                        (android.window.OnBackInvokedCallback) callback
                );
            }
        }
    }

    @Override
    public void onDestroy() {
        if (startupHandler != null) {
            startupHandler.removeCallbacks(startupStatusWatcher);
        }
        mainHandler.removeCallbacks(webViewConfigurationWatcher);
        mainHandler.removeCallbacksAndMessages(null);
        if (Build.VERSION.SDK_INT >= 33 && backInvokedCallback != null) {
            Api33BackNavigation.unregister(this, backInvokedCallback);
            backInvokedCallback = null;
        }
        if (currentActivity == this) {
            currentActivity = null;
        }
        // The retained media WebView is deliberately not cleared here.  The
        // playback service may outlive this Activity, and its notification
        // controls must still be able to pause or resume the media element.
        // The patched p4a base implementation performs normal Activity
        // cleanup without killing the shared Python process.
        super.onDestroy();
    }

    private Intent buildFilePickerIntent(String kind, String title) {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        if ("video".equals(kind)) {
            intent.setType("video/*");
        } else if ("audio".equals(kind)) {
            intent.setType("audio/*");
        } else {
            intent.setType("*/*");
        }
        if (title != null && title.length() > 0) {
            intent.putExtra(Intent.EXTRA_TITLE, title);
        }
        return intent;
    }

    private Intent buildDirectoryPickerIntent(String title) {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        intent.addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        if (title != null && title.length() > 0) {
            intent.putExtra(Intent.EXTRA_TITLE, title);
        }
        return intent;
    }

    /**
     * Export the native tools packaged in the APK to the embedded Python
     * process.
     *
     * <p>python-for-android installs FFmpeg, FFprobe and QuickJS as
     * ABI-specific shared libraries with executable entry points.  Their
     * names ({@code libffmpegbin.so}, {@code libffprobebin.so} and
     * {@code libquickjsbin.so}) do not appear on {@code PATH}, and their
     * shared dependencies are resolved from the same native-library
     * directory.  Exporting the exact paths and that directory lets both
     * the engine and yt-dlp invoke the packaged tools on every Android
     * release.</p>
     */
    private void configureNativeTools() {
        File nativeDirectory = new File(getApplicationInfo().nativeLibraryDir);
        String nativePath = nativeDirectory.getAbsolutePath();

        PythonActivity.nativeSetenv(NATIVE_LIBRARY_DIR_ENV, nativePath);
        PythonActivity.nativeSetenv(
                FFMPEG_PATH_ENV,
                new File(nativeDirectory, "libffmpegbin.so").getAbsolutePath()
        );
        PythonActivity.nativeSetenv(
                FFPROBE_PATH_ENV,
                new File(nativeDirectory, "libffprobebin.so").getAbsolutePath()
        );
        PythonActivity.nativeSetenv(
                JS_RUNTIME_PATH_ENV,
                new File(nativeDirectory, "libquickjsbin.so").getAbsolutePath()
        );

        String libraryPath = nativePath;
        String existing = System.getenv("LD_LIBRARY_PATH");
        if (existing != null && existing.length() > 0
                && !existing.contains(nativePath)) {
            libraryPath = libraryPath + ":" + existing;
        }
        PythonActivity.nativeSetenv("LD_LIBRARY_PATH", libraryPath);
    }

    static void ensureDirectory(File directory) {
        if (!directory.isDirectory() && !directory.mkdirs()) {
            Log.w(TAG, "could not create " + directory.getAbsolutePath());
        }
    }

    @Override
    public void onPictureInPictureModeChanged(boolean isInPictureInPictureMode) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode);
        synchronized (nativePictureInPictureLock) {
            nativePictureInPicture = isInPictureInPictureMode;
            nativePictureInPictureLock.notifyAll();
        }
        if (isInPictureInPictureMode && Build.VERSION.SDK_INT >= 26) {
            android.app.PictureInPictureParams params =
                    new android.app.PictureInPictureParams.Builder()
                            .setAspectRatio(new android.util.Rational(16, 9))
                            .build();
            setPictureInPictureParams(params);
        }
        applySafeArea();
        dispatchNativePictureInPicture(isInPictureInPictureMode);
    }

}
