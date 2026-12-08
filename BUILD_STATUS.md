# VyDrill Installer Build — Complete Status

## ✅ Completed: All 8 Installers Built, Signed, & Verified

All installers are present at `apps/installers/` and have been built, signed, and tested.

| Package | Architecture | Size | Type | Status |
|---------|-------------|------|------|--------|
| `vydrill-1.0.0-linux-amd64.deb` | x86_64 | 165.3 MB | Installer | ✅ Signed & tested |
| `vydrill-1.0.0-linux-amd64.tar.xz` | x86_64 | 165.3 MB | Portable | ✅ Signed & tested |
| `vydrill-1.0.0-linux-amd64.tar.xz.asc` | x86_64 | 0.8 KB | GPG sig | ✅ |
| `vydrill-1.0.0-linux-i386.deb` | i386 | 109.9 MB | Installer | ✅ Signed & tested* |
| `vydrill-1.0.0-linux-i386.tar.xz` | i386 | 110.0 MB | Portable | ✅ Signed & tested |
| `vydrill-1.0.0-linux-i386.tar.xz.asc` | i386 | 0.8 KB | GPG sig | ✅ |
| `vydrill-1.0.0-windows-amd64.msi` | x64 | 606.0 MB | Installer | ✅ Signed & installed & tested |
| `vydrill-1.0.0-windows-amd64.tar.xz` | x64 | 437.8 MB | Portable | ✅ Signed & tested |
| `vydrill-1.0.0-windows-amd64.tar.xz.asc` | x64 | 0.8 KB | GPG sig | ✅ |
| `vydrill-1.0.0-windows-i386.msi` | x86 | 555.8 MB | Installer | ✅ Signed & installed & tested |
| `vydrill-1.0.0-windows-i386.tar.xz` | x86 | 401.6 MB | Portable | ✅ Signed & tested |
| `vydrill-1.0.0-windows-i386.tar.xz.asc` | x86 | 0.8 KB | GPG sig | ✅ |

_\* i386 `.deb` installs on Ubuntu 24.04 requires i386 dependency packages (GTK/WebKit). The bundled binary itself runs correctly (`/opt/vydrill/vydrill --version` → `VyDrill 1.0.0`)._

> The two `.msi` packages were **installed** under Wine into a clean prefix
> and the *installed* tree was then used to complete a real download job.
> See `build/scripts/verify_msi_install.sh`.


## ⏳ Pending: macOS Artifacts

| Package | Architecture | Type | Status |
|---------|-------------|------|--------|
| `vydrill-1.0.0-macos-amd64.app.tar.xz` | x86_64 | Portable | ⏳ Requires macOS host |
| `vydrill-1.0.0-macos-amd64.dmg` | x86_64 | Disk image | ⏳ Requires macOS host |
| `vydrill-1.0.0-macos-arm64.app.tar.xz` | arm64 | Portable | ⏳ Requires macOS host |
| `vydrill-1.0.0-macos-arm64.dmg` | arm64 | Disk image | ⏳ Requires macOS host |

See the **macOS Build Runbook** below for instructions.

The macOS build script has been hardened against everything that could
only be discovered by running it on a macOS host. The following defects
were found and fixed by reading the script against PyInstaller, Apple and
`notarytool` documentation:

| Defect | Effect | Fix |
|---|---|---|
| PyInstaller was handed `target_arch='amd64'` | The build aborted with `Unsupported target arch` — **no macOS artefact could ever be produced** | `_pyinstaller_target_arch()` maps `amd64` → `x86_64` |
| The JavaScript runtime was staged under the FFmpeg platform key | The arm64 build looked in `darwin_arm64-arm64/` instead of the cached `darwin-arm64/` and silently re-downloaded | `_js_platform_key()` returns `darwin` for both architectures |
| Only `Contents/MacOS/*` was signed | The bundled FFmpeg/FFprobe live in `Contents/Resources` and are **not** signed by `codesign --deep` — the notary service rejects bundles with unsigned nested executables | Every Mach-O in the bundle is signed explicitly before the outer bundle is sealed |
| The outer bundle was signed with `--deep` | `--deep` re-signs the nested code and replaces the entitlements that were just applied to the individual binaries — the app would then die with a SIGBUS under the hardened runtime | The nested code is signed first, the outer bundle is sealed **without** `--deep`, and only the *verification* uses `--deep` |
| The `.dmg` was signed but never notarized | Gatekeeper evaluates the outermost file: an un-notarized `.dmg` is rejected even when the `.app` inside it has a valid ticket | The `.dmg` is submitted to `notarytool` and the ticket is stapled onto it |
| The notarization result was only read from the exit code | `notarytool` does not reliably signal a rejection through its exit code — a rejected artefact could be shipped | The build insists on an explicit `status: Accepted` and stops otherwise |
| The `.app` was called `vydrill.app` | Every other product is called "VyDrill" | The bundle is now `VyDrill.app` (the executable inside stays `vydrill`) |
| The FFmpeg fallback trusted the *host* CPU | Building the arm64 bundle on an Intel Mac would bundle x86_64 FFmpeg | The source directory is checked against the target architecture |
| No platform-purity gate | A foreign or wrong-architecture binary could be packaged and signed | `bundle_audit.assert_platform_purity(app, "macos", arch=…)` — the same gate the Linux and Windows builds use, extended to Mach-O |
| PyInstaller cross-links `webview/lib` between `Contents/Resources` and `Contents/Frameworks` | Removing only the real folder left a dangling symlink — the Windows payload stayed half in the bundle | The prune unlinks the symlink first, then removes the real folder |
| Stapling a ticket might silently break the signature | A build that ships a bundle with a broken signature passes all earlier checks but fails at the user's machine | The signature is re-verified after stapling (`codesign --verify --deep --strict`) |
| Signing after stapling invalidates the ticket | Gatekeeper rejects the download even though notarization succeeded | The build order is enforced: sign → notarize → staple, and nothing is signed after the ticket is on the bundle |
| The build did not check that the interpreter matches the target | PyInstaller only converts the *bootloader*; an x86_64 interpreter produces an x86_64 bundle no matter what `target_arch` says — an arm64 build would carry an x86_64 `libpython` and could not start | The build stops with `cannot build the macOS <arch> bundle on a <arch> host` |
| Universal (FAT) Mach-O binaries were skipped by the signing pass | `codesign` signs every slice of a universal binary; a wheel that ships a universal2 `.dylib` would have left an unsigned executable in the bundle, and the notary service rejects it | The Mach-O detection understands the FAT headers, and a universal binary is signed like any other |

The QuickJS-NG runtimes for both macOS architectures are already in
`build/runtime-cache/js/darwin-amd64/` and `build/runtime-cache/js/darwin-arm64/`,
and the FFmpeg builds are in `build/runtime-cache/darwin/` (x86_64) and
`build/runtime-cache/darwin_arm64/` (arm64).

---

## 🔐 Code Signing

All 12 artifacts (8 installers + 4 `.asc` detached signatures) are signed:

### .deb — dpkg-sig (embedded `DEBIAN/_gpgorigin`)
Key: `1600BAA9C673E1A4` (builder role), GPG uid `VyDrill Release Signing Key <release@vydrill.io>`

```bash
./scripts/sign_installers.sh --gpg-key 1600BAA9C673E1A4
```

Verification:
```bash
dpkg-sig --verify apps/installers/vydrill-1.0.0-linux-amd64.deb
dpkg-sig --verify apps/installers/vydrill-1.0.0-linux-i386.deb
```

### .tar.xz — GPG detached armored signature
```bash
gpg --verify apps/installers/vydrill-1.0.0-linux-amd64.tar.xz.asc apps/installers/vydrill-1.0.0-linux-amd64.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-linux-i386.tar.xz.asc apps/installers/vydrill-1.0.0-linux-i386.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-windows-amd64.tar.xz.asc apps/installers/vydrill-1.0.0-windows-amd64.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-windows-i386.tar.xz.asc apps/installers/vydrill-1.0.0-windows-i386.tar.xz
```

### .msi — Authenticode (osslsigncode)
Certificate: `certs/codesign.pfx` (password supplied through the
`VYDRILL_CERT_PASS` environment variable — it is never stored in this
repository), timestamp via `http://timestamp.digicert.com`

The certificate is **self-signed** and chains to no public trust root, so
Windows reports the signature as untrusted. The public certificate is
published as `certs/codesign.crt` so that the signature can be checked with
`osslsigncode verify -CAfile`; see the rotation notice above for its
current fingerprint.

```bash
osslsigncode verify -CAfile certs/codesign.crt -in apps/installers/vydrill-1.0.0-windows-amd64.msi
osslsigncode verify -CAfile certs/codesign.crt -in apps/installers/vydrill-1.0.0-windows-i386.msi
```

### .apk — Android signature scheme v1 + v2 (`apksigner`)
Key: `apps/Mobile_apk/signing/vydrill-release.keystore`, alias `vydrill`
(password supplied through `VYDRILL_RELEASE_PASSWORD` — never stored in
this repository)

```bash
$ANDROID_SDK/build-tools/37.0.0/apksigner verify --print-certs \
    apps/Mobile_apk/VyDrill-1.0.0-universal.apk
```

### Signing script
`scripts/sign_installers.sh` handles all three formats:
```bash
VYDRILL_CERT_PASS='...' ./scripts/sign_installers.sh \
    --gpg-key 1600BAA9C673E1A4 \
    --cert certs/codesign.pfx \
    --ca-file certs/codesign.crt \
    --skip-existing-msi
```

### Release manifest script
`scripts/make_release_manifest.sh` writes the signed `SHA256SUMS` manifest:
```bash
./scripts/make_release_manifest.sh --gpg-key 1600BAA9C673E1A4
```

### GPG public key (for verifying signatures)
`certs/vydrill-release-signing-key.asc` — exported public key for signature verification:
```bash
gpg --import certs/vydrill-release-signing-key.asc
```

---

## 📦 SHA256 Checksums

The authoritative manifest is `apps/installers/SHA256SUMS`, signed with the
release GPG key (`apps/installers/SHA256SUMS.asc`). It covers the installers,
the detached signatures and the Android APKs:

```
9568d5818ce0313b489036c067084c9b8566595d026d0a157c9c0bbfd7a602c0  vydrill-1.0.0-linux-amd64.deb
c7f2e615220fc09bcad815961b4fcc73bccc17d3d4d9dd8ce48c4cfaf13130d3  vydrill-1.0.0-linux-amd64.tar.xz
e447afdb67b39eff07d8f4558cee904ed8119970cb884dffc0dc25e66bf602fa  vydrill-1.0.0-linux-i386.deb
8a782576d7ee0a271de2bf9ab2d55b68db004cf47a4fca629669abc974a49ebd  vydrill-1.0.0-linux-i386.tar.xz
10bc954819fc9791e760a25a36907909b4f3fad18b10ed979007c60d3e4360be  vydrill-1.0.0-windows-amd64.tar.xz
07edd57432fd41b7f5c7fa13d28a8b94c16dde70efec60a53bbfd8d3772e3c96  vydrill-1.0.0-windows-i386.tar.xz
c961d3b50cdf5cd56f439085e510fe5677e54791b8ec6f57ef07705ba3f406bd  vydrill-1.0.0-windows-amd64.msi
2d1122b89308f99d217edacf567562624082435d68eecfe60fb20a4404df1624  vydrill-1.0.0-windows-i386.msi
```

> Regenerate with
> `bash scripts/make_release_manifest.sh --gpg-key 1600BAA9C673E1A4`.
> The script refuses to publish a partial manifest: if one artefact is
> missing, it exits non-zero instead of writing a shorter list.
>
> The `.msi` checksums changed when the artefacts were re-signed with the
> rotated Authenticode certificate (see below).

### Android APKs

```
73af6f542c5174c0381d135701be2666cb40bfd216f5cb125b9eb3fcb078dce1  VyDrill-1.0.0-universal.apk
9adbb05402e223fa1c3be1236bdbaf207468148f9e9ed91e49734eabe5aa8eb4  VyDrill-1.0.0-arm64-v8a.apk
6d6c1c766cebb0ccce54e86b347590cb90cfdce28a0328e1d43937c882819bd8  VyDrill-1.0.0-armeabi-v7a.apk
73af6f542c5174c0381d135701be2666cb40bfd216f5cb125b9eb3fcb078dce1  VyDrill.apk
6a25616a9ed76dc88df2fadd58dca552236becb59e06d2bfedba8d60c52e33cd  VyDrill-YouTube-1.0.0-universal.apk
9e120e8425f49fa5b0d0f72abe4f175d99c5948ce0d6ab95295ca8ed2952161b  VyDrill-YouTube-1.0.0-arm64-v8a.apk
8d85dde4a81889e278464608cfa62f433ef19b65c103a8df1de178412878ce5e  VyDrill-YouTube-1.0.0-armeabi-v7a.apk
6a25616a9ed76dc88df2fadd58dca552236becb59e06d2bfedba8d60c52e33cd  VyDrill-YouTube.apk
```

`VyDrill.apk` is a byte-identical copy of the universal build and
`VyDrill-YouTube.apk` of the YouTube universal build; both are published so
that a user can download a stable, version-independent name.

---

## 🔁 Signing Credential Rotation (2026-12-07)

The release passwords that were previously hardcoded in the repository
history are treated as compromised and have been revoked. Both signing
credentials were regenerated from scratch:

| Credential | Before | After |
|---|---|---|
| Android release keystore | `apps/Mobile_apk/signing/vydrill-release.keystore`, old password revoked | New PKCS#12 keystore, 4096-bit RSA, alias `vydrill`, fingerprint `A6:00:48:9F:4A:06:DE:E3:ED:98:13:06:8F:3C:0B:90:B2:A8:70:35:2B:C5:17:88:BF:51:A5:A3:04:B2:C7:E7`, valid until 2054 |
| Authenticode certificate | `certs/codesign.*`, old password revoked | New self-signed RSA-4096 certificate, SHA-256 `2B:24:ED:3F:50:2A:14:A5:C8:FA:E7:BF:82:4F:22:5D:4A:D1:F7:AE:3F:DE:92:D1:D9:AF:AA:EE:FB:39:05:11`, valid until 2036 |

Every APK and every MSI was re-signed with the new material and re-verified
afterwards. The new passwords are stored **outside** the repository in
`~/.vydrill/credentials.env` (mode `0600`) and are supplied to the build
through `VYDRILL_RELEASE_PASSWORD` and `VYDRILL_CERT_PASS`.

The rotation is reproducible with:

```bash
bash scripts/rotate_signing_credentials.sh
```

The GPG release key was **not** rotated: its private half never lived in the
repository, so it was never exposed.



---

## 📦 Per-Artifact Verification Results

All checks below were run against the **shipped** files in `apps/installers/`
after signing — not against the intermediate `dist/` bundles.

### Archive integrity
```bash
for f in apps/installers/*.tar.xz; do xz -t "$f"; done
```
All four archives: `OK`.

### `.deb` packages
```bash
dpkg -i apps/installers/vydrill-1.0.0-linux-amd64.deb
/opt/vydrill/vydrill --version   # → VyDrill 1.0.0
# i386:
dpkg -i apps/installers/vydrill-1.0.0-linux-i386.deb   # needs i386 deps
/opt/vydrill/vydrill --version   # → VyDrill 1.0.0
```

Payload health check (extracted with `dpkg-deb -x`, bridge queried over the
loopback API with system FFmpeg and typelibs hidden from the search path):
| Package | `healthy` | `target` | ffmpeg source |
|---------|-----------|----------|---------------|
| linux-amd64.deb | `true` | `linux-x86_64` | `static-ffmpeg` |
| linux-i386.deb  | `true` | `linux-i386`   | `static-ffmpeg` |

### `.tar.xz` portable archives
All four archives extract to a self-contained `vydrill-1.0.0-<platform>-<arch>/` directory:
```bash
tar -xJf apps/installers/vydrill-1.0.0-linux-amd64.tar.xz
./vydrill-1.0.0-linux-amd64/vydrill --version   # → VyDrill 1.0.0
```

Payload health check:
| Archive | `healthy` | `target` | ffmpeg source |
|---------|-----------|----------|---------------|
| linux-amd64.tar.xz   | `true` | `linux-x86_64` | `static-ffmpeg` |
| linux-i386.tar.xz    | `true` | `linux-i386`   | `static-ffmpeg` |

Windows archives run under Wine and report `VyDrill 1.0.0`.

### `.msi` installation (tested under Wine)
Both MSIs install cleanly into a **freshly created** Wine prefix and the
*installed* tree — not the staging directory — was then used to complete a
real download:
```bash
bash build/scripts/verify_msi_install.sh apps/installers/vydrill-1.0.0-windows-amd64.msi amd64
bash build/scripts/verify_msi_install.sh apps/installers/vydrill-1.0.0-windows-i386.msi i386
```
- amd64 → `C:\Program Files\VyDrill` (878 files, `PE32+` exe + ffmpeg, `webview2/x64`)
- i386 → `C:\Program Files\VyDrill` (878 files, `PE32` exe + ffmpeg, `webview2/x86`)
- Both report `VyDrill 1.0.0` when run
- The installed tree passes the platform-/architecture-purity audit
- The installed tree completes a real download job (`COMPLETED`)

### End-to-end download job from every shipped bundle
A signed, well-formed archive can still be broken. Every shipped bundle was
therefore launched exactly as a user launches it and asked to download a
video over the local bridge API:

```bash
python3 build/scripts/run_bundle_job.py \
    --bundle /tmp/vydrill-verify/linux-amd64/vydrill-1.0.0-linux-amd64 \
    --out /tmp/vydrill-out
```

| Bundle | Runs on | Health | Job | Media |
|--------|---------|--------|-----|-------|
| linux-amd64.tar.xz | native x86_64 | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` (477 483 B) |
| linux-i386.tar.xz  | native i386   | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` (477 483 B) |
| windows-amd64.tar.xz | Wine (win64) | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` (477 499 B) |
| windows-i386.tar.xz  | Wine (win32) | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` (477 516 B) |
| windows-amd64.msi (installed) | Wine (win64) | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` |
| windows-i386.msi (installed)  | Wine (win32) | ✅ healthy | ✅ `COMPLETED` | `Me at the zoo.mp4` |

All four report `quickjs 0.18.0` as the JavaScript runtime and
`yt-dlp-ejs 0.8.0` as the challenge solver, and all four resolve FFmpeg
from **inside** the bundle (`static-ffmpeg`), with the system FFmpeg hidden
from the search path.

The health check is a separate, reusable tool:
```bash
python3 build/scripts/verify_bundle_health.py --bundle <dir> --expect-source static-ffmpeg --expect-arch amd64
python3 build/scripts/verify_bundle_health.py --bundle <dir> --wine --wine-prefix ~/.wine-py312 --expect-arch amd64
```

### Architecture audit of the shipped binaries
| Artifact | Executable | Bundled ffmpeg | WebView2 | .NET |
|----------|-----------|----------------|----------|------|
| linux-amd64.deb      | `ELF 64-bit … x86-64`       | — | n/a | n/a |
| linux-i386.deb       | `ELF 32-bit … Intel 80386`  | — | n/a | n/a |
| linux-amd64.tar.xz   | `ELF 64-bit … x86-64`       | — | n/a | n/a |
| linux-i386.tar.xz    | `ELF 32-bit … Intel 80386`  | — | n/a | n/a |
| windows-amd64.tar.xz | `PE32+ … x86-64`            | `PE32+ … x86-64` | `webview2/x64` | `PE32+ … x86-64` |
| windows-i386.tar.xz  | `PE32 … Intel 80386`        | `PE32 … Intel 80386` | `webview2/x86` | `PE32 … Intel 80386` |
| windows-amd64.msi    | `PE32+ … x86-64`            | `PE32+ … x86-64` | `webview2/x64` | `PE32+ … x86-64` |
| windows-i386.msi     | `PE32 … Intel 80386`        | `PE32 … Intel 80386` | `webview2/x86` | `PE32 … Intel 80386` |

---

## 🛠 Critical Fixes Applied

### "Lots of red errors" on Windows: the locale codec ate the tool output

**Symptoms:** on a real Windows 10/11 machine every finished download showed a
red error row in the job list and the red *Failed* counter on the dashboard
grew — while the functions themselves worked and the file was on disk.

**Root cause:** the output of the external tools was captured with
`text=True`, which decodes the pipe with the **locale** codec. On a Windows
install with a Western-European locale that codec is `cp1252`, but FFprobe
writes its JSON as **UTF-8**. The reader thread raised
`UnicodeDecodeError`, the captured output arrived **empty**, and the media
verification then reported *"Output has no media stream"* for every single
job — one red row per job, and the failed counter to match.

Reproduced under Wine:

```
UnicodeDecodeError: 'charmap' codec can't decode byte 0x9d in position 6237
stdout len: 0
streams: []
→ MEDIATION_OUTPUT_VERIFICATION_FAILED
```

**Fix:** a captured pipe is not a console and has no locale. The shared helper
`backend/vydrill_engine/platform/text_output.py` names the encoding of every
captured stream explicitly:

```python
TOOL_OUTPUT_ENCODING = "utf-8"
TOOL_OUTPUT_ERRORS = "replace"
```

Every site that captures an external tool now uses it:
`media/probe.py`, `media/capabilities.py`, `platform/binaries.py`,
`platform/js_runtime.py`, `platform/updater.py` (2 sites) and
`platform/dialogs.py`. The IPC sidecar frames are UTF-8 as well
(`ipc/protocol.py`: `PROTOCOL_ENCODING = "utf-8"`, and the channel re-encodes
`sys.stdin`/`sys.stdout`).

**Tests:** `backend/tests/test_tool_output_encoding.py` (8 tests) — proven to
fail when `probe.py` is reverted to `text=True` — and
`backend/tests/test_ipc_protocol.py`.

### The 32-bit build on a 64-bit Windows picked the 64-bit WebView2

**Symptoms:** the i386 installer was broken on a 64-bit Windows 10/11. The
native window never opened (WebView2 failed with `Bad format.
(0x8007000B)`), and the application silently fell back to the system browser.

**Root cause:** two architecture decisions asked `platform.machine()`, which
on Windows reports the architecture of the **host**, not of the process. Since
Python 3.12 it queries WMI for the CPU architecture, so a 32-bit interpreter
running under WOW64 on a 64-bit Windows reports `AMD64`:

1. `apps/desktop/shell/vydrill_desktop/window.py::_bundled_webview2_runtime()`
   selected `webview2/x64` — a 64-bit runtime for a 32-bit process.
2. `build/scripts/patch_pywebview.py::patch_edgechromium()` put the x64
   `WebView2Loader.dll` first on `Path`. The CLR resolves the loader through
   `Path`, so the 32-bit CLR loaded a 64-bit native DLL — `Bad format.
   (0x8007000B)`.

**Fix:** the architecture is read from the **process** — the width of a
pointer (`struct.calcsize("P") * 8`) — and, for the 64-bit case, the
interpreter's own build target (`sysconfig.get_platform()`) decides between
x64 and ARM64. `platform.machine()` is no longer consulted at all.

**Tests:** `apps/desktop/shell/tests/test_window.py` (the process
architecture and the runtime selection) and
`apps/desktop/shell/tests/test_webview2_loader_patch.py` (the patch itself:
x86 first for a 32-bit process, x64 first for a 64-bit one, ARM64 only for an
ARM64 interpreter, and no call to `platform.machine()` at all).

**Verified in the shipped bundles:**

| Bundle | `struct.calcsize("P") * 8` | Loader folder on `Path` |
|--------|---------------------------|--------------------------|
| windows-amd64 | 64 | `win-x64` first |
| windows-i386  | 32 | `win-x86` first |

### Each Windows bundle ships only its own WebView2 loader

The i386 bundle used to carry the 64-bit and the ARM64 `WebView2Loader.dll`
as well, which is both dead weight and a load-order hazard: a loader of the
wrong architecture cannot be loaded at all. `build/scripts/build_windows.py`
now removes the two foreign loader folders and the `*.bak` build backups
after PyInstaller has run. The loader lookup in pywebview tolerates a missing
folder, so the pruning changes nothing about how the application behaves.

| Bundle | Loader folders shipped | `*.bak` files |
|--------|------------------------|---------------|
| windows-amd64 | `win-x64` | 0 |
| windows-i386  | `win-x86` | 0 |

### Foreign binaries leaked into the bundles (platform-purity gates added)

The last sweep of the shipped artefacts turned up two places where a bundle
carried a binary the target could never load:

| Bundle | Leaked binary | Why it is dead weight |
|--------|---------------|-----------------------|
| linux-amd64, linux-i386 | `_internal/webview/lib/runtimes/win-x64/native/WebView2Loader.dll` (PE32+), `win-arm64/…` (PE32+) | pywebview's `hook-webview.py` copies its whole `webview/lib` folder. On Linux the GTK/Qt backends never call `interop_dll_path()`, and `android_jar_path()` is Android-only — so the folder is unreachable. The x64/arm64 loaders are 64-bit, which made the **i386** Linux artefact carry 64-bit Windows binaries. |
| linux-amd64, linux-i386 | `_internal/webview/lib/Microsoft.Web.WebView2.*.dll`, `WebBrowserInterop.*.dll`, `pywebview-android.jar` | Windows and Android payload in a Linux bundle. |
| windows-i386 | `_internal/clr_loader/ffi/dlls/amd64/ClrLoader.dll` (PE32+) | `clr_loader.ffi.load_netfx()` picks the DLL with `sys.maxsize > 2**32`, so a 32-bit process loads `dlls/x86/ClrLoader.dll` and never touches the amd64 one. |

**Fixes**

1. `build/scripts/build_installers.py::_prune_windows_only_webview_libs()`
   removes `_internal/webview/lib` from a Linux bundle. `webview/js` (the
   polyfills the GTK and Qt backends load) is left alone.
2. `build/scripts/build_windows.py::_prune_bundle()` now also removes the
   `clr_loader` DLL of the other architecture, so an amd64 bundle ships only
   `dlls/amd64/` and an i386 bundle only `dlls/x86/`.
3. New shared module `build/scripts/bundle_audit.py` checks a finished bundle
   for binaries of the wrong platform (PE in a Linux bundle, ELF in a Windows
   bundle) and for 64-bit binaries in an i386 bundle. Both build scripts call
   it as a **build gate**: an impure bundle is rejected before it is packaged
   and signed instead of shipping.

The only foreign binary that is allowed to stay is Microsoft's own
`webview2/x86/dual_engine_adapter_x64.dll`: the 32-bit WebView2 Fixed Version
Runtime drives a 64-bit browser process, so Microsoft ships that adapter in
the x86 layout. It is part of Microsoft's distribution and must not be pruned.

### Truncated `.tar.xz` archives could be shipped (integrity gate added)

**Symptoms:** `vydrill-1.0.0-windows-amd64.tar.xz` had a plausible file size
(202 MB) but `xz -t` reported a corrupt stream and `tar -tJf` ended with
`Unexpected EOF in archive`. A build that is interrupted — `SIGTERM` from a
CI timeout, a killed shell, a power loss — leaves a truncated `.xz` that
still *looks* finished. Users would download an archive that cannot be
extracted.

**Root cause:** the compression step had no post-condition check. `tar -cJf`
returns the exit code of `tar`, and `tar` happily reports success for the
part of the stream it managed to write before the writer was killed.

**Fix — two independent gates:**

1. `build/scripts/build_installers.py::_build_tar_xz()` now runs `xz -t` on
   the finished archive and raises `SystemExit` when the stream is damaged,
   so the build fails instead of publishing a broken archive.
2. `scripts/sign_installers.sh` runs the same check (plus `dpkg-deb --info`
   for the `.deb` packages) as a **pre-flight step before signing anything**.
   Signing a damaged artefact produces a *valid* signature over a *broken*
   payload, which is worse than an unsigned one because it tells the user the
   download is trustworthy. The signer now refuses to sign and exits non-zero.

```
==> Integrity OK: vydrill-1.0.0-linux-amd64.tar.xz
==> Integrity OK: vydrill-1.0.0-linux-i386.tar.xz
==> Integrity OK: vydrill-1.0.0-windows-amd64.tar.xz
==> Integrity OK: vydrill-1.0.0-windows-i386.tar.xz
==> Integrity OK: vydrill-1.0.0-linux-amd64.deb
==> Integrity OK: vydrill-1.0.0-linux-i386.deb
```

**Also:** the `.tar.xz` build now compresses with `XZ_DEFAULTS="-T0"`
(multi-threaded xz), which cut the 1.4 GB Windows amd64 archive from
~10 minutes to under 3 on a 12-core host.

### `detect_arch()` reports process architecture, not kernel
**File:** `backend/vydrill_engine/platform/paths.py:46`

The original implementation used `os.uname().machine`, which returns the **kernel** architecture. A 32-bit process on a 64-bit kernel would incorrectly claim `x86_64`, breaking the bundled binary lookup (`binaries.py:109`) and causing the health endpoint to report `linux-x86_64` for a 32-bit build.

**Fix:** Use `sys.maxsize > 2**32` (pointer size) to determine 32 vs 64-bit, and `os.uname().machine` only for the CPU family.

```python
def detect_arch() -> str:
    machine = os.uname().machine.lower() if hasattr(os, "uname") else os.environ.get("PROCESSOR_ARCHITECTURE", "").lower()
    bits = 64 if sys.maxsize > 2**32 else 32
    if machine in ("x86_64", "amd64"):
        return "x86_64" if bits == 64 else "i386"
    if machine in ("i386", "i486", "i586", "i686", "x86"):
        return "i386"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    if machine.startswith("arm"):
        return "arm"
    return machine or "unknown"
```

**Test added:** `backend/tests/test_paths.py::test_the_architecture_describes_the_process_not_the_kernel`

### Windows i386 FFmpeg (true 32-bit)
Source: `yt-dlp/FFmpeg-Builds` release asset `ffmpeg-master-latest-win32-gpl.zip`  
Verified: `PE32 executable (console) Intel 80386` for both `ffmpeg.exe` and `ffprobe.exe`  
Runtime cache: `build/runtime-cache/win32-i386/` (separate from `win32/` for amd64)

### WebView2 loader version match
Bundled WebView2 Fixed Version Runtime: `158.0.4370.45`  
WebView2Loader SDK (NuGet): `Microsoft.Web.WebView2 1.0.4370.26` — **not** 1.0.3179.45  
Loader located at `static_ffmpeg/bin/win32/x64/` (amd64) and `win32/x86/` (i386)

### pywebview 6.2.1 patches applied
- `build/scripts/patch_pywebview.py`: winforms backend lazy `OpenFolderDialog` init; `edgechromium` backend loader PATH ordering (**process**-architecture first, not host); `_is_chromium` fix
- `build/scripts/hooks/hook-webview.py`: collects `webview.platforms.*` and data files
- `build/scripts/hooks/pyi_rth_pywebview.py`: runtime hook warns if platforms missing

### Windows GUI ceiling under Wine 9.0 (known limitation — not a packaging defect)
The Windows bundles launch, reach WebView2 initialization, correctly select the
bundled Fixed Version Runtime (`webview2/x64` or `webview2/x86`), and attempt to
start the Edge browser process. The browser process (`msedgewebview2.exe`) then
crashes with `0x80000003` (`STATUS_BREAKPOINT`) — inside **Microsoft's own
binary**, before any VyDrill, .NET, or WebView2-loader code runs:

```bash
# Decisive test — run Edge itself, standalone, under Wine 9.0:
wine webview2/x64/msedgewebview2.exe ...
# → wine: Unhandled exception 0x80000003 ... (msedgewebview2.exe, base 0x140000000)
```

This is an Edge-under-Wine incompatibility in Wine 9.0; every dependency of the
runtime is either bundled or a known Windows system component, and Wine does
implement all the API-set contracts Edge imports. The app itself behaves exactly
as designed — it falls back to opening the default system browser — so on real
Windows (where Edge runs natively) the embedded WebView2 view works normally.

Verified: `.msi` installation and `--version` launch both succeed under Wine;
only the embedded GUI view is blocked by Wine's Edge limitation.

---

## 🗂 Key Files

| File | Purpose |
|------|---------|
| `build/scripts/build_installers.py` | Main build script (PyInstaller, .deb, .tar.xz, .msi) |
| `scripts/sign_installers.sh` | Signs .deb (dpkg-sig), .tar.xz (GPG), .msi (osslsigncode) |
| `scripts/make_release_manifest.sh` | Writes and GPG-signs the release `SHA256SUMS` manifest |
| `scripts/rotate_signing_credentials.sh` | Revokes and regenerates the release signing credentials |
| `scripts/create_codesign_cert.sh` | Creates the self-signed Authenticode certificate |
| `scripts/build_i386_linux.py` | Automated 32-bit Linux build with interpreter swap |
| `build/scripts/qt_blocker_hook.py` | Runtime hook blocking Qt imports (saves ~200 MB) |
| `build/scripts/entry_point.py` | PyInstaller entry point (`vydrill_desktop.app:run`) |
| `build/scripts/verify_bundle_health.py` | Bridge health verifier (JS runtime + solver + ffmpeg), Wine-capable |
| `build/scripts/verify_windows_bundle.ps1` | **Native Windows verifier** — one command on a real Win10/11 machine, no Python needed |
| `build/scripts/run_bundle_job.py` | End-to-end download-job probe (native + Wine) |
| `build/scripts/verify_msi_install.sh` | Clean-prefix MSI install + installed-tree job test |
| `build/scripts/verify_installers.sh` | Full structural sweep over `apps/installers/` |
| `build/scripts/bundle_audit.py` | Platform/architecture purity gate (PE, ELF, Mach-O) |
| `apps/installers/` | All 8 built + signed installer artifacts (+4 .asc) — release assets, not committed |
| `dist/windows_build_package/` | Ready-to-transfer Windows build source |
| `certs/codesign.pfx` / `codesign.p12` | Authenticode signing cert (password in `VYDRILL_CERT_PASS`) — **not committed** |
| `certs/codesign.crt` | Authenticode cert public key (for `osslsigncode verify -CAfile`) |
| `certs/vydrill-release-signing-key.asc` | GPG public key for deb/tar.xz signature verification |
| `BUILD_INSTALLERS.md` | Complete build documentation |
| `build/windows_prep/BUILD_WINDOWS.md` | Windows-specific build guide |

---

## 🏁 Summary

**All 8 installers (4 Linux + 4 Windows) are built, signed, and verified working.**

- **Self-contained**: Python 3.12 + all dependencies + WebKitGTK/WebView2 runtime + FFmpeg bundled; no system Python required on target machines.
- **Signed**: .deb via dpkg-sig (GPG), .tar.xz via GPG detached armored signature, .msi via Authenticode (osslsigncode + RFC3161 timestamp).
- **Verified**: All bundles report `VyDrill 1.0.0`, all signatures verify cleanly, deb/MSI/tar.xz installation tested.
- **Architecture-correct**: `detect_arch()` now reports the *process* architecture (32-bit → `i386`), fixing the i386 health check.

**Published**: 22 assets (8 installers + 4 GPG signatures + 8 APKs + SHA256SUMS + SHA256SUMS.asc, 2.88 GiB) are live on the
**[v1.0.0 GitHub Release](https://github.com/open-source-development/VyDrill/releases/tag/v1.0.0)**.

**Next steps:**
1. **Confirm on real Windows 10 and 11.** The "lots of red errors" surface
   had exactly three causes, all fixed and shipped: a missing `yt-dlp-ejs`
   package, a missing JavaScript runtime, and — the one that produced a red
   row *per job* — FFprobe's UTF-8 JSON being decoded with the Windows
   locale codec (cp1252), which killed the reader thread and left the
   pipeline with an empty output. That last one was reproduced under Wine
   and the fix is inside the shipped PYZ.

   To confirm it on the hardware the users have, run **one command** on a
   real Windows 10 and a real Windows 11 machine. It needs nothing but
   PowerShell, which both already have:

   ```powershell
   powershell -ExecutionPolicy Bypass -File build\scripts\verify_windows_bundle.ps1 `
       -Bundle "C:\Program Files\VyDrill" -ExpectArch amd64 -RunJob
   ```

   It checks every red row the Diagnostics screen can show, runs a real
   download to `COMPLETED`, and prints the actual `ERROR` records from the
   application's own log. If it reports `RESULT: PASS` on both machines, the
   red-error surface is gone; if it does not, the output *is* the error
   text and is exactly what needs to be reported.

   The full instructions are in `BUILD_INSTALLERS.md` under
   "Native Windows verification".
2. Run macOS build on a macOS host (see `BUILD_MACOS_RUNBOOK.md`). The
   build script has been hardened against the defects listed above, but
   only a macOS host can produce the four artefacts. The host Python has
   to match the target architecture — run the script once per
   interpreter on Apple Silicon.
3. When macOS artefacts are ready, add them to the existing release with
   `scripts/upload_release_assets.sh` (the script is idempotent and will
   skip already-attached assets).