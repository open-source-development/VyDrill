# VyDrill 1.0.0

**From Stream to Storage** — a local-first desktop media acquisition and
processing application for Linux, Windows and macOS, plus Android builds of
the same engine.

VyDrill turns a stream into a file you own: it acquires media with
`yt-dlp`, processes it with FFmpeg, verifies the result and keeps it in a
searchable library. It runs entirely on your machine — there is no account,
no cloud backend and no telemetry.

---

## Downloads

### Linux

| Artefact | Architecture | Notes |
|---|---|---|
| `vydrill-1.0.0-linux-amd64.deb` | x86-64 | Debian/Ubuntu package, GPG-signed |
| `vydrill-1.0.0-linux-amd64.tar.xz` | x86-64 | Portable archive, GPG-signed |
| `vydrill-1.0.0-linux-i386.deb` | i386 | Debian/Ubuntu package, GPG-signed |
| `vydrill-1.0.0-linux-i386.tar.xz` | i386 | Portable archive, GPG-signed |

### Windows

| Artefact | Architecture | Notes |
|---|---|---|
| `vydrill-1.0.0-windows-amd64.msi` | x86-64 | Installer, Authenticode-signed |
| `vydrill-1.0.0-windows-amd64.tar.xz` | x86-64 | Portable archive, GPG-signed |
| `vydrill-1.0.0-windows-i386.msi` | i386 | Installer, Authenticode-signed |
| `vydrill-1.0.0-windows-i386.tar.xz` | i386 | Portable archive, GPG-signed |

### Android

| Artefact | Package | Notes |
|---|---|---|
| `VyDrill-1.0.0-universal.apk` | `com.vydrill.mobile` | arm64-v8a, armeabi-v7a, x86, x86_64 |
| `VyDrill-1.0.0-arm64-v8a.apk` | `com.vydrill.mobile` | arm64-v8a only |
| `VyDrill-1.0.0-armeabi-v7a.apk` | `com.vydrill.mobile` | armeabi-v7a only |
| `VyDrill.apk` | `com.vydrill.mobile` | Stable name for the universal build |
| `VyDrill-YouTube-1.0.0-universal.apk` | `com.vydrill.youtube` | arm64-v8a, armeabi-v7a, x86, x86_64 |
| `VyDrill-YouTube-1.0.0-arm64-v8a.apk` | `com.vydrill.youtube` | arm64-v8a only |
| `VyDrill-YouTube-1.0.0-armeabi-v7a.apk` | `com.vydrill.youtube` | armeabi-v7a only |
| `VyDrill-YouTube.apk` | `com.vydrill.youtube` | Stable name for the universal build |

`VyDrill.apk` and `VyDrill-YouTube.apk` are byte-identical copies of the
corresponding universal builds; they are published so that a download URL
does not have to change with every release.

### macOS

The macOS `.app` and `.dmg` are built on a macOS host with a Developer ID
Application certificate and are notarised before publication. They are not
part of this release; see [`BUILD_MACOS_RUNBOOK.md`](https://github.com/open-source-development/VyDrill/blob/main/BUILD_MACOS_RUNBOOK.md)
for the procedure.

---

## Verification

Every artefact is listed in `SHA256SUMS`, and that manifest is signed with
the release GPG key.

```bash
# 1. import the public signing key
gpg --import certs/vydrill-release-signing-key.asc

# 2. verify the manifest signature
gpg --verify SHA256SUMS.asc SHA256SUMS

# 3. verify every artefact against the manifest
sha256sum -c SHA256SUMS
```

The `.deb` packages additionally carry a `dpkg-sig` signature, and the
`.msi` installers carry an Authenticode signature with an RFC 3161
timestamp.

> The Authenticode certificate is **self-signed** for this release, so
> Windows will report the signature as *untrusted* until it chains to a
> public certificate authority. The public certificate is published as
> [`certs/codesign.crt`](https://github.com/open-source-development/VyDrill/blob/main/certs/codesign.crt)
> in the repository, which is enough to verify the signature with
> `osslsigncode verify -CAfile`. The Android APKs are signed with the
> release key and carry the v1 and v2 signature schemes.

---

## What is in this release

- **Acquisition** — a universal source adapter over `yt-dlp`, with playlists
  that own their children, a retry that skips what already completed, and a
  URL policy that refuses anything but HTTP(S) sources.
- **Processing** — FFmpeg and FFprobe wrappers, a runtime capability probe
  so the interface only offers formats the installed build can actually
  encode and mux, and an output verifier that checks existence, size,
  streams and duration drift before a file is published.
- **The music studio** — a DJ desk with speed, key lock, beat sync, looping,
  cue points, crossfade, equaliser and filters, plus a tempo, key, chord and
  melody analysis of the track.
- **A local-first shell** — the React interface is served over a loopback
  bridge and wrapped in the operating system's own web view (WebView2,
  WKWebView or WebKitGTK). The same interface opens in a browser on the same
  machine; both are clients of the same Python process.
- **Self-contained installers** — every desktop bundle carries the Python
  runtime, every dependency, the JavaScript runtime and FFmpeg, so no
  system Python is required on the target machine.

---

## Sources

The full source is in this repository, under the VyDrill Educational Use
Licence. See [`LICENSE`](https://github.com/open-source-development/VyDrill/blob/main/LICENSE), [`README.md`](https://github.com/open-source-development/VyDrill/blob/main/README.md)
and [`docs/ARCHITECTURE.md`](https://github.com/open-source-development/VyDrill/blob/main/docs/ARCHITECTURE.md).
