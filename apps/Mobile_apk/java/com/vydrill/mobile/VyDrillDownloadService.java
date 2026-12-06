package com.vydrill.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

/**
 * Foreground service that keeps active downloads alive in the background.
 *
 * <p>The Python engine owns the transfer itself.  This service supplies the
 * Android-side lifetime: a visible notification, a partial wake lock and a
 * data-sync foreground-service declaration while at least one job is queued
 * or running.</p>
 */
public final class VyDrillDownloadService extends Service {
    private static final String TAG = "VyDrillDownloadService";

    private static final String CHANNEL_ID = "vydrill_downloads";
    private static final int NOTIFICATION_ID = 4200;
    private static final String WAKE_LOCK_TAG = "VyDrill:downloads";

    public static final String EXTRA_ACTIVE = "active";
    public static final String EXTRA_COUNT = "count";
    public static final String EXTRA_TITLE = "title";
    public static final String EXTRA_PERCENT = "percent";

    /** Whether this process currently owns the download foreground service. */
    private static volatile boolean running;

    private PowerManager.WakeLock wakeLock;
    private boolean foreground;
    private int activeCount;
    private int percent;
    private String title = "Preparing downloads";

    /** Whether the download foreground service already exists in this process. */
    public static boolean isRunning() {
        return running;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
        acquireWakeLock();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null) {
            stopDownloadService(startId);
            return START_NOT_STICKY;
        }

        String acknowledgementId = intent.getStringExtra(
                NativeControlServer.EXTRA_SERVICE_START_ACK
        );
        boolean active = intent.getBooleanExtra(EXTRA_ACTIVE, false);
        if (!active) {
            stopDownloadService(startId);
            return START_NOT_STICKY;
        }

        activeCount = Math.max(1, intent.getIntExtra(EXTRA_COUNT, 1));
        percent = Math.max(0, Math.min(100, intent.getIntExtra(EXTRA_PERCENT, 0)));
        String publishedTitle = intent.getStringExtra(EXTRA_TITLE);
        if (publishedTitle != null && publishedTitle.trim().length() > 0) {
            title = publishedTitle.trim();
        }

        if (!foreground) {
            try {
                Notification notification = buildNotification();
                if (Build.VERSION.SDK_INT >= 29) {
                    startForeground(
                            NOTIFICATION_ID,
                            notification,
                            ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                    );
                } else {
                    startForeground(NOTIFICATION_ID, notification);
                }
                foreground = true;
                running = true;
            } catch (RuntimeException exc) {
                // A queued job normally starts the service while the app is
                // still visible.  Report a late refusal to the caller rather
                // than claiming that the transfer has a foreground lifetime.
                Log.w(TAG, "Could not publish the download notification.", exc);
                NativeControlServer.acknowledgeForegroundServiceStart(
                        acknowledgementId,
                        false,
                        "ANDROID_FOREGROUND_SERVICE_PUBLISH_FAILED",
                        "Android could not publish the download foreground service: "
                                + String.valueOf(exc.getMessage()),
                        503
                );
                stopSelf(startId);
                return START_NOT_STICKY;
            }
        } else {
            notifyDownloadState();
        }

        // Only acknowledge success after startForeground() has actually
        // granted the service its foreground lifetime.
        NativeControlServer.acknowledgeForegroundServiceStart(
                acknowledgementId,
                true,
                null,
                null,
                200
        );
        return START_NOT_STICKY;
    }

    /**
     * Android 15 ends an exhausted data-sync foreground service.
     *
     * <p>The service must stop within the short grace period Android gives
     * it.  The native endpoint records the timeout so the Python transfer
     * owner can cancel its jobs instead of continuing with a service
     * lifetime that Android has already revoked.</p>
     */
    @Override
    public void onTimeout(int startId, int fgsId) {
        long eventId = NativeControlServer.getInstance(getApplicationContext())
                .markDownloadTimedOut();
        Log.w(TAG, "Android ended the download foreground-service lifetime: event " + eventId);
        stopDownloadService(startId);
    }

    @Override
    public void onDestroy() {
        running = false;
        releaseWakeLock();
        foreground = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    /** Keep the processor awake while a transfer is running. */
    private void acquireWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) {
            return;
        }
        PowerManager manager = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (manager == null) {
            return;
        }
        wakeLock = manager.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                WAKE_LOCK_TAG
        );
        wakeLock.setReferenceCounted(false);
        wakeLock.acquire();
    }

    /** Release the processor wake lock when the last transfer ends. */
    private void releaseWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        wakeLock = null;
    }

    /** Stop the foreground notification and this service. */
    private void stopDownloadService(int startId) {
        activeCount = 0;
        running = false;
        if (foreground) {
            stopForeground(true);
            foreground = false;
        }
        releaseWakeLock();
        stopSelf(startId);
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID,
                "Downloads",
                NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription("Keeps VyDrill downloads running in the background.");
        channel.setSound(null, null);
        manager.createNotificationChannel(channel);
    }

    /** Update the foreground notification after a job-state change. */
    private void notifyDownloadState() {
        if (!foreground) {
            return;
        }
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) {
            return;
        }
        manager.notify(NOTIFICATION_ID, buildNotification());
    }

    private Notification buildNotification() {
        Intent intent = new Intent(this, VyDrillActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent pendingIntent = PendingIntent.getActivity(this, 0, intent, flags);

        String text = activeCount == 1
                ? title
                : activeCount + " downloads are active";
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        return builder
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle("VyDrill downloads")
                .setContentText(text)
                .setContentIntent(pendingIntent)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_PROGRESS)
                .setProgress(100, percent, percent <= 0)
                .build();
    }
}
