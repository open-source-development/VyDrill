# VyDrill for Android

The Android APKs are standalone builds of VyDrill. They reuse the
production React interface, the shared Python engine, the protected loopback
HTTP/SSE/media bridge, yt-dlp and yt-dlp-ejs rather than maintaining a second
mobile implementation.

A release produces one universal APK for every supported device and two
smaller, ARM-only APKs. `VyDrill.apk` remains a compatibility alias for the
current universal release.

## What is included

- the production frontend from
  `apps/desktop/shell/vydrill_desktop/static`, plus a compatibility bundle
  for Android WebViews older than Chromium 111;
- the shared `vydrill_engine` package, including integrated source search,
  Inspect, playback, downloads, conversion, queue, library, history,
  settings and diagnostics;
- `yt-dlp==2026.10.26`, `yt-dlp-ejs==0.8.0` and `certifi==2026.10.23`;
- an Android build of FFmpeg 8.0.1 and FFprobe;
- QuickJS-NG 0.18.0 for yt-dlp's JavaScript challenge solver;
- Android native document pickers, clipboard access, scoped-storage export,
  file open/share, Picture-in-Picture support and foreground playback.

The APK supports Android API 21 and newer. The release build targets API 36
and contains `armeabi-v7a`, `arm64-v8a`, `x86` and `x86_64` native code.

### The oldest supported phone: Android 5.0

**Android 5.0 (Lollipop, API 21) is the oldest phone VyDrill runs on.** Android
4.x — KitKat and anything older — cannot install the APK at all: the operating
system reads the package's `minSdkVersion` of 21 and refuses the file with a
parse error before it is ever unpacked. That refusal is the system's own
answer, not a broken download.

The floor is set by the runtime rather than by a preference:

- the bundled CPython 3.14, OpenSSL, FFmpeg and QuickJS builds are produced by
  the NDK for API 21 and newer;
- `Notification.MediaStyle`, the foreground playback service and the
  predictive-Back callback all require API 21 or newer;
- Android 4.x has no supported WebView that can run the interface: its
  Chromium is older than the ES5 bundle the compatibility build targets.

A phone that reports Android 4.x therefore needs a different application;
installing these files on it is not possible.

### The old interface on Android 5 and 6

Android 5 and 6 ship the Chromium 37 WebView, which understands neither CSS
grid (Chromium 57) nor the flexbox `gap` property (Chromium 84). The
compatibility bundle is therefore rewritten before it is shipped:

- every grid becomes a wrapping flex row whose children share the row in the
  same proportions as the grid's columns;
- every `gap` becomes the margins the old engine understands, with the
  direction of the container deciding whether the spacing runs sideways or
  downwards;
- container queries become ordinary width media queries, so the wide layouts
  are no longer lost on the old phone;
- modern units and functions that Chromium 37 cannot parse are rewritten into
  values it can.

The build fails if any grid, `gap` or container query survives the rewrite, so
an old phone can never receive a half-rendered page.

### Screen orientation

The Activity follows the device's orientation for the whole interface. While
a video is in native fullscreen the window is forced into landscape, because
a portrait fullscreen video wastes most of the screen and leaves the system
bars in the picture. Leaving fullscreen restores the orientation the user had
chosen before.

### WebView compatibility

Android's WebView is updated independently of the operating system. VyDrill
therefore serves the modern Vite interface only to Chromium 111 and newer.
Chromium 111 is the first release with every CSS feature used by the modern
bundle, including `color-mix()`. Android 11 (API 30) and older always receive
the compatibility bundle. On API 31 and newer, a WebView receives the modern
bundle only when its user agent reports Chrome or Chromium 111 or later; an
older or unidentified engine receives the compatibility bundle rather than a
partly rendered page.

Old WebViews also receive a progressive, conservative H.264/AAC MP4 for
Stream playback (at most 360p and 30 frames) rather than the fragmented MP4
and Media Source feed used by current WebViews. Music-only playback is
prepared as progressive AAC in an MP4 container as well, so Chromium 37 never
receives a source Opus/WebM track that it may not decode. Current WebViews
negotiate the source's actual H.264 profile and fall back to a generic MP4
media source when an explicit codec string is rejected.

### Android playback defaults

Android playback starts with a bounded, phone-friendly stream instead of the
source's highest quality. VyDrill targets at most 720p and 30 frames and
prefers a progressive H.264 stream that can be copied without re-encoding the
picture. This avoids the long startup caused by decoding and transcoding a
4K/60 source.

The limits are preferences rather than hard refusals: if the source offers no
stream within them, VyDrill uses the best available stream instead of
failing to play. The quality list still exposes every discovered format, so
the user can explicitly select a 4K or 60-frame stream when desired. Desktop
playback retains its existing quality-selection behavior.

### Safe areas, fullscreen and Picture-in-Picture

The Activity draws the WebView edge to edge. Android's system-bar,
display-cutout and keyboard insets are applied as padding on a root
container around the WebView rather than as padding on the WebView itself.
This keeps fixed controls and the media element clear of the system UI
without changing the page viewport or the video's own layout box. The
padding is removed while native fullscreen or Activity Picture-in-Picture
is active.

Fullscreen uses Android's native window API: `WindowInsetsController` on
API 30 and newer, with the legacy system-UI flags on older releases. The
hardware Back button leaves fullscreen before it reaches the rest of the
application. On Android 13 and newer, VyDrill registers Android's predictive
Back callback only while fullscreen or a real WebView history entry needs
interception. At the root page Android keeps its normal Back behaviour;
Android 12 and older retain VyDrill's legacy double-tap root-Back path.

The WebView also implements the HTML5 fullscreen contract through
`WebChromeClient.onShowCustomView`. When the interface's browser-API
fallback calls `requestFullscreen()`, the custom view Android hands over is
shown over the whole window with the system bars hidden, instead of doing
nothing. Back leaves that fullscreen first, and the captured WebView
console messages are shown in the startup dialog when the interface fails
to render.

On the first launch after installation the application asks once for the
permissions its features need: notifications on Android 13 and newer (the
media notification behind background playback), and the legacy storage
grant on Android 9 and older (a public-Downloads export). Everything else —
MediaStore on Android 10+, Storage Access Framework trees — needs no
runtime permission.

Picture-in-Picture uses the browser API when the WebView provides a
reliable implementation. If neither browser API works—including when a
WebView exposes the standard method but rejects the request—it falls back to
the Android Activity's Picture-in-Picture window on API 24 and newer,
provided the device declares the Picture-in-Picture system feature. The
native request waits for Android's `onPictureInPictureModeChanged` callback
and reports the confirmed
state to the interface. API 21–23 devices report the capability as
unavailable rather than presenting a control that cannot work.

### Background playback and downloads

The WebView reports the media element's real playing, paused and stopped
state to a `mediaPlayback` foreground service. Chromium's media element owns
playback audio focus; the native service owns Android's media session,
transport notification and partial wake lock. Its notification controls are
sent back to the WebView's one media element.
The service is started from a real playback event rather than from the
number of open engine sessions, so changing or closing one stream cannot
leave a stale background-playback notification behind. The media WebView is
retained separately from the visible Activity, so Android may destroy that
Activity while the foreground service continues without making the
notification's play and pause controls unusable.

Downloads use a separate `dataSync` foreground service. It begins when a
job is queued or running and ends only after the last queued, downloading,
processing or verifying job has completed, failed or been cancelled. The
service is separate from media playback so an active download cannot keep a
stale media notification alive, and playback cannot keep a completed
download's notification alive.

The native endpoint does not report either foreground service as started
until Android has accepted its real `startForeground()` publication. A
refused, ineligible or timed-out start returns a stable error code with
retry guidance and diagnostic details, allowing the next lifecycle event to
retry instead of leaving an unprotected transfer behind. Android 15
data-sync expirations are reported as monotonic event ids, so every later
foreground-service timeout remains observable.

#### The gap between two tracks

A playlist moves from one track to the next through a short gap in which the
ended track releases the service before the next one has opened. If the
screen went dark in that gap, the WebView was suspended precisely while the
next track was being opened, and the transition failed with a fetch error
instead of continuing.

The Activity therefore keeps the view tree reported as visible for thirty
seconds after the playback service goes away. The window is long enough to
bridge the transition and short enough that a user who really stopped the
playback loses nothing: a hidden, paused page costs almost nothing for half
a minute.

On Android 13 and newer, VyDrill asks for notification permission when the
first foreground operation needs it. Denial does not stop either operation;
it only prevents the system notification from being shown. Legacy public
Downloads access is requested only on Android 6–9, when that permission is
actually needed. Android 10 and newer use MediaStore or the folder the user
selected with the system picker.

### Phone navigation

At widths below 768 px, the interface uses a fixed five-column bottom bar
with Dashboard, Downloader, Stream and Playlist, followed by **More**. The
**More** panel contains Queue, Converter, Media Library, History, Settings,
Diagnostics and Terms & Legal. This keeps the common actions visible without
a cramped horizontal scroller. The compact header uses a fixed-width brand
mark and lets the current screen title shrink without overlapping it.

### Android 5–7 OpenSSL compatibility

The bundled OpenSSL build is adjusted for the oldest supported Android
linkers. It does not export ELF symbol versions, which Android supports only
from API 23, and it is packaged as `libcrypto.vydrill.so` and
`libssl.vydrill.so`. Android 5–7 ship private libraries named `libcrypto.so`
and `libssl.so`; before linker namespaces existed, those platform libraries
could be substituted for the application copies and cause an incompatible
BoringSSL implementation to be loaded. The unique names and explicit load
order keep every supported Android release on VyDrill's bundled OpenSSL build.

### Android 5–6 Python linker compatibility

Android API 21 and 22 load shared objects from an application's data
directory in a linker namespace that cannot resolve the application copy of
`libpython`. Python extensions in the bundled CPython runtime therefore fail
with missing `libpython` or Python symbol errors. `PythonExtensionLoader`
loads the core and site-package extension modules through Android's Java
classloader before Python starts, placing them in the same namespace as the
bundled interpreter.

CPython 3.14's `ctypes` module separately reopens `libpython` by SONAME. On
API 21/22 the Android loader supplies the runtime's absolute path, and the
local `python3` recipe makes `ctypes` consume it when generating
`stdlib.zip`. Newer Android versions retain the standard SONAME-based
behavior.

### HTTPS trust roots

Android's system CA store is not exposed in the PEM layout expected by the
bundled OpenSSL, and OpenSSL has no compiled-in CA file on Android. The APK
therefore carries Mozilla's `certifi==2026.10.23` trust bundle and points
CPython, yt-dlp and FFmpeg at it before the engine starts. HTTPS certificate
verification therefore behaves the same on every supported Android release.

## Build

Prerequisites:

- Android SDK platform 36 and NDK r28c;
- Temurin/JDK 17;
- CMake and Ninja;
- python-for-android 2026.5.9.

The checked-in build script uses the provisioned tool locations on this
machine. Point it at your Android SDK with `ANDROID_SDK_ROOT` (or
`ANDROID_HOME`):

```bash
export ANDROID_SDK_ROOT="$HOME/Android/Sdk"
./apps/Mobile_apk/build.sh
```

The default build includes all four supported ABIs and publishes:

```text
apps/Mobile_apk/VyDrill-1.0.0-universal.apk
apps/Mobile_apk/VyDrill-1.0.0-arm64-v8a.apk
apps/Mobile_apk/VyDrill-1.0.0-armeabi-v7a.apk
apps/Mobile_apk/VyDrill.apk
apps/Mobile_apk/SHA256SUMS
```

`VyDrill.apk` is a copy of the universal APK. The ARM-only files are derived
from that same universal build by removing the other ABIs' native library
directories; CPython, OpenSSL, FFmpeg, FFprobe, QuickJS, SQLite, the Python
packages, resources and application code remain present in every variant.

A single-ABI build is useful for local debugging and does not publish the
ARM-only release files:

```bash
VYDRILL_ANDROID_ARCH=arm64-v8a ./apps/Mobile_apk/build.sh
```

The script stages the current backend and both frontend bundles under
`apps/Mobile_apk/.build/python`, invokes python-for-android's `webview`
bootstrap and applies `p4a_hook.py`. Before replacing the published release,
it verifies every APK's signature, ZIP alignment, ABI set and required native
components.

## The YouTube player

VyDrill also ships a second application: a player for YouTube alone. It is
built from the same sources and carries the same interface, the same music
mode, the same Picture-in-Picture window, the same background playback, the
same fullscreen, the same enhanced sound and the same 128–640 kbps audio
choice, and it adds the YouTube quality ladder — 144p, 240p, 360p, 480p,
720p, 1080p, 2K and 4K — and playback speeds from half speed to ten times.

It is a separate application rather than a hidden switch:

- its package is `com.vydrill.youtube`, so it installs beside the full
  application and neither one replaces the other;
- its own Java sources carry that package, so the provider's authority and
  the service's intents cannot collide with the full application's;
- its engine is composed with YouTube alone, so a link to any other site is
  refused with a clear message instead of being opened by an extractor the
  user never asked for;
- it opens on the player rather than on the dashboard.

The player carries four screens and nothing else: the player, the settings,
the diagnostics and the terms. The dashboard, the downloader, the playlists,
the queue, the converter, the library and the history are not part of it,
and the player screen itself is kept short — the formats, the audio
options and the controls, without the explanations.

### The music studio

The YouTube player also carries the music studio, which is the DJ desk and
the practice room described in `docs/MUSIC_STUDIO.md`:

- the **deck** — the speed, the key lock (the tempo changes and the pitch
  stays), the beat sync, the loop, the cue points, the crossfade, the
  equaliser, the filters and the master level;
- the **studio** — the recording read into the player: its waveform, its
  tempo, its key, its chords, its melody, and the four families of sound
  it is made of — the voice, the drums, the bass and the other instruments
  — each on its own fader;
- the **practice** — the ear training, the rhythm training with a
  metronome, and the vocal practice, which listens to the microphone and
  compares the voice with the melody.

`docs/MUSIC_STUDIO.md` says how each part works and what is still to come.

```bash
VYDRILL_APP_MODE=youtube ./apps/Mobile_apk/build.sh
```

The build publishes:

```text
apps/Mobile_apk/VyDrill-YouTube-1.0.0-universal.apk
apps/Mobile_apk/VyDrill-YouTube-1.0.0-arm64-v8a.apk
apps/Mobile_apk/VyDrill-YouTube-1.0.0-armeabi-v7a.apk
apps/Mobile_apk/VyDrill-YouTube.apk
apps/Mobile_apk/SHA256SUMS-youtube
```

Both applications are signed with the same release key, so the same signer
covers both files.

## Release signing

The script creates a local release keystore at
`signing/vydrill-release.keystore` when it does not exist. The default alias
is `vydrill`; the keystore password is never stored in this repository. Set
`VYDRILL_RELEASE_PASSWORD` to use an existing keystore, or run the script
interactively and it will prompt for the password without echoing it. Use
`VYDRILL_RELEASE_ALIAS` to select a different key alias.

## Android storage model

Modern Android does not allow an application to write freely to the public
Downloads directory. VyDrill therefore writes every media file into
app-owned storage first, verifies it with FFprobe, and then exports the
verified result:

- Android 10 and newer use `MediaStore.Downloads`;
- Android 6–9 use the public Downloads directory after the user grants the
  legacy write permission;
- a folder chosen with Android's folder picker is exported through the
  Storage Access Framework.

The app-owned copy remains the source of truth for the library and can be
opened or shared through a read-only `content://` provider.

## Native integration

`VyDrillActivity` extends python-for-android's `PythonActivity`. It starts a
small token-protected loopback endpoint for the operating-system features
that Python cannot invoke directly. The endpoint is bound to an ephemeral
`127.0.0.1` port; its random secret is stored in app-private storage and
injected into the Python process before startup.
