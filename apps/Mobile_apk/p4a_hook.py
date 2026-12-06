"""python-for-android hook for the VyDrill Android application.

The hook adds the custom activity, foreground playback service and read-only
content provider after python-for-android has rendered its Gradle project and
manifest.  Keeping this logic in one small hook avoids maintaining a second,
drifting copy of the generated Android project.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

#: The Java package the checked-in sources belong to.
SOURCE_PACKAGE = "com.vydrill.mobile"

#: The environment variable that selects the package this build installs as.
PACKAGE_ENV = "VYDRILL_ANDROID_PACKAGE"

#: The environment variable that marks the YouTube-only build.
YOUTUBE_ONLY_ENV = "VYDRILL_YOUTUBE_ONLY"

#: The manifest entry that tells the Activity it serves YouTube only.
YOUTUBE_ONLY_META_DATA = "com.vydrill.youtube_only"

#: The package of the full application.
PACKAGE = SOURCE_PACKAGE
ACTIVITY = f"{PACKAGE}.VyDrillActivity"
SERVICE = f"{PACKAGE}.VyDrillService"
DOWNLOAD_SERVICE = f"{PACKAGE}.VyDrillDownloadService"
PROVIDER = f"{PACKAGE}.VyDrillFileProvider"
AUTHORITY = f"{PACKAGE}.files"

HOOK_DIR = Path(__file__).resolve().parent
JAVA_SOURCE = HOOK_DIR / "java" / "com" / "vydrill" / "mobile"

#: The values of a boolean environment variable that mean "yes".
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def target_package() -> str:
    """The application package this build installs as.

    The full application keeps its own package.  The YouTube player is a
    separate application with its own package, so both can be installed on
    the same phone without either one replacing the other.
    """
    value = os.environ.get(PACKAGE_ENV, "").strip()
    return value or SOURCE_PACKAGE


def youtube_only_build() -> bool:
    """Whether this build serves YouTube and nothing else."""
    return os.environ.get(YOUTUBE_ONLY_ENV, "").strip().lower() in TRUTHY_VALUES

PERMISSION_ELEMENTS = (
    '<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />',
    '<uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK" />',
    '<uses-permission android:name="android.permission.FOREGROUND_SERVICE_DATA_SYNC" />',
    '<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />',
    '<uses-permission android:name="android.permission.WAKE_LOCK" />',
    '<uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" android:maxSdkVersion="28" />',
)

#: Kept as one block for callers that render or inspect the hook directly.
PERMISSIONS = "\n".join(f"    {element}" for element in PERMISSION_ELEMENTS) + "\n"

_PERMISSION_NAME_RE = re.compile(r'android:name="(android\.permission\.[A-Z_]+)"')


def _permission_name(element: str) -> str:
    """Return the Android permission named by one manifest element."""
    match = _PERMISSION_NAME_RE.search(element)
    if match is None:
        raise ValueError(f"The permission element has no Android permission name: {element}")
    return match.group(1)


def _ensure_permissions(manifest: str) -> str:
    """Add every missing VyDrill permission independently.

    python-for-android can add one of these permissions on its own in a
    future release.  Treating that as proof that the whole block is already
    present would silently omit the remaining permissions, including the
    wake lock used by background playback.  Each declaration is therefore
    checked and inserted on its own.
    """
    missing = [
        element
        for element in PERMISSION_ELEMENTS
        if f'android:name="{_permission_name(element)}"' not in manifest
    ]
    if not missing:
        return manifest

    marker = "    <application"
    if marker not in manifest:
        raise RuntimeError("The generated Android manifest has no application element.")

    additions = "".join(f"    {element}\n" for element in missing)
    return manifest.replace(marker, additions + marker, 1)


def service_component(package: str) -> str:
    """The manifest entry for the foreground playback service."""
    return f"""        <service android:name="{package}.VyDrillService"
                 android:exported="false"
                 android:foregroundServiceType="mediaPlayback" />
"""


def download_service_component(package: str) -> str:
    """The manifest entry for the foreground download service."""
    return f"""        <service android:name="{package}.VyDrillDownloadService"
                 android:exported="false"
                 android:foregroundServiceType="dataSync" />
"""


def provider_component(package: str) -> str:
    """The manifest entry for the read-only file provider."""
    return f"""        <provider android:name="{package}.VyDrillFileProvider"
                  android:authorities="{package}.files"
                  android:exported="false"
                  android:grantUriPermissions="true" />
"""


def youtube_only_component() -> str:
    """The manifest entry that marks the YouTube-only build."""
    return (
        f'        <meta-data android:name="{YOUTUBE_ONLY_META_DATA}"\n'
        '                  android:value="true" />\n'
    )


# Android API 21 and 22 have private libraries with these names.  Leaving
# stale copies in a durable p4a distribution would let the platform linker
# substitute its incompatible BoringSSL implementation for VyDrill's OpenSSL.
LEGACY_OPENSSL_LIBRARIES = ("libcrypto.so", "libssl.so")
VYDRILL_OPENSSL_LIBRARIES = ("libcrypto.vydrill.so", "libssl.vydrill.so")


def before_apk_build(toolchain) -> None:
    """Remove legacy OpenSSL names and validate the unique runtime libraries."""
    dist_dir = Path(toolchain.ctx.distribution.dist_dir)
    libs_root = dist_dir / "libs"
    if not libs_root.is_dir():
        raise RuntimeError(f"The generated native library directory is missing: {libs_root}")

    abi_directories = [path for path in libs_root.iterdir() if path.is_dir()]
    if not abi_directories:
        raise RuntimeError(f"No Android ABI libraries were generated in {libs_root}.")

    selected_abis = {arch.arch for arch in toolchain.ctx.archs}
    for abi_directory in abi_directories:
        if abi_directory.name not in selected_abis:
            # The durable p4a distribution can contain libraries from an older
            # multi-ABI build.  They must not be packaged into a test APK that
            # intentionally selects only some ABIs.
            shutil.rmtree(abi_directory)
            continue

        for legacy_name in LEGACY_OPENSSL_LIBRARIES:
            legacy_path = abi_directory / legacy_name
            if legacy_path.exists() or legacy_path.is_symlink():
                legacy_path.unlink()

        for required_name in VYDRILL_OPENSSL_LIBRARIES:
            required_path = abi_directory / required_name
            if not required_path.is_file():
                raise RuntimeError(
                    f"VyDrill's unique OpenSSL library is missing: {required_path}"
                )


def _replace_required(
    source: str,
    old: str,
    new: str,
    *,
    description: str,
) -> str:
    """Apply one required source replacement or fail the Android build."""
    # Check the completed form first.  Some required replacements extend the
    # original block (for example, by adding a lifecycle hook), so the old
    # text remains a substring of an already-patched source.
    if new in source:
        return source
    if old in source:
        return source.replace(old, new, 1)
    raise RuntimeError(f"Could not patch the generated PythonActivity: {description}.")


def _patch_python_activity(dist_dir: Path) -> None:
    """Make python-for-android's WebView bootstrap process-safe.

    python-for-android normally starts one Python interpreter from its
    Activity.  Android may destroy and recreate that Activity while the
    process is kept alive by a foreground service.  Starting the interpreter
    a second time is fatal because CPython cannot be initialized twice in
    one process.

    The process-scoped Python lifecycle patch keeps python-for-android's
    unpack, WebView and native loader implementation, but separates the
    one-time interpreter start from the
    per-Activity WebView setup.  Every Activity receives a fresh WebView and
    the existing bridge is loaded into it; only the first Activity starts
    Python.
    """
    activity_path = dist_dir / "src" / "main" / "java" / "org" / "kivy" / "android" / "PythonActivity.java"
    if not activity_path.is_file():
        raise RuntimeError(f"The generated PythonActivity is missing: {activity_path}")

    source = activity_path.read_text(encoding="utf-8")
    source = _replace_required(
        source,
        "    public static PythonActivity mActivity = null;\n"
        "    public static boolean mOpenExternalLinksInBrowser = false;\n\n"
        "    /** If shared libraries (e.g. SDL or the native application) could not be loaded. */\n"
        "    public static boolean mBrokenLibraries;\n\n"
        "    protected static ViewGroup mLayout;\n"
        "    protected static WebView mWebView;\n\n"
        "    protected static Thread mPythonThread;",
        "    public static volatile PythonActivity mActivity = null;\n"
        "    public static boolean mOpenExternalLinksInBrowser = false;\n\n"
        "    /** If shared libraries (e.g. SDL or the native application) could not be loaded. */\n"
        "    public static boolean mBrokenLibraries;\n\n"
        "    /** The layout and WebView belong to one Activity instance. */\n"
        "    protected ViewGroup mLayout;\n"
        "    protected WebView mWebView;\n\n"
        "    protected static Thread mPythonThread;\n"
        "    private static final Object PYTHON_ENGINE_LOCK = new Object();\n"
        "    private static volatile boolean mPythonEngineStarted = false;\n"
        "    private static final Object ASSET_UNPACK_LOCK = new Object();\n"
        "    private static boolean mAssetsUnpacked = false;",
        description="the Activity and process state declarations are missing",
    )
    source = _replace_required(
        source,
        "    public static void initialize() {\n"
        "        // The static nature of the singleton and Android quirkyness force us to initialize\n"
        "        // everything here\n"
        "        // Otherwise, when exiting the app and returning to it, these variables *keep* their pre\n"
        "        // exit values\n"
        "        mWebView = null;\n"
        "        mLayout = null;\n"
        "        mBrokenLibraries = false;\n"
        "    }",
        "    public static void initialize() {\n"
        "        // Python initialization is process-scoped.  The WebView and\n"
        "        // layout are Activity-scoped and must not be reset here.\n"
        "        mBrokenLibraries = false;\n"
        "    }\n\n"
        "    /** Whether this process has already started its Python interpreter. */\n"
        "    protected static boolean hasPythonEngineStarted() {\n"
        "        synchronized (PYTHON_ENGINE_LOCK) {\n"
        "            return mPythonEngineStarted;\n"
        "        }\n"
        "    }",
        description="the initialize method has an unexpected shape",
    )
    source = _replace_required(
        source,
        "    /** Whether this process has already started its Python interpreter. */\n"
        "    protected static boolean hasPythonEngineStarted() {\n"
        "        synchronized (PYTHON_ENGINE_LOCK) {\n"
        "            return mPythonEngineStarted;\n"
        "        }\n"
        "    }",
        "    /** Whether this process has already started its Python interpreter. */\n"
        "    protected static boolean hasPythonEngineStarted() {\n"
        "        synchronized (PYTHON_ENGINE_LOCK) {\n"
        "            return mPythonEngineStarted;\n"
        "        }\n"
        "    }\n\n"
        "    /** Called when the WebView adds or changes a history entry. */\n"
        "    protected void onWebViewHistoryChanged() {\n"
        "    }",
        description="the WebView history hook is missing",
    )
    source = _replace_required(
        source,
        "        @Override\n"
        "        protected String doInBackground(String... params) {\n"
        "            File app_root_file = new File(params[0]);\n"
        "            Log.v(TAG, \"Ready to unpack\");\n"
        "            PythonUtil.unpackAsset(mActivity, \"private\", app_root_file, true);\n"
        "            PythonUtil.unpackPyBundle(\n"
        "                    mActivity,\n"
        "                    getApplicationInfo().nativeLibraryDir + \"/\" + \"libpybundle\",\n"
        "                    app_root_file,\n"
        "                    false);\n"
        "            return null;\n"
        "        }",
        "        @Override\n"
        "        protected String doInBackground(String... params) {\n"
        "            File app_root_file = new File(params[0]);\n"
        "            Log.v(TAG, \"Ready to unpack\");\n"
        "            synchronized (ASSET_UNPACK_LOCK) {\n"
        "                if (!mAssetsUnpacked) {\n"
        "                    PythonUtil.unpackAsset(\n"
        "                            PythonActivity.this,\n"
        "                            \"private\",\n"
        "                            app_root_file,\n"
        "                            true\n"
        "                    );\n"
        "                    PythonUtil.unpackPyBundle(\n"
        "                            PythonActivity.this,\n"
        "                            getApplicationInfo().nativeLibraryDir + \"/\" + \"libpybundle\",\n"
        "                            app_root_file,\n"
        "                            false\n"
        "                    );\n"
        "                    mAssetsUnpacked = true;\n"
        "                }\n"
        "            }\n"
        "            return null;\n"
        "        }",
        description="the asset unpack task has an unexpected shape",
    )
    source = _replace_required(
        source,
        "        @Override\n"
        "        protected void onPostExecute(String result) {\n"
        "            Log.v(\"Python\", \"Device: \" + android.os.Build.DEVICE);\n"
        "            Log.v(\"Python\", \"Model: \" + android.os.Build.MODEL);\n\n"
        "            PythonActivity.initialize();\n\n"
        "            // Load shared libraries",
        "        @Override\n"
        "        protected void onPostExecute(String result) {\n"
        "            Log.v(\"Python\", \"Device: \" + android.os.Build.DEVICE);\n"
        "            Log.v(\"Python\", \"Model: \" + android.os.Build.MODEL);\n\n"
        "            // A destroyed Activity must not overwrite the WebView that a\n"
        "            // newer Activity has already installed.\n"
        "            if (PythonActivity.mActivity != PythonActivity.this\n"
        "                    || PythonActivity.this.isFinishing()\n"
        "                    || PythonActivity.this.isDestroyed()) {\n"
        "                Log.v(TAG, \"Ignoring a stale Activity bootstrap.\");\n"
        "                return;\n"
        "            }\n\n"
        "            PythonActivity.initialize();\n"
        "            final boolean startPythonEngine;\n"
        "            synchronized (PYTHON_ENGINE_LOCK) {\n"
        "                startPythonEngine = !mPythonEngineStarted;\n"
        "            }\n\n"
        "            // Load shared libraries",
        description="the Activity bootstrap entry point has an unexpected shape",
    )
    source = _replace_required(
        source,
        "            mWebView = new WebView(PythonActivity.mActivity);",
        "            mWebView = new WebView(PythonActivity.this);",
        description="the WebView is not bound to its Activity",
    )
    source = _replace_required(
        source,
        "            mLayout = new AbsoluteLayout(PythonActivity.mActivity);",
        "            mLayout = new AbsoluteLayout(PythonActivity.this);",
        description="the layout is not bound to its Activity",
    )
    source = _replace_required(
        source,
        "            mWebView.setLayoutParams(\n"
        "                    new LayoutParams(LayoutParams.FILL_PARENT, LayoutParams.FILL_PARENT));",
        "            mWebView.setLayoutParams(\n"
        "                    new AbsoluteLayout.LayoutParams(\n"
        "                            LayoutParams.FILL_PARENT,\n"
        "                            LayoutParams.FILL_PARENT,\n"
        "                            0,\n"
        "                            0));",
        description="the WebView does not use AbsoluteLayout-specific parameters",
    )
    source = _replace_required(
        source,
        "                        @Override\n"
        "                        public void onPageFinished(WebView view, String url) {\n"
        "                            CookieManager.getInstance().flush();\n"
        "                        }",
        "                        @Override\n"
        "                        public void onPageFinished(WebView view, String url) {\n"
        "                            CookieManager.getInstance().flush();\n"
        "                            PythonActivity.this.onWebViewHistoryChanged();\n"
        "                        }\n\n"
        "                        @Override\n"
        "                        public void doUpdateVisitedHistory(\n"
        "                                WebView view,\n"
        "                                String url,\n"
        "                                boolean isReload\n"
        "                        ) {\n"
        "                            super.doUpdateVisitedHistory(view, url, isReload);\n"
        "                            PythonActivity.this.onWebViewHistoryChanged();\n"
        "                        }",
        description="the WebView client has no history-change hook",
    )
    source = _replace_required(
        source,
        "            String errorMsgBrokenLib = \"\";\n"
        "            try {\n"
        "                loadLibraries();\n"
        "            } catch (UnsatisfiedLinkError e) {\n"
        "                System.err.println(e.getMessage());\n"
        "                mBrokenLibraries = true;\n"
        "                errorMsgBrokenLib = e.getMessage();\n"
        "            } catch (Exception e) {\n"
        "                System.err.println(e.getMessage());\n"
        "                mBrokenLibraries = true;\n"
        "                errorMsgBrokenLib = e.getMessage();\n"
        "            }\n\n"
        "            if (mBrokenLibraries) {\n"
        "                AlertDialog.Builder dlgAlert = new AlertDialog.Builder(PythonActivity.mActivity);\n"
        "                dlgAlert.setMessage(\n"
        "                        \"An error occurred while trying to load the application libraries. Please try again and/or reinstall.\"\n"
        "                                + System.getProperty(\"line.separator\")\n"
        "                                + System.getProperty(\"line.separator\")\n"
        "                                + \"Error: \"\n"
        "                                + errorMsgBrokenLib);\n"
        "                dlgAlert.setTitle(\"Python Error\");\n"
        "                dlgAlert.setPositiveButton(\n"
        "                        \"Exit\",\n"
        "                        new DialogInterface.OnClickListener() {\n"
        "                            @Override\n"
        "                            public void onClick(DialogInterface dialog, int id) {\n"
        "                                // if this button is clicked, close current activity\n"
        "                                PythonActivity.mActivity.finish();\n"
        "                            }\n"
        "                        });\n"
        "                dlgAlert.setCancelable(false);\n"
        "                dlgAlert.create().show();\n\n"
        "                return;\n"
        "            }",
        "            if (startPythonEngine) {\n"
        "                String errorMsgBrokenLib = \"\";\n"
        "                try {\n"
        "                    loadLibraries();\n"
        "                } catch (UnsatisfiedLinkError e) {\n"
        "                    System.err.println(e.getMessage());\n"
        "                    mBrokenLibraries = true;\n"
        "                    errorMsgBrokenLib = e.getMessage();\n"
        "                } catch (Exception e) {\n"
        "                    System.err.println(e.getMessage());\n"
        "                    mBrokenLibraries = true;\n"
        "                    errorMsgBrokenLib = e.getMessage();\n"
        "                }\n\n"
        "                if (mBrokenLibraries) {\n"
        "                    AlertDialog.Builder dlgAlert = new AlertDialog.Builder(PythonActivity.mActivity);\n"
        "                    dlgAlert.setMessage(\n"
        "                            \"An error occurred while trying to load the application libraries. Please try again and/or reinstall.\"\n"
        "                                    + System.getProperty(\"line.separator\")\n"
        "                                    + System.getProperty(\"line.separator\")\n"
        "                                    + \"Error: \"\n"
        "                                    + errorMsgBrokenLib);\n"
        "                    dlgAlert.setTitle(\"Python Error\");\n"
        "                    dlgAlert.setPositiveButton(\n"
        "                            \"Exit\",\n"
        "                            new DialogInterface.OnClickListener() {\n"
        "                                @Override\n"
        "                                public void onClick(DialogInterface dialog, int id) {\n"
        "                                    // if this button is clicked, close current activity\n"
        "                                    PythonActivity.mActivity.finish();\n"
        "                                }\n"
        "                            });\n"
        "                    dlgAlert.setCancelable(false);\n"
        "                    dlgAlert.create().show();\n\n"
        "                    return;\n"
        "                }\n"
        "            }",
        description="the shared-library bootstrap block has an unexpected shape",
    )
    source = _replace_required(
        source,
        "            String mFilesDirectory = mActivity.getFilesDir().getAbsolutePath();\n"
        "            String entry_point = getEntryPoint(app_root_dir);\n\n"
        "            Log.v(TAG, \"Setting env vars for start.c and Python to use\");\n"
        "            PythonActivity.nativeSetenv(\"ANDROID_ENTRYPOINT\", entry_point);\n"
        "            PythonActivity.nativeSetenv(\"ANDROID_ARGUMENT\", app_root_dir);\n"
        "            PythonActivity.nativeSetenv(\"ANDROID_APP_PATH\", app_root_dir);\n"
        "            PythonActivity.nativeSetenv(\"ANDROID_PRIVATE\", mFilesDirectory);\n"
        "            PythonActivity.nativeSetenv(\"ANDROID_UNPACK\", app_root_dir);\n"
        "            PythonActivity.nativeSetenv(\"PYTHONHOME\", app_root_dir);\n"
        "            PythonActivity.nativeSetenv(\"PYTHONPATH\", app_root_dir + \":\" + app_root_dir + \"/lib\");\n"
        "            PythonActivity.nativeSetenv(\"PYTHONOPTIMIZE\", \"2\");\n\n"
        "            try {\n"
        "                Log.v(TAG, \"Access to our meta-data...\");\n"
        "                mActivity.mMetaData =\n"
        "                        mActivity\n"
        "                                .getPackageManager()\n"
        "                                .getApplicationInfo(\n"
        "                                        mActivity.getPackageName(), PackageManager.GET_META_DATA)\n"
        "                                .metaData;\n\n"
        "                PowerManager pm = (PowerManager) mActivity.getSystemService(Context.POWER_SERVICE);\n"
        "                if (mActivity.mMetaData.getInt(\"wakelock\") == 1) {\n"
        "                    mActivity.mWakeLock =\n"
        "                            pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK, \"Screen On\");\n"
        "                    mActivity.mWakeLock.acquire();\n"
        "                }\n"
        "            } catch (PackageManager.NameNotFoundException e) {\n"
        "            }\n\n"
        "            final Thread pythonThread = new Thread(new PythonMain(), \"PythonThread\");\n"
        "            PythonActivity.mPythonThread = pythonThread;\n"
        "            pythonThread.start();",
        "            if (startPythonEngine) {\n"
        "                String mFilesDirectory = mActivity.getFilesDir().getAbsolutePath();\n"
        "                String entry_point = getEntryPoint(app_root_dir);\n\n"
        "                Log.v(TAG, \"Setting env vars for start.c and Python to use\");\n"
        "                PythonActivity.nativeSetenv(\"ANDROID_ENTRYPOINT\", entry_point);\n"
        "                PythonActivity.nativeSetenv(\"ANDROID_ARGUMENT\", app_root_dir);\n"
        "                PythonActivity.nativeSetenv(\"ANDROID_APP_PATH\", app_root_dir);\n"
        "                PythonActivity.nativeSetenv(\"ANDROID_PRIVATE\", mFilesDirectory);\n"
        "                PythonActivity.nativeSetenv(\"ANDROID_UNPACK\", app_root_dir);\n"
        "                PythonActivity.nativeSetenv(\"PYTHONHOME\", app_root_dir);\n"
        "                PythonActivity.nativeSetenv(\"PYTHONPATH\", app_root_dir + \":\" + app_root_dir + \"/lib\");\n"
        "                PythonActivity.nativeSetenv(\"PYTHONOPTIMIZE\", \"2\");\n\n"
        "                try {\n"
        "                    Log.v(TAG, \"Access to our meta-data...\");\n"
        "                    mActivity.mMetaData =\n"
        "                            mActivity\n"
        "                                    .getPackageManager()\n"
        "                                    .getApplicationInfo(\n"
        "                                            mActivity.getPackageName(), PackageManager.GET_META_DATA)\n"
        "                                    .metaData;\n\n"
        "                    PowerManager pm = (PowerManager) mActivity.getSystemService(Context.POWER_SERVICE);\n"
        "                    if (mActivity.mMetaData.getInt(\"wakelock\") == 1) {\n"
        "                        mActivity.mWakeLock =\n"
        "                                pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK, \"Screen On\");\n"
        "                        mActivity.mWakeLock.acquire();\n"
        "                    }\n"
        "                } catch (PackageManager.NameNotFoundException e) {\n"
        "                }\n\n"
        "                final Thread pythonThread = new Thread(new PythonMain(), \"PythonThread\");\n"
        "                PythonActivity.mPythonThread = pythonThread;\n"
        "                pythonThread.start();\n"
        "                synchronized (PYTHON_ENGINE_LOCK) {\n"
        "                    mPythonEngineStarted = true;\n"
        "                }\n"
        "            }",
        description="the Python environment and thread block has an unexpected shape",
    )
    source = _replace_required(
        source,
        "    @Override\n"
        "    public void onDestroy() {\n"
        "        Log.i(\"Destroy\", \"end of app\");\n"
        "        super.onDestroy();\n\n"
        "        // make sure all child threads (python_thread) are stopped\n"
        "        android.os.Process.killProcess(android.os.Process.myPid());\n"
        "    }",
        "    @Override\n"
        "    public void onDestroy() {\n"
        "        Log.i(\"Destroy\", \"end of app\");\n"
        "        super.onDestroy();\n\n"
        "        // CPython, the native-control server and foreground services are\n"
        "        // process-scoped.  Destroying one Activity must not kill them.\n"
        "    }",
        description="the Activity teardown still kills the shared process",
    )
    source = _replace_required(
        source,
        "    public static void loadUrl(String url) {\n"
        "        class LoadUrl implements Runnable {\n"
        "            private String mUrl;\n\n"
        "            public LoadUrl(String url) {\n"
        "                mUrl = url;\n"
        "            }\n\n"
        "            public void run() {\n"
        "                mWebView.loadUrl(mUrl);\n"
        "            }\n"
        "        }\n\n"
        "        Log.i(TAG, \"Opening URL: \" + url);\n"
        "        mActivity.runOnUiThread(new LoadUrl(url));\n"
        "    }",
        "    public static void loadUrl(final String url) {\n"
        "        final PythonActivity activity = mActivity;\n"
        "        if (activity == null) {\n"
        "            return;\n"
        "        }\n"
        "        activity.runOnUiThread(new Runnable() {\n"
        "            @Override\n"
        "            public void run() {\n"
        "                PythonActivity current = mActivity;\n"
        "                if (current != null && current.mWebView != null) {\n"
        "                    current.mWebView.loadUrl(url);\n"
        "                }\n"
        "            }\n"
        "        });\n"
        "    }",
        description="the static URL loader does not target the current WebView",
    )
    source = _replace_required(
        source,
        "    public static void enableZoom() {\n"
        "        mActivity.runOnUiThread(\n"
        "                new Runnable() {\n"
        "                    @Override\n"
        "                    public void run() {\n"
        "                        mWebView.getSettings().setBuiltInZoomControls(true);\n"
        "                        mWebView.getSettings().setDisplayZoomControls(false);\n"
        "                    }\n"
        "                });\n"
        "    }",
        "    public static void enableZoom() {\n"
        "        final PythonActivity activity = mActivity;\n"
        "        if (activity == null) {\n"
        "            return;\n"
        "        }\n"
        "        activity.runOnUiThread(new Runnable() {\n"
        "            @Override\n"
        "            public void run() {\n"
        "                PythonActivity current = mActivity;\n"
        "                if (current != null && current.mWebView != null) {\n"
        "                    current.mWebView.getSettings().setBuiltInZoomControls(true);\n"
        "                    current.mWebView.getSettings().setDisplayZoomControls(false);\n"
        "                }\n"
        "            }\n"
        "        });\n"
        "    }",
        description="the static zoom helper does not target the current WebView",
    )
    source = _replace_required(
        source,
        "    public static ViewGroup getLayout() {\n"
        "        return mLayout;\n"
        "    }",
        "    public static ViewGroup getLayout() {\n"
        "        PythonActivity current = mActivity;\n"
        "        return current == null ? null : current.mLayout;\n"
        "    }",
        description="the static layout accessor does not target the current Activity",
    )
    source = _replace_required(
        source,
        "    public static ImageView mImageView = null;",
        "    protected ImageView mImageView = null;",
        description="the loading image is still process-global",
    )
    image_references = source.count("PythonActivity.mImageView")
    if image_references not in {0, 6}:
        raise RuntimeError(
            "Could not patch the generated PythonActivity: the loading-image "
            "references have an unexpected shape."
        )
    if image_references:
        source = source.replace("PythonActivity.mImageView", "mImageView")
    activity_path.write_text(source, encoding="utf-8")


def _copy_java_sources(dist_dir: Path, package: str) -> None:
    """Copy VyDrill's Java sources into the generated Android project.

    The checked-in sources belong to the full application's package.  The
    YouTube player is a separate application with its own package, so the
    package declaration, the provider's authority and the service's intent
    actions are rewritten to the new package.  Everything else — the
    behaviour of the Activity, the service and the provider — stays exactly
    the same, so both applications receive the same fixes.
    """
    java_root = dist_dir / "src" / "main" / "java" / package.replace(".", "/")
    java_root.mkdir(parents=True, exist_ok=True)
    for source in JAVA_SOURCE.glob("*.java"):
        text = source.read_text(encoding="utf-8")
        if package != SOURCE_PACKAGE:
            text = text.replace(SOURCE_PACKAGE, package)
        (java_root / source.name).write_text(text, encoding="utf-8")


def _patch_webview_loader(dist_dir: Path, package: str | None = None) -> None:
    """Make python-for-android open VyDrill's tokenized bridge URL."""
    loader_path = dist_dir / "src" / "main" / "java" / "org" / "kivy" / "android" / "WebViewLoader.java"
    if not loader_path.is_file():
        raise RuntimeError(f"The generated WebView loader is missing: {loader_path}")

    resolved = package or target_package()
    source = loader_path.read_text(encoding="utf-8")
    clean_load = 'PythonActivity.mActivity.loadUrl("http://127.0.0.1:5000/");'
    authorized_load = f"{resolved}.VyDrillActivity.loadBridgeUrl();"
    if authorized_load in source:
        return
    if clean_load not in source:
        raise RuntimeError(
            "The generated WebView loader does not contain the expected local URL."
        )
    loader_path.write_text(source.replace(clean_load, authorized_load), encoding="utf-8")


def after_apk_build(toolchain) -> None:
    """Copy VyDrill's Java sources and patch the generated Android project."""
    dist_dir = Path(toolchain.ctx.distribution.dist_dir)
    package = target_package()

    _copy_java_sources(dist_dir, package)
    _patch_python_activity(dist_dir)
    _patch_webview_loader(dist_dir, package)

    manifest_path = dist_dir / "src" / "main" / "AndroidManifest.xml"
    if not manifest_path.is_file():
        raise RuntimeError(f"The generated Android manifest is missing: {manifest_path}")
    manifest = manifest_path.read_text(encoding="utf-8")

    manifest = manifest.replace(
        'android:name="org.kivy.android.PythonActivity"',
        f'android:name="{package}.VyDrillActivity"',
    )
    if "android:supportsPictureInPicture=\"true\"" not in manifest:
        manifest = manifest.replace(
            'android:exported="true"',
            'android:supportsPictureInPicture="true"\n'
            '                  android:exported="true"',
            1,
        )
    if "android:enableOnBackInvokedCallback=\"true\"" not in manifest:
        manifest = manifest.replace(
            'android:exported="true"',
            'android:enableOnBackInvokedCallback="true"\n'
            '                  android:exported="true"',
            1,
        )
    manifest = _ensure_permissions(manifest)
    if f'android:name="{package}.VyDrillService"' not in manifest:
        manifest = manifest.replace(
            "    </application>",
            service_component(package) + "    </application>",
            1,
        )
    if f'android:name="{package}.VyDrillDownloadService"' not in manifest:
        manifest = manifest.replace(
            "    </application>",
            download_service_component(package) + "    </application>",
            1,
        )
    if f'android:name="{package}.VyDrillFileProvider"' not in manifest:
        manifest = manifest.replace(
            "    </application>",
            provider_component(package) + "    </application>",
            1,
        )
    if youtube_only_build() and YOUTUBE_ONLY_META_DATA not in manifest:
        manifest = manifest.replace(
            "    </application>",
            youtube_only_component() + "    </application>",
            1,
        )

    manifest_path.write_text(manifest, encoding="utf-8")
