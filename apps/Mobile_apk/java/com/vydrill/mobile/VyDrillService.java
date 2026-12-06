package com.vydrill.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

/**
 * Foreground service that keeps media playback alive while the activity is in
 * the background.
 *
 * <p>The WebView owns the actual media element.  This service supplies the
 * Android-side pieces around it: audio focus, a system media session, a
 * transport notification and a partial wake lock.  Its play and pause
 * actions are sent back to the WebView instead of controlling a second,
 * invisible player.</p>
 */
public final class VyDrillService extends Service {
    private static final String TAG = "VyDrillService";

    private static final String CHANNEL_ID = "vydrill_playback";
    private static final int NOTIFICATION_ID = 4100;
    private static final String WAKE_LOCK_TAG = "VyDrill:media-playback";

    /** Commands carried by the notification's transport buttons. */
    public static final String ACTION_PLAY = "com.vydrill.mobile.action.PLAY";
    public static final String ACTION_PAUSE = "com.vydrill.mobile.action.PAUSE";
    public static final String ACTION_STOP = "com.vydrill.mobile.action.STOP";

    /** Extras used to publish the WebView's real playback state. */
    public static final String EXTRA_ACTIVE = "active";
    public static final String EXTRA_PLAYING = "playing";
    public static final String EXTRA_TITLE = "title";
    public static final String EXTRA_SESSION_ID = "session_id";
    public static final String EXTRA_POSITION_SECONDS = "position_seconds";

    /** Whether this process currently owns the playback foreground service. */
    private static volatile boolean running;

    private PowerManager.WakeLock wakeLock;
    private MediaSession mediaSession;
    private boolean playing;
    private boolean foreground;
    private String title = "VyDrill";
    private String sessionId = "";
    /**
     * The media position the WebView last reported, in seconds.
     *
     * <p>Android's media surfaces run their own clock from this value and
     * the playback rate, so the notification and the lock screen show the
     * time of the media that is actually playing instead of a counter stuck
     * at the beginning. {@link Double#NaN} means no position was reported.</p>
     */
    private double positionSeconds = Double.NaN;

    /** Whether the playback foreground service already exists in this process. */
    public static boolean isRunning() {
        return running;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
        createMediaSession();
        acquireWakeLock();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String acknowledgementId = intent == null
                ? null : intent.getStringExtra(NativeControlServer.EXTRA_SERVICE_START_ACK);
        if (intent != null) {
            String action = intent.getAction();
            if (ACTION_PLAY.equals(action)) {
                dispatchPlay();
                return START_NOT_STICKY;
            }
            if (ACTION_PAUSE.equals(action)) {
                dispatchPause();
                return START_NOT_STICKY;
            }
            if (ACTION_STOP.equals(action)) {
                dispatchStop();
                return START_NOT_STICKY;
            }

            playing = intent.getBooleanExtra(EXTRA_PLAYING, playing);
            String publishedSessionId = intent.getStringExtra(EXTRA_SESSION_ID);
            if (publishedSessionId != null && !publishedSessionId.equals(sessionId)) {
                sessionId = publishedSessionId;
                // A new media item must not inherit the previous item's
                // notification, MediaSession title or running clock.
                title = "VyDrill";
                positionSeconds = Double.NaN;
            }
            if (intent.hasExtra(EXTRA_POSITION_SECONDS)) {
                positionSeconds = intent.getDoubleExtra(EXTRA_POSITION_SECONDS, Double.NaN);
            }
            String publishedTitle = intent.getStringExtra(EXTRA_TITLE);
            if (publishedTitle != null) {
                String trimmed = publishedTitle.trim();
                title = trimmed.length() > 0 ? trimmed : "VyDrill";
            }
            boolean active = intent.getBooleanExtra(EXTRA_ACTIVE, false);
            if (!active) {
                stopPlaybackService();
                return START_NOT_STICKY;
            }
        }

        if (!foreground) {
            try {
                Notification notification = buildNotification();
                if (Build.VERSION.SDK_INT >= 29) {
                    startForeground(
                            NOTIFICATION_ID,
                            notification,
                            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                    );
                } else {
                    startForeground(NOTIFICATION_ID, notification);
                }
                foreground = true;
                running = true;
            } catch (RuntimeException exc) {
                // Android can refuse a foreground-service start when the app is
                // no longer eligible to start one.  Report that refusal to the
                // caller instead of claiming that background playback is
                // protected.
                Log.w(TAG, "Could not publish the playback notification.", exc);
                NativeControlServer.acknowledgeForegroundServiceStart(
                        acknowledgementId,
                        false,
                        "ANDROID_FOREGROUND_SERVICE_PUBLISH_FAILED",
                        "Android could not publish the playback foreground service: "
                                + String.valueOf(exc.getMessage()),
                        503
                );
                stopSelf(startId);
                return START_NOT_STICKY;
            }
        } else {
            notifyPlaybackState();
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
        updateMediaSession();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        VyDrillActivity.notePlaybackServiceStopped();
        releaseWakeLock();
        if (mediaSession != null) {
            mediaSession.setActive(false);
            mediaSession.release();
            mediaSession = null;
        }
        foreground = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    /** Keep the processor awake while media is being decoded in the background. */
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

    /** Release the processor wake lock when playback ends. */
    private void releaseWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        wakeLock = null;
    }

    /** Create the system media session used by the notification and system UI. */
    private void createMediaSession() {
        mediaSession = new MediaSession(this, "VyDrillPlayback");
        mediaSession.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                dispatchPlay();
            }

            @Override
            public void onPause() {
                dispatchPause();
            }

            @Override
            public void onStop() {
                dispatchStop();
            }
        });
        mediaSession.setFlags(
                MediaSession.FLAG_HANDLES_MEDIA_BUTTONS
                        | MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS
        );
        mediaSession.setSessionActivity(activityPendingIntent());
        mediaSession.setActive(true);
        updateMediaSession();
    }

    /** Publish the current title and transport state to Android. */
    private void updateMediaSession() {
        if (mediaSession == null) {
            return;
        }
        MediaMetadata metadata = new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                .build();
        mediaSession.setMetadata(metadata);

        PlaybackState state = new PlaybackState.Builder()
                .setActions(
                        PlaybackState.ACTION_PLAY
                                | PlaybackState.ACTION_PAUSE
                                | PlaybackState.ACTION_STOP
                                | PlaybackState.ACTION_PLAY_PAUSE
                )
                .setState(
                        playing
                                ? PlaybackState.STATE_PLAYING
                                : PlaybackState.STATE_PAUSED,
                        Double.isNaN(positionSeconds)
                                ? PlaybackState.PLAYBACK_POSITION_UNKNOWN
                                : (long) (positionSeconds * 1000.0),
                        playing ? 1.0f : 0.0f
                )
                .build();
        mediaSession.setPlaybackState(state);
        notifyPlaybackState();
    }

    /**
     * Audio focus belongs to Chromium's media element.
     *
     * <p>The WebView already participates in Android's audio-focus and
     * ducking protocol.  A second focus owner in this service races that
     * state machine: a transient loss can pause the element and make the
     * service disappear before focus returns.  The service therefore keeps
     * only the parts that Chromium cannot provide—the notification, media
     * session and process wake lock.</p>
     */

    /** Ask the WebView to start playing and wait for its real state report. */
    private void dispatchPlay() {
        VyDrillActivity.dispatchMediaCommand("play");
    }

    /** Ask the WebView to pause and wait for its real state report. */
    private void dispatchPause() {
        VyDrillActivity.dispatchMediaCommand("pause");
    }

    /** Stop the WebView media and release the foreground service. */
    private void dispatchStop() {
        playing = false;
        VyDrillActivity.dispatchMediaCommand("pause");
        stopPlaybackService();
    }

    /** Stop the foreground notification and this service. */
    private void stopPlaybackService() {
        playing = false;
        running = false;
        if (foreground) {
            stopForeground(true);
            foreground = false;
        }
        VyDrillActivity.notePlaybackServiceStopped();
        stopSelf();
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
                "Media playback",
                NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription("Keeps VyDrill playback running in the background.");
        channel.setSound(null, null);
        manager.createNotificationChannel(channel);
    }

    /** Update the foreground notification after a transport-state change. */
    private void notifyPlaybackState() {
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
        PendingIntent pendingIntent = activityPendingIntent();

        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        builder
                .setSmallIcon(android.R.drawable.ic_media_play)
                .setContentTitle(title)
                .setContentText(playing ? "Playing media" : "Media playback paused")
                .setContentIntent(pendingIntent)
                .setOngoing(playing)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_TRANSPORT)
                .setVisibility(Notification.VISIBILITY_PUBLIC);

        if (playing) {
            builder.addAction(
                    android.R.drawable.ic_media_pause,
                    "Pause",
                    servicePendingIntent(ACTION_PAUSE, 1)
            );
        } else {
            builder.addAction(
                    android.R.drawable.ic_media_play,
                    "Play",
                    servicePendingIntent(ACTION_PLAY, 2)
            );
        }
        builder.addAction(
                android.R.drawable.ic_menu_close_clear_cancel,
                "Stop",
                servicePendingIntent(ACTION_STOP, 3)
        );

        if (mediaSession != null) {
            builder.setStyle(
                    new Notification.MediaStyle()
                            .setMediaSession(mediaSession.getSessionToken())
                            .setShowActionsInCompactView(0, 1)
            );
        }
        return builder.build();
    }

    /** Build the pending intent that opens VyDrill from system media UI. */
    private PendingIntent activityPendingIntent() {
        Intent intent = new Intent(this, VyDrillActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getActivity(this, 0, intent, flags);
    }

    /** Build an immutable pending intent for one notification action. */
    private PendingIntent servicePendingIntent(String action, int requestCode) {
        Intent intent = new Intent(this, VyDrillService.class);
        intent.setAction(action);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getService(this, requestCode, intent, flags);
    }
}
