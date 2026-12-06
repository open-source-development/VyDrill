package com.vydrill.mobile;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.util.Log;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * A token-protected loopback endpoint for the operating-system features that
 * the embedded Python engine cannot invoke directly.
 *
 * <p>The endpoint is bound to 127.0.0.1 on an ephemeral port.  A random
 * secret is written to app-private storage and injected into the Python
 * process by {@link VyDrillActivity}; other applications therefore cannot
 * use the endpoint even though Android shares the device's loopback
 * interface.</p>
 */
public final class NativeControlServer {
    private static final String TAG = "VyDrillNative";
    private static final String PREFERENCES = "vydrill_native";
    private static final String CONFIG_FILE = "vydrill_native.json";
    private static final String DESTINATIONS_KEY = "destinations";
    private static final String TOKEN_HEADER = "x-vydrill-native-token";
    private static final int MAX_BODY_BYTES = 1024 * 1024;
    private static final int FOREGROUND_SERVICE_ACK_TIMEOUT_SECONDS = 10;

    /** Intent extra used to correlate a service start with its caller. */
    static final String EXTRA_SERVICE_START_ACK = "vydrill_service_start_ack";

    private static volatile NativeControlServer instance;

    /** Pending foreground-service acknowledgements, keyed by request id. */
    private static final ConcurrentMap<String, ForegroundServiceAcknowledgement>
            FOREGROUND_SERVICE_ACKNOWLEDGEMENTS =
            new ConcurrentHashMap<String, ForegroundServiceAcknowledgement>();

    private final Context context;
    private final SecureRandom random = new SecureRandom();
    private final Object destinationLock = new Object();

    private ServerSocket serverSocket;
    private String token;
    private int port;
    private volatile boolean available;
    /** Monotonic ids for Android data-sync foreground-service timeouts. */
    private final AtomicLong downloadTimeoutEventIds = new AtomicLong();

    private NativeControlServer(Context context) {
        this.context = context.getApplicationContext();
    }

    /** A structured failure that can be returned to the Python caller. */
    private static final class NativeOperationException extends Exception {
        final int status;
        final String code;
        final boolean retryable;
        final JSONObject details;

        NativeOperationException(
                int status,
                String code,
                String message,
                boolean retryable,
                JSONObject details
        ) {
            super(message);
            this.status = status;
            this.code = code;
            this.retryable = retryable;
            this.details = details;
        }
    }

    /** The result reported by a service after Android accepts it. */
    private static final class ForegroundServiceAcknowledgement {
        final CountDownLatch completed = new CountDownLatch(1);
        volatile boolean succeeded;
        volatile String code = "ANDROID_FOREGROUND_SERVICE_START_TIMEOUT";
        volatile String message = "Android did not acknowledge the foreground service in time.";
        volatile int status = 504;
    }

    public static NativeControlServer getInstance(Context context) {
        if (instance == null) {
            synchronized (NativeControlServer.class) {
                if (instance == null) {
                    instance = new NativeControlServer(context);
                }
            }
        }
        return instance;
    }

    /** Start the endpoint and write its configuration for Python. */
    public synchronized void start() {
        if (available) {
            return;
        }
        ServerSocket candidate = null;
        try {
            byte[] randomBytes = new byte[32];
            random.nextBytes(randomBytes);
            token = Base64.encodeToString(
                    randomBytes,
                    Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING
            );
            candidate = new ServerSocket(0, 32, InetAddress.getByName("127.0.0.1"));
            serverSocket = candidate;
            port = candidate.getLocalPort();
            writeConfiguration();

            final ServerSocket listener = candidate;
            Thread acceptThread = new Thread(new Runnable() {
                @Override
                public void run() {
                    acceptLoop(listener);
                }
            }, "VyDrillNativeServer");
            acceptThread.setDaemon(true);
            available = true;
            acceptThread.start();
        } catch (Exception exc) {
            available = false;
            if (candidate != null) {
                try {
                    candidate.close();
                } catch (IOException ignored) {
                }
            }
            serverSocket = null;
            token = null;
            port = 0;
            deleteConfiguration();
            Log.e("VyDrillNative", "Could not start the Android native service.", exc);
        }
    }

    /** Whether the native endpoint is accepting requests. */
    public boolean isAvailable() {
        return available;
    }

    public String getToken() {
        return available && token != null ? token : "";
    }

    public int getPort() {
        return available ? port : 0;
    }

    public String getUrl() {
        return available ? "http://127.0.0.1:" + port : "";
    }

    private void writeConfiguration() throws IOException {
        JSONObject config = new JSONObject();
        try {
            config.put("url", "http://127.0.0.1:" + port);
            config.put("token", token == null ? "" : token);
        } catch (org.json.JSONException exc) {
            throw new IOException("Could not encode the native service configuration.", exc);
        }
        File file = new File(context.getFilesDir(), CONFIG_FILE);
        File temporary = new File(context.getFilesDir(), CONFIG_FILE + ".tmp");
        FileOutputStream output = new FileOutputStream(temporary);
        try {
            output.write(config.toString().getBytes(StandardCharsets.UTF_8));
            output.flush();
        } finally {
            output.close();
        }
        if (file.exists() && !file.delete()) {
            temporary.delete();
            throw new IOException("Could not replace the native service configuration.");
        }
        if (!temporary.renameTo(file)) {
            temporary.delete();
            throw new IOException("Could not install the native service configuration.");
        }
    }

    private void deleteConfiguration() {
        new File(context.getFilesDir(), CONFIG_FILE).delete();
        new File(context.getFilesDir(), CONFIG_FILE + ".tmp").delete();
    }

    private void acceptLoop(ServerSocket listener) {
        while (available && listener != null && !listener.isClosed()) {
            final Socket socket;
            try {
                socket = listener.accept();
            } catch (IOException exc) {
                if (!available || listener.isClosed()) {
                    return;
                }
                continue;
            }
            Thread worker = new Thread(new Runnable() {
                @Override
                public void run() {
                    handleConnection(socket);
                }
            }, "VyDrillNativeRequest");
            worker.setDaemon(true);
            worker.start();
        }
    }

    private void handleConnection(Socket socket) {
        try {
            socket.setSoTimeout(30_000);
            Request request = readRequest(socket.getInputStream());
            if (request == null) {
                return;
            }
            if (!tokensMatch(request.headers.get(TOKEN_HEADER), getToken())) {
                writeJson(
                        socket,
                        403,
                        error(
                                "ANDROID_NATIVE_INVALID_TOKEN",
                                "Invalid native service token.",
                                false,
                                403,
                                null
                        )
                );
                return;
            }
            JSONObject response = route(request);
            writeJson(socket, 200, response);
        } catch (NativeOperationException exc) {
            try {
                writeJson(
                        socket,
                        exc.status,
                        error(
                                exc.code,
                                exc.getMessage(),
                                exc.retryable,
                                exc.status,
                                exc.details
                        )
                );
            } catch (Exception ignored) {
                // The client may have disconnected while the picker was open.
            }
        } catch (IllegalArgumentException exc) {
            try {
                writeJson(
                        socket,
                        400,
                        error(
                                "ANDROID_NATIVE_INVALID_REQUEST",
                                messageOf(exc),
                                false,
                                400,
                                null
                        )
                );
            } catch (Exception ignored) {
                // The client may have disconnected while the picker was open.
            }
        } catch (Exception exc) {
            try {
                writeJson(
                        socket,
                        500,
                        error(
                                "ANDROID_NATIVE_OPERATION_FAILED",
                                messageOf(exc),
                                false,
                                500,
                                null
                        )
                );
            } catch (Exception ignored) {
                // The client may have disconnected while the picker was open.
            }
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    private JSONObject route(Request request) throws Exception {
        String path = request.path;
        if (request.method.equals("GET") && path.equals("ping")) {
            JSONObject value = new JSONObject();
            value.put("ok", true);
            return value;
        }
        if (request.method.equals("GET") && path.equals("clipboard")) {
            return clipboard();
        }
        if (request.method.equals("POST") && path.equals("clipboard")) {
            return writeClipboard(request.json);
        }
        if (request.method.equals("POST") && path.equals("pick-file")) {
            return pickFile(request.json);
        }
        if (request.method.equals("POST") && path.equals("pick-directory")) {
            return pickDirectory(request.json);
        }
        if (request.method.equals("POST") && path.equals("reveal")) {
            return reveal(request.json, false);
        }
        if (request.method.equals("POST") && path.equals("share")) {
            return reveal(request.json, true);
        }
        if (request.method.equals("POST") && path.equals("export")) {
            return exportFile(request.json);
        }
        if (request.method.equals("POST") && path.equals("playback")) {
            return setPlaybackActive(request.json);
        }
        if (request.method.equals("GET") && path.equals("picture-in-picture")) {
            return pictureInPictureStatus();
        }
        if (request.method.equals("POST") && path.equals("picture-in-picture")) {
            return setPictureInPicture(requiredBoolean(request.json, "active"));
        }
        if (request.method.equals("POST") && path.equals("downloads")) {
            return setDownloadsActive(request.json);
        }
        if (request.method.equals("GET") && path.equals("downloads/timeout")) {
            return downloadTimeoutStatus();
        }
        if (request.method.equals("POST") && path.equals("fullscreen")) {
            return setFullscreen(requiredBoolean(request.json, "active"));
        }
        throw new IllegalArgumentException("Unknown native endpoint: " + path);
    }

    /** Read one required JSON boolean without accepting text or numbers. */
    private static boolean requiredBoolean(JSONObject request, String name) {
        Object value = request.opt(name);
        if (!(value instanceof Boolean)) {
            throw new IllegalArgumentException(name + " must be true or false.");
        }
        return (Boolean) value;
    }

    private JSONObject clipboard() throws Exception {
        final String[] text = {""};
        final Exception[] failure = {null};
        final java.util.concurrent.CountDownLatch completed =
                new java.util.concurrent.CountDownLatch(1);

        new android.os.Handler(android.os.Looper.getMainLooper()).post(new Runnable() {
            @Override
            public void run() {
                try {
                    android.content.ClipboardManager clipboard =
                            (android.content.ClipboardManager) context.getSystemService(
                                    Context.CLIPBOARD_SERVICE
                            );
                    if (clipboard != null && clipboard.hasPrimaryClip()) {
                        android.content.ClipData clip = clipboard.getPrimaryClip();
                        if (clip != null && clip.getItemCount() > 0) {
                            CharSequence value = clip.getItemAt(0).coerceToText(context);
                            text[0] = value == null ? "" : value.toString();
                        }
                    }
                } catch (Exception exc) {
                    failure[0] = exc;
                } finally {
                    completed.countDown();
                }
            }
        });

        if (!completed.await(30, java.util.concurrent.TimeUnit.SECONDS)) {
            throw new IllegalStateException("The Android clipboard did not answer in time.");
        }
        if (failure[0] != null) {
            throw failure[0];
        }

        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("text", text[0]);
        return response;
    }

    private JSONObject writeClipboard(JSONObject request) throws Exception {
        final String text = request.optString("text", "");
        final Exception[] failure = {null};
        final java.util.concurrent.CountDownLatch completed =
                new java.util.concurrent.CountDownLatch(1);

        new android.os.Handler(android.os.Looper.getMainLooper()).post(new Runnable() {
            @Override
            public void run() {
                try {
                    android.content.ClipboardManager clipboard =
                            (android.content.ClipboardManager) context.getSystemService(
                                    Context.CLIPBOARD_SERVICE
                            );
                    if (clipboard == null) {
                        throw new IllegalStateException(
                                "Android did not provide a clipboard service."
                        );
                    }
                    clipboard.setPrimaryClip(
                            android.content.ClipData.newPlainText("VyDrill", text)
                    );
                } catch (Exception exc) {
                    failure[0] = exc;
                } finally {
                    completed.countDown();
                }
            }
        });

        if (!completed.await(30, java.util.concurrent.TimeUnit.SECONDS)) {
            throw new IllegalStateException("The Android clipboard did not answer in time.");
        }
        if (failure[0] != null) {
            throw failure[0];
        }

        JSONObject response = new JSONObject();
        response.put("ok", true);
        return response;
    }

    private JSONObject pickFile(JSONObject request) throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        String kind = request.optString("kind", "media");
        String title = request.optString("title", "Choose a file");
        final String selected = activity.pickFileBlocking(kind, title);
        if (selected == null || selected.length() == 0) {
            JSONObject response = new JSONObject();
            response.put("ok", true);
            response.put("cancelled", true);
            return response;
        }
        Uri uri = Uri.parse(selected);
        String name = displayName(uri);
        File imports = new File(context.getCacheDir(), "imports");
        VyDrillActivity.ensureDirectory(imports);
        File destination = new File(
                imports,
                UUID.randomUUID().toString() + "-" + sanitizeFileName(name)
        );
        copyUriToFile(uri, destination);
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("cancelled", false);
        response.put("path", destination.getAbsolutePath());
        return response;
    }

    private JSONObject pickDirectory(JSONObject request) throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        String title = request.optString("title", "Choose a folder");
        final String selected = activity.pickDirectoryBlocking(title);
        if (selected == null || selected.length() == 0) {
            JSONObject response = new JSONObject();
            response.put("ok", true);
            response.put("cancelled", true);
            return response;
        }
        Uri treeUri = Uri.parse(selected);
        try {
            context.getContentResolver().takePersistableUriPermission(
                    treeUri,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            );
        } catch (SecurityException ignored) {
            // Some document providers grant access for the current process but
            // do not offer persistable permissions.  The current grant still
            // lets us export the finished file.
        }

        File external = context.getExternalFilesDir(null);
        File stagingRoot = new File(
                external != null ? external : context.getFilesDir(),
                external != null ? "VyDrill/staging" : "staging"
        );
        VyDrillActivity.ensureDirectory(stagingRoot);
        File staging = new File(
                stagingRoot,
                "selected-" + System.currentTimeMillis() + "-" + UUID.randomUUID().toString()
        );
        VyDrillActivity.ensureDirectory(staging);
        rememberDestination(staging.getAbsolutePath(), treeUri.toString());

        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("cancelled", false);
        response.put("path", staging.getAbsolutePath());
        return response;
    }

    private JSONObject reveal(JSONObject request, boolean share) throws Exception {
        String path = request.optString("path", "");
        File source = new File(path);
        if (!source.isFile()) {
            throw new FileNotFoundException("File not found: " + path);
        }
        Uri uri = VyDrillFileProvider.uriFor(context, source);
        Intent intent;
        if (share) {
            intent = new Intent(Intent.ACTION_SEND);
            intent.setType(VyDrillFileProvider.mimeType(source.getName()));
            intent.putExtra(Intent.EXTRA_STREAM, uri);
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            intent.setClipData(android.content.ClipData.newRawUri(source.getName(), uri));
        } else {
            intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(uri, VyDrillFileProvider.mimeType(source.getName()));
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            intent.setClipData(android.content.ClipData.newRawUri(source.getName(), uri));
        }
        Intent chooser = Intent.createChooser(intent, share ? "Share media" : "Open media");
        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        final Exception[] failure = {null};
        final java.util.concurrent.CountDownLatch completed =
                new java.util.concurrent.CountDownLatch(1);
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                try {
                    if (activity.isFinishing() || activity.isDestroyed()) {
                        throw new IllegalStateException("VyDrill is no longer visible.");
                    }
                    activity.startActivity(chooser);
                } catch (Exception exc) {
                    failure[0] = exc;
                } finally {
                    completed.countDown();
                }
            }
        });
        if (!completed.await(10L, java.util.concurrent.TimeUnit.SECONDS)) {
            throw new IllegalStateException("Android did not open the selected action in time.");
        }
        if (failure[0] != null) {
            throw new IllegalStateException(
                    "Android could not open the selected action: "
                            + String.valueOf(failure[0].getMessage()),
                    failure[0]
            );
        }
        JSONObject response = new JSONObject();
        response.put("ok", true);
        return response;
    }

    private JSONObject exportFile(JSONObject request) throws Exception {
        String path = request.optString("path", "");
        File source = new File(path);
        if (!source.isFile()) {
            throw new FileNotFoundException("File not found: " + path);
        }
        String destinationUri = findDestination(source.getParentFile());
        String exported;
        if (destinationUri != null && destinationUri.length() > 0) {
            exported = exportToTree(source, Uri.parse(destinationUri));
        } else if (Build.VERSION.SDK_INT >= 29) {
            exported = exportToMediaStore(source);
        } else {
            exported = exportToLegacyDownloads(source);
        }
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("exported_path", exported);
        return response;
    }

    /**
     * Start a foreground service and wait for its real Android acknowledgement.
     *
     * <p>{@code startForegroundService()} only queues the service.  Android
     * grants the foreground lifetime later, when the service publishes its
     * notification.  The caller must not report success before that happens:
     * a failed or delayed publication would otherwise leave the engine
     * believing that background playback or downloads were protected.</p>
     */
    private void startAndAwaitForegroundService(
            Intent intent,
            boolean alreadyRunning,
            String serviceName
    ) throws NativeOperationException {
        if (!alreadyRunning) {
            VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
            if (activity == null || !activity.isForegroundServiceStartEligible()) {
                throw new NativeOperationException(
                        409,
                        "ANDROID_FOREGROUND_SERVICE_INELIGIBLE",
                        serviceName + " could not start its background service because "
                                + "VyDrill is not currently visible.",
                        true,
                        serviceDetails(serviceName, "The Activity is not visible.")
                );
            }
        }

        String acknowledgementId = UUID.randomUUID().toString();
        ForegroundServiceAcknowledgement acknowledgement =
                new ForegroundServiceAcknowledgement();
        FOREGROUND_SERVICE_ACKNOWLEDGEMENTS.put(acknowledgementId, acknowledgement);
        intent.putExtra(EXTRA_SERVICE_START_ACK, acknowledgementId);

        try {
            if (alreadyRunning) {
                context.startService(intent);
            } else if (Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (RuntimeException exc) {
            FOREGROUND_SERVICE_ACKNOWLEDGEMENTS.remove(acknowledgementId);
            throw new NativeOperationException(
                    503,
                    "ANDROID_FOREGROUND_SERVICE_START_REFUSED",
                    "Android refused to start the background " + serviceName + " service: "
                            + messageOf(exc),
                    true,
                    serviceDetails(serviceName, exc.getClass().getName())
            );
        }

        boolean completed;
        try {
            completed = acknowledgement.completed.await(
                    FOREGROUND_SERVICE_ACK_TIMEOUT_SECONDS,
                    TimeUnit.SECONDS
            );
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            FOREGROUND_SERVICE_ACKNOWLEDGEMENTS.remove(acknowledgementId);
            throw new NativeOperationException(
                    503,
                    "ANDROID_FOREGROUND_SERVICE_START_INTERRUPTED",
                    "Android did not acknowledge the background " + serviceName
                            + " service because the request was interrupted.",
                    true,
                    serviceDetails(serviceName, exc.getClass().getName())
            );
        } finally {
            FOREGROUND_SERVICE_ACKNOWLEDGEMENTS.remove(acknowledgementId);
        }
        if (!completed) {
            throw new NativeOperationException(
                    504,
                    "ANDROID_FOREGROUND_SERVICE_START_TIMEOUT",
                    "Android did not acknowledge the background " + serviceName
                            + " service in time.",
                    true,
                    serviceDetails(serviceName, "The acknowledgement timed out.")
            );
        }
        if (!acknowledgement.succeeded) {
            throw new NativeOperationException(
                    acknowledgement.status,
                    acknowledgement.code,
                    acknowledgement.message,
                    true,
                    serviceDetails(serviceName, acknowledgement.code)
            );
        }
    }

    /** Report the real result of a foreground-service start to its caller. */
    static void acknowledgeForegroundServiceStart(
            String acknowledgementId,
            boolean succeeded,
            String code,
            String message,
            int status
    ) {
        if (acknowledgementId == null || acknowledgementId.length() == 0) {
            return;
        }
        ForegroundServiceAcknowledgement acknowledgement =
                FOREGROUND_SERVICE_ACKNOWLEDGEMENTS.get(acknowledgementId);
        if (acknowledgement == null) {
            return;
        }
        acknowledgement.succeeded = succeeded;
        if (!succeeded) {
            acknowledgement.code = code == null
                    ? "ANDROID_FOREGROUND_SERVICE_START_FAILED" : code;
            acknowledgement.message = message == null
                    ? "Android could not publish the foreground service." : message;
            acknowledgement.status = status <= 0 ? 503 : status;
        }
        acknowledgement.completed.countDown();
    }

    /** Build small structured details for a native service failure. */
    private static JSONObject serviceDetails(String serviceName, String detail) {
        JSONObject details = new JSONObject();
        try {
            details.put("service", serviceName);
            details.put("detail", detail == null ? "" : detail);
        } catch (Exception ignored) {
        }
        return details;
    }

    private JSONObject setPlaybackActive(JSONObject request) throws Exception {
        boolean active = request.optBoolean("active", false);
        boolean playing = request.optBoolean("playing", active);
        String title = request.optString("title", "").trim();
        String sessionId = request.optString("session_id", "").trim();
        double position = request.optDouble("position_seconds", Double.NaN);
        Intent intent = new Intent(context, VyDrillService.class);
        intent.putExtra(VyDrillService.EXTRA_ACTIVE, active);
        intent.putExtra(VyDrillService.EXTRA_PLAYING, playing);
        intent.putExtra(VyDrillService.EXTRA_TITLE, title);
        intent.putExtra(VyDrillService.EXTRA_SESSION_ID, sessionId);
        if (!Double.isNaN(position)) {
            intent.putExtra(VyDrillService.EXTRA_POSITION_SECONDS, position);
        }
        if (active) {
            // Start the foreground service first.  Android 12 and newer give
            // a foreground service only a short window to publish its
            // notification, so a runtime permission dialog must not delay
            // this call.  A new service must also begin while the Activity is
            // visible; Android rejects an ineligible background start.
            startAndAwaitForegroundService(
                    intent,
                    VyDrillService.isRunning(),
                    "playback"
            );
            VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
            if (activity != null) {
                activity.requestNotificationPermissionIfNeeded();
            }
        } else {
            context.stopService(intent);
        }
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("active", active);
        response.put("playing", playing);
        return response;
    }

    /**
     * Start or stop the foreground service that keeps downloads alive.
     *
     * <p>The service is started as soon as a job is queued, while the app is
     * normally still visible.  That avoids Android's background-start
     * restriction when the transfer itself begins a moment later.</p>
     */
    private JSONObject setDownloadsActive(JSONObject request) throws Exception {
        boolean active = request.optBoolean("active", false);
        int count = Math.max(0, request.optInt("count", 0));
        int percent = Math.max(0, Math.min(100, request.optInt("percent", 0)));
        String title = request.optString("title", "").trim();
        Intent intent = new Intent(context, VyDrillDownloadService.class);
        intent.putExtra(VyDrillDownloadService.EXTRA_ACTIVE, active);
        intent.putExtra(VyDrillDownloadService.EXTRA_COUNT, count);
        intent.putExtra(VyDrillDownloadService.EXTRA_PERCENT, percent);
        if (title.length() > 0) {
            intent.putExtra(VyDrillDownloadService.EXTRA_TITLE, title);
        }
        if (active) {
            startAndAwaitForegroundService(
                    intent,
                    VyDrillDownloadService.isRunning(),
                    "download"
            );
            VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
            if (activity != null) {
                activity.requestNotificationPermissionIfNeeded();
            }
        } else {
            context.stopService(intent);
        }
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("active", active);
        response.put("count", count);
        return response;
    }

    /** Record that Android ended the download foreground-service lifetime. */
    public long markDownloadTimedOut() {
        return downloadTimeoutEventIds.incrementAndGet();
    }

    /** Return the latest Android data-sync timeout event id. */
    private JSONObject downloadTimeoutStatus() throws Exception {
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("timeout_event_id", downloadTimeoutEventIds.get());
        return response;
    }

    /** Return Android's activity-level Picture-in-Picture capability and state. */
    private JSONObject pictureInPictureStatus() throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put(
                "supported",
                Build.VERSION.SDK_INT >= 24
                        && activity != null
                        && activity.supportsNativePictureInPicture()
        );
        response.put("active", activity != null && activity.isNativePictureInPicture());
        return response;
    }

    /** Enter or leave Android's activity-level Picture-in-Picture mode. */
    private JSONObject setPictureInPicture(boolean active) throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        if (!activity.supportsNativePictureInPicture()) {
            JSONObject response = new JSONObject();
            response.put("ok", true);
            response.put("supported", false);
            response.put("active", activity.isNativePictureInPicture());
            return response;
        }
        activity.setNativePictureInPictureBlocking(active);
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("supported", true);
        response.put("active", activity.isNativePictureInPicture());
        return response;
    }

    /** Enter or leave the activity's native fullscreen mode. */
    private JSONObject setFullscreen(boolean active) throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        activity.setNativeFullscreenBlocking(active);
        JSONObject response = new JSONObject();
        response.put("ok", true);
        response.put("supported", true);
        response.put("active", activity.isNativeFullscreen());
        return response;
    }

    private String exportToMediaStore(File source) throws Exception {
        ContentResolver resolver = context.getContentResolver();
        String name = uniqueDisplayName(source.getName());
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, VyDrillFileProvider.mimeType(name));
        values.put(
                MediaStore.MediaColumns.RELATIVE_PATH,
                Environment.DIRECTORY_DOWNLOADS + File.separator + "VyDrill"
        );
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) {
            throw new IOException("MediaStore did not create the destination file.");
        }
        try {
            OutputStream output = resolver.openOutputStream(uri, "w");
            if (output == null) {
                throw new IOException("MediaStore did not open the destination file.");
            }
            copyFile(source, output);
            values.clear();
            values.put(MediaStore.MediaColumns.IS_PENDING, 0);
            resolver.update(uri, values, null, null);
            return uri.toString();
        } catch (Exception exc) {
            resolver.delete(uri, null, null);
            throw exc;
        }
    }

    private String exportToTree(File source, Uri treeUri) throws Exception {
        ContentResolver resolver = context.getContentResolver();
        String documentId = DocumentsContract.getTreeDocumentId(treeUri);
        Uri parent = DocumentsContract.buildDocumentUriUsingTree(treeUri, documentId);
        Uri created = DocumentsContract.createDocument(
                resolver,
                parent,
                VyDrillFileProvider.mimeType(source.getName()),
                uniqueDisplayName(source.getName())
        );
        if (created == null) {
            throw new IOException("The selected folder did not accept the destination file.");
        }
        OutputStream output = resolver.openOutputStream(created, "w");
        if (output == null) {
            throw new IOException("The selected folder did not open the destination file.");
        }
        copyFile(source, output);
        return created.toString();
    }

    private String exportToLegacyDownloads(File source) throws Exception {
        VyDrillActivity activity = VyDrillActivity.getCurrentActivity();
        if (activity == null) {
            throw new IllegalStateException("VyDrill is not currently visible.");
        }
        activity.requestLegacyStoragePermissionBlocking();
        File downloads = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
        File folder = new File(downloads, "VyDrill");
        VyDrillActivity.ensureDirectory(folder);
        File destination = uniqueFile(folder, source.getName());
        FileOutputStream output = new FileOutputStream(destination);
        try {
            copyFile(source, output);
        } finally {
            output.close();
        }
        return destination.getAbsolutePath();
    }

    private void rememberDestination(String path, String uri) throws Exception {
        SharedPreferences preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE);
        synchronized (destinationLock) {
            JSONObject destinations = readDestinations(preferences);
            destinations.put(path, uri);
            preferences.edit().putString(DESTINATIONS_KEY, destinations.toString()).apply();
        }
    }

    private String findDestination(File directory) {
        if (directory == null) {
            return null;
        }
        SharedPreferences preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE);
        synchronized (destinationLock) {
            JSONObject destinations = readDestinations(preferences);
            String bestPath = null;
            String bestUri = null;
            Iterator<String> keys = destinations.keys();
            while (keys.hasNext()) {
                String key = keys.next();
                if (directory.getAbsolutePath().equals(key)
                        || directory.getAbsolutePath().startsWith(key + File.separator)) {
                    if (bestPath == null || key.length() > bestPath.length()) {
                        bestPath = key;
                        bestUri = destinations.optString(key, "");
                    }
                }
            }
            return bestUri;
        }
    }

    private JSONObject readDestinations(SharedPreferences preferences) {
        try {
            String raw = preferences.getString(DESTINATIONS_KEY, "{}");
            JSONObject value = new JSONObject(raw);
            return value;
        } catch (Exception exc) {
            return new JSONObject();
        }
    }

    private String displayName(Uri uri) {
        Cursor cursor = null;
        try {
            cursor = context.getContentResolver().query(
                    uri,
                    new String[]{OpenableColumns.DISPLAY_NAME},
                    null,
                    null,
                    null
            );
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    String value = cursor.getString(index);
                    if (value != null && value.length() > 0) {
                        return value;
                    }
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        String last = uri.getLastPathSegment();
        return last == null ? "media" : last;
    }

    private String sanitizeFileName(String name) {
        String value = name == null ? "media" : name;
        value = value.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_");
        if (value.length() == 0) {
            return "media";
        }
        return value;
    }

    private String uniqueDisplayName(String name) {
        return uniqueFile(context.getCacheDir(), name).getName();
    }

    private File uniqueFile(File folder, String name) {
        String safe = sanitizeFileName(name);
        int dot = safe.lastIndexOf('.');
        String stem = dot > 0 ? safe.substring(0, dot) : safe;
        String extension = dot > 0 ? safe.substring(dot) : "";
        File candidate = new File(folder, safe);
        int counter = 1;
        while (candidate.exists()) {
            candidate = new File(folder, stem + " (" + counter + ")" + extension);
            counter += 1;
        }
        return candidate;
    }

    private void copyUriToFile(Uri uri, File destination) throws IOException {
        InputStream input = context.getContentResolver().openInputStream(uri);
        if (input == null) {
            throw new IOException("The selected document could not be opened.");
        }
        FileOutputStream output = new FileOutputStream(destination);
        try {
            copyStream(input, output);
        } finally {
            try {
                input.close();
            } catch (IOException ignored) {
            }
            output.close();
        }
    }

    private void copyFile(File source, OutputStream output) throws IOException {
        InputStream input = new FileInputStream(source);
        try {
            copyStream(input, output);
        } finally {
            input.close();
        }
    }

    private void copyStream(InputStream input, OutputStream output) throws IOException {
        byte[] buffer = new byte[64 * 1024];
        int count;
        while ((count = input.read(buffer)) >= 0) {
            if (count > 0) {
                output.write(buffer, 0, count);
            }
        }
        output.flush();
    }

    private static JSONObject error(
            String code,
            String message,
            boolean retryable,
            int status,
            JSONObject details
    ) {
        JSONObject value = new JSONObject();
        JSONObject failure = new JSONObject();
        try {
            failure.put("code", code == null || code.length() == 0
                    ? "ANDROID_NATIVE_OPERATION_FAILED" : code);
            failure.put(
                    "message",
                    message == null || message.length() == 0
                            ? "Android native operation failed." : message
            );
            failure.put("retryable", retryable);
            failure.put("status", status);
            if (details != null) {
                failure.put("details", details);
            }
            value.put("ok", false);
            value.put("error", failure);
        } catch (Exception ignored) {
        }
        return value;
    }

    /** Return a useful message for an exception without leaking a null value. */
    private static String messageOf(Exception exc) {
        String message = exc == null ? null : exc.getMessage();
        return message == null || message.length() == 0
                ? "Android native operation failed." : message;
    }

    private static boolean tokensMatch(String supplied, String expected) {
        if (supplied == null || expected == null) {
            return false;
        }
        return MessageDigest.isEqual(
                supplied.getBytes(StandardCharsets.UTF_8),
                expected.getBytes(StandardCharsets.UTF_8)
        );
    }

    private static void writeJson(Socket socket, int status, JSONObject body) throws IOException {
        byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
        String statusText;
        if (status == 200) {
            statusText = "OK";
        } else if (status == 400) {
            statusText = "Bad Request";
        } else if (status == 403) {
            statusText = "Forbidden";
        } else if (status == 409) {
            statusText = "Conflict";
        } else if (status == 503) {
            statusText = "Service Unavailable";
        } else if (status == 504) {
            statusText = "Gateway Timeout";
        } else {
            statusText = "Internal Server Error";
        }
        String headers = "HTTP/1.1 " + status + " " + statusText + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + payload.length + "\r\n"
                + "Cache-Control: no-store\r\n"
                + "Connection: close\r\n\r\n";
        OutputStream output = socket.getOutputStream();
        output.write(headers.getBytes(StandardCharsets.US_ASCII));
        output.write(payload);
        output.flush();
    }

    private static Request readRequest(InputStream input) throws IOException {
        ByteArrayOutputStream headerBytes = new ByteArrayOutputStream();
        int matched = 0;
        while (matched < 4) {
            int value = input.read();
            if (value < 0) {
                return null;
            }
            headerBytes.write(value);
            if ((matched == 0 || matched == 2) && value == '\r') {
                matched += 1;
            } else if ((matched == 1 || matched == 3) && value == '\n') {
                matched += 1;
            } else {
                matched = 0;
            }
        }
        String header = headerBytes.toString(StandardCharsets.US_ASCII.name());
        String[] lines = header.split("\r\n");
        if (lines.length == 0) {
            return null;
        }
        String[] requestLine = lines[0].split(" ");
        if (requestLine.length < 2) {
            throw new IOException("Malformed native request.");
        }
        Request request = new Request();
        request.method = requestLine[0].toUpperCase(Locale.US);
        request.path = requestLine[1];
        int query = request.path.indexOf('?');
        if (query >= 0) {
            request.path = request.path.substring(0, query);
        }
        if (request.path.startsWith("/")) {
            request.path = request.path.substring(1);
        }
        for (int index = 1; index < lines.length; index++) {
            int colon = lines[index].indexOf(':');
            if (colon > 0) {
                request.headers.put(
                        lines[index].substring(0, colon).trim().toLowerCase(Locale.US),
                        lines[index].substring(colon + 1).trim()
                );
            }
        }
        int length = 0;
        try {
            // Map.getOrDefault is a Java 8 library method and is not present
            // on Android API 21/22. Keep the native endpoint usable on the
            // oldest supported releases.
            String contentLength = request.headers.get("content-length");
            length = Integer.parseInt(contentLength == null ? "0" : contentLength);
        } catch (NumberFormatException ignored) {
        }
        if (length < 0 || length > MAX_BODY_BYTES) {
            throw new IOException("Invalid native request body length.");
        }
        byte[] body = new byte[length];
        int offset = 0;
        while (offset < length) {
            int count = input.read(body, offset, length - offset);
            if (count < 0) {
                throw new IOException("The native request body was incomplete.");
            }
            offset += count;
        }
        try {
            request.json = new JSONObject(new String(body, StandardCharsets.UTF_8));
        } catch (Exception exc) {
            request.json = new JSONObject();
        }
        return request;
    }

    /** One parsed HTTP request. */
    private static final class Request {
        String method = "GET";
        String path = "";
        final Map<String, String> headers = new java.util.HashMap<String, String>();
        JSONObject json = new JSONObject();
    }
}
