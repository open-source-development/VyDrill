# VyDrill macOS Build Runbook

A step-by-step guide for producing the signed, notarized macOS artifacts on a
macOS host.

**The macOS artifacts cannot be built on Linux or Windows.** `build/scripts/build_macos.py`
uses `hdiutil`, `codesign`, `xcrun notarytool`, `sips` and `iconutil` — all of
which exist only on macOS. The script refuses to run elsewhere:

```
error: the macOS artifacts can only be built on a macOS host.
       Run this script on macOS with:
           build/scripts/build_macos.py --arch both
       and copy the results back into apps/installers/.
```

---

## 1. Artifacts Produced

| Output file | What it is |
|---|---|
| `apps/installers/vydrill-1.0.0-macos-amd64.app.tar.xz` | Portable archive of the signed `.app` (Intel) |
| `apps/installers/vydrill-1.0.0-macos-amd64.dmg` | Disk image (Intel) |
| `apps/installers/vydrill-1.0.0-macos-arm64.app.tar.xz` | Portable archive of the signed `.app` (Apple Silicon) |
| `apps/installers/vydrill-1.0.0-macos-arm64.dmg` | Disk image (Apple Silicon) |

All four are self-contained: Python 3.11+, every Python dependency, the React
frontend and FFmpeg/FFprobe live inside `VyDrill.app/Contents`. The native web
view is the system's WKWebView (part of macOS itself), so there is no extra
web-view runtime to ship.

---

## 2. Host Requirements

### Hardware
- A Mac that can run the target architecture.

**The Python interpreter has to match the target architecture.** PyInstaller
only converts the *bootloader* to `target_arch`; the Python runtime and every
extension module come from the interpreter that runs the build. An x86_64
interpreter therefore produces an x86_64 bundle no matter what `target_arch`
says — an arm64 build would carry an x86_64 `libpython` and could not start.

`build_macos.py` refuses to start in that case and says so:

```
error: cannot build the macOS arm64 bundle on a amd64 host.
```

So on Apple Silicon use the system (arm64) Python for the arm64 build, and an
Intel Python (or Rosetta) for the Intel build. `--arch both` on a single Mac
means: run the script twice, once per interpreter.

### System tools (all ship with macOS / Xcode Command Line Tools)
```bash
xcode-select --install          # if not already installed
```

Provides: `sips` (icon conversion), `iconutil` (`.iconset` → `.icns`),
`codesign`, `hdiutil`, `ditto`, `xcrun`.

Verify:
```bash
which sips iconutil codesign hdiutil ditto xcrun
```

### Node.js (for the frontend build)
```bash
node --version && npm --version
```

### Python 3.11 or newer
```bash
python3 --version
```

---

## 3. Repository Setup

```bash
cd /path/to/vydrill
git status                      # confirm a clean or known state
```

### 3.1 Create the build virtualenv

```bash
python3 -m venv build-venv
source build-venv/bin/activate
pip install --upgrade pip
```

### 3.2 Install the Python build dependencies

```bash
pip install pyinstaller yt-dlp pywebview cryptography requests websockets \
            mutagen curl_cffi urllib3 static-ffmpeg
```

**`pywebview` pulls in the PyObjC frameworks automatically** on macOS
(`sys_platform == "darwin"`), which is what the Cocoa backend needs:

- `pyobjc-core`
- `pyobjc-framework-Cocoa`
- `pyobjc-framework-Quartz`
- `pyobjc-framework-WebKit`
- `pyobjc-framework-security`
- `pyobjc-framework-UniformTypeIdentifiers`

If you install `pywebview` with `--no-deps` for any reason, install those six
explicitly or the window will never open.

> **Note:** `secretstorage` is a Linux-only package (GNOME Keyring). Do not
> install it on macOS — it has no macOS wheel.

### 3.3 Build the frontend

The React frontend must be compiled **before** PyInstaller runs. `build_macos.py`
does not do this itself; it only copies whatever is in
`apps/desktop/shell/vydrill_desktop/static/`.

```bash
python build/scripts/build_ui.py
```

This runs `npm ci` (or `npm install`), then `npm run build` and
`npm run build:legacy`, and copies the result into
`apps/desktop/shell/vydrill_desktop/static/`.

Verify the output exists:
```bash
ls apps/desktop/shell/vydrill_desktop/static/index.html
```

---

## 4. FFmpeg / FFprobe

The build bundles FFmpeg and FFprobe so the app runs on a machine with no
Homebrew and no system FFmpeg.

The build-time cache lives at:

| Cache directory | Target |
|---|---|
| `build/runtime-cache/darwin/` | Intel (x86_64) |
| `build/runtime-cache/darwin_arm64/` | Apple Silicon (arm64) |

Both are already populated in this repository. Confirm the architecture of
each pair before building:

```bash
file build/runtime-cache/darwin/ffmpeg build/runtime-cache/darwin/ffprobe
# → Mach-O 64-bit x86_64 executable

file build/runtime-cache/darwin_arm64/ffmpeg build/runtime-cache/darwin_arm64/ffprobe
# → Mach-O 64-bit arm64 executable
```

If a cache directory is missing, the build downloads it automatically from the
`static-ffmpeg` release:

```bash
python -c "
from static_ffmpeg.run import PLATFORM_ZIP_FILES
print(PLATFORM_ZIP_FILES['darwin'])
print(PLATFORM_ZIP_FILES['darwin_arm64'])
"
```

To use binaries from somewhere else, point the build at them:

```bash
VYDRILL_FFMPEG_DIR=/path/to/ffmpeg/binaries build/scripts/build_macos.py --arch arm64
```

The runtime folder inside the bundle stays `static_ffmpeg/bin/darwin` or
`static_ffmpeg/bin/darwin_arm64` — the folder name is fixed by the
`static-ffmpeg` runtime lookup, not by the cache layout.

---

## 4b. JavaScript Runtime and Challenge Solver

yt-dlp needs a JavaScript engine to solve the challenge pages that hide
YouTube's media. A machine that has no JavaScript runtime installed would
therefore fail every download, so the installer ships one.

The runtime is **QuickJS-NG v0.18.0** (Deno has no 32-bit builds, and we
need one runtime for every target). The cache lives at:

| Cache directory | Target |
|---|---|
| `build/runtime-cache/js/darwin-amd64/` | Intel (x86_64) |
| `build/runtime-cache/js/darwin-arm64/` | Apple Silicon (arm64) |

Both are already populated in this repository. Confirm the architecture
before building:

```bash
file build/runtime-cache/js/darwin-amd64/qjs-darwin-x86_64
# → Mach-O 64-bit x86_64 executable

file build/runtime-cache/js/darwin-arm64/qjs-darwin-arm64
# → Mach-O 64-bit arm64 executable
```

The build stages the runtime into `VyDrill.app/Contents/MacOS/jsruntime/`
(next to the executable, where the engine looks for it) and bundles the
`yt-dlp-ejs` challenge solver into the Python payload. Both are required:
without the solver yt-dlp falls back to a vendored copy, which still needs a
JavaScript runtime.

If a cache directory is missing, the build downloads it automatically.

---

## 5. Code Signing Setup

### 5.1 Developer ID Application certificate

You need an Apple **Developer ID Application** certificate (not the Apple
Development certificate) in the login keychain:

```bash
security find-identity -v -p codesigning
# 1) ABCD1234... "Developer ID Application: VyDrill Team (TEAMID)"
```

Record the identity string exactly — the build script passes it straight to
`codesign`:

```bash
export SIGN_IDENTITY="Developer ID Application: VyDrill Team (TEAMID)"
```

### 5.2 The hardened-runtime entitlements

`build_macos.py` writes `build/installers/vydrill.entitlements` automatically.
It grants:

| Entitlement | Why |
|---|---|
| `com.apple.security.cs.allow-jit` | Python's own runtime and the bundled native libraries |
| `com.apple.security.cs.allow-unsigned-executable-memory` | Same |
| `com.apple.security.cs.disable-library-validation` | The bundled Python/FFmpeg binaries are not signed by Apple |
| `com.apple.security.network.client` | yt-dlp downloads |
| `com.apple.security.network.server` | The local bridge server on `127.0.0.1` |
| `com.apple.security.files.user-selected.read-write` | The save/folder dialogs |

### 5.3 Notarization credentials

Store a `notarytool` keychain profile once:

```bash
xcrun notarytool store-credentials vydrill-notary \
    --apple-id "you@example.com" \
    --team-id "TEAMID" \
    --password "APP-SPECIFIC-PASSWORD"
```

The app-specific password is created in
[Apple Developer → Keys](https://developer.apple.com/account/resources/keys/)
and is **not** the Apple ID password.

---

## 6. Build

### 6.1 Unsigned (local testing only)

```bash
source build-venv/bin/activate
python build/scripts/build_macos.py --arch both
```

The resulting `.app` is quarantined by Gatekeeper on any other Mac and shows
"cannot be opened because the developer cannot be verified". That is expected
for an unsigned build.

### 6.2 Signed and notarized (release)

```bash
source build-venv/bin/activate
python build/scripts/build_macos.py \
    --arch both \
    --sign-identity "$SIGN_IDENTITY" \
    --notary-profile vydrill-notary
```

What the script does, per architecture:

1. Converts `assets/icon.png` → `build/installers/icon.icns` (`sips` + `iconutil`)
2. Writes the entitlements file
3. Runs PyInstaller with a macOS `BUNDLE()` spec (`VyDrill.app`)
4. Signs **every** Mach-O binary in the bundle — not only the ones in
   `Contents/MacOS` — with `--options runtime --timestamp`, then signs the
   `.framework`/`.dylib` bundles and finally the outer `.app`
5. Submits the `.app` to Apple's notary service (`notarytool submit --wait`),
   staples the ticket, and validates it
6. Writes the `.app.tar.xz` (the portable archive)
7. Writes the `.dmg`, signs it as a disk image, submits **it** to the
   notary service as well, staples its ticket and validates it

Step 7 matters: Gatekeeper evaluates the *outermost* file it is given.
An un-notarized `.dmg` is rejected even when the `.app` inside it carries
a valid signature and a stapled ticket, so the disk image needs a ticket
of its own. The `.dmg` is submitted as it is — `notarytool` accepts a
disk image directly; only a `.app` has to be zipped with `ditto` first.

Step 4 matters for the same reason: `codesign --deep` only descends into
the places macOS considers code locations (`Contents/MacOS` and
`Contents/Frameworks`). The bundled FFmpeg/FFprobe live in
`Contents/Resources` and the JavaScript runtime in
`Contents/MacOS/jsruntime`, and neither is signed by the deep pass. The
script therefore signs every Mach-O file it finds explicitly, before it
seals the outer bundle.

The outer bundle itself is signed **without** `--deep`, and only the
*verification* uses `--deep`. `--deep` re-signs the nested code it finds,
which would replace the signatures — and the entitlements — that were just
applied to the individual binaries, and it still would not reach the
binaries in `Contents/Resources`. Signing the nested code first and
sealing the bundle afterwards is what Apple recommends, and it is the
workaround PyInstaller itself documents.

The hardened runtime blocks unsigned executable memory, so the main
executable has to keep `com.apple.security.cs.allow-jit`. A bundle that
lost it starts and then dies with a SIGBUS, which is a miserable thing to
debug on a build machine — so the build reads the entitlements back after
signing and stops if any of them is missing.

The build also insists on an explicit `status: Accepted` from the notary
service. `notarytool` does not reliably signal a rejection through its
exit code, and a build that ships a rejected artefact is worse than a
build that stops.

### 6.3 The architecture spelling

The rest of the build calls the Intel architecture `amd64`, but PyInstaller
on macOS only accepts `x86_64`, `arm64` and `universal2` — anything else
aborts the build with `Unsupported target arch`. `build_macos.py`
translates the name in one place (`_pyinstaller_target_arch()`), so the
CLI stays `--arch amd64|arm64|both` while the spec gets `x86_64`/`arm64`.

The JavaScript runtime uses a different vocabulary again: both macOS
architectures live under the `darwin` platform key, so the runtime cache
folders are `darwin-amd64/` and `darwin-arm64/` — *not* the FFmpeg key
`darwin_arm64`.

### 6.4 The order of signing, notarization and stapling

The build never signs anything after it has stapled a ticket:

```
sign  →  notarize  →  staple
```

Apple's `stapler(1)` documents both halves of that rule: *stapling does not
invalidate the code signature*, but *code-signing invalidates a stapled
ticket*. Re-signing the `.app` after the ticket is on it would silently
remove the ticket and Gatekeeper would refuse the download.

The build therefore verifies the signature once more after the ticket has
been stapled (`codesign --verify --deep --strict`), and the `.app.tar.xz`
and the `.dmg` are both produced from the already-stapled bundle.

### 6.5 Useful flags

| Flag | Effect |
|---|---|
| `--arch amd64\|arm64\|both` | Target architecture(s). Default `both` |
| `--sign-identity "..."` | Developer ID Application identity. Omit to skip signing |
| `--notary-profile NAME` | `notarytool` keychain profile for notarization |
| `--apple-id` / `--team-id` / `--password` | Notarization without a keychain profile |
| `--skip-dmg` | Do not build the disk image |
| `--skip-tar` | Do not build the portable archive |

---

## 7. Verification

### 7.1 The bundle's structure

```bash
APP=dist/installer-macos-arm64/VyDrill.app

# The executable and the bundled Python runtime
file "$APP/Contents/MacOS/vydrill"

# The bundled FFmpeg must match the target architecture
file "$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffmpeg"
# → Mach-O 64-bit arm64 executable

# No system Python is needed
ls "$APP/Contents/Frameworks" | head
```

### 7.2 Code signature

```bash
codesign --verify --deep --strict --verbose=2 "$APP"
# → valid on disk
# → satisfies its Designated Requirement

# Show the identity, the hardened runtime flag and the entitlements
codesign --display --verbose=4 "$APP" 2>&1 | head -40
codesign --display --entitlements - "$APP"
```

Every nested executable has to be signed as well. `codesign --deep` does
not reach the binaries that live outside `Contents/MacOS` and
`Contents/Frameworks`, so check them explicitly:

```bash
# The JavaScript runtime
codesign --verify --strict --verbose=2 "$APP/Contents/MacOS/jsruntime/qjs"

# The bundled FFmpeg (it lives in Resources, which the deep pass skips)
codesign --verify --strict --verbose=2 \
    "$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffmpeg"
codesign --verify --strict --verbose=2 \
    "$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffprobe"
```

An unsigned nested executable is a reason for the notary service to
reject the bundle.

Universal (FAT) binaries count as nested executables too — `codesign` signs
every slice of such a container, so they do not have to be thinned with
`lipo` first:

```bash
# Does the bundle still carry an unsigned binary?
codesign --verify --deep --strict --verbose=4 "$APP" 2>&1 | grep -i unsigned
```

### 7.3 Notarization

```bash
xcrun stapler validate "$APP"
# → The validate action worked!

# The ticket must also be on the disk image
xcrun stapler validate apps/installers/vydrill-1.0.0-macos-arm64.dmg
```

### 7.4 Gatekeeper

```bash
spctl --assess --type execute --verbose=4 "$APP"
# → accepted
# → source=Notarized Developer ID
```

### 7.5 Launch test

```bash
open "$APP"
```

The window title must read `VyDrill — From Stream to Storage`.

To prove the bundle is self-contained, launch it with the system Python
hidden from the path:

```bash
env PATH=/usr/bin:/bin "$APP/Contents/MacOS/vydrill"
```

### 7.6 Verify the bundled FFmpeg actually runs

```bash
"$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffmpeg" -version
"$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffprobe" -version
```

### 7.7 Verify the `.dmg` mounts

```bash
hdiutil attach apps/installers/vydrill-1.0.0-macos-arm64.dmg
ls /Volumes/"VyDrill 1.0.0"
# → VyDrill.app, Applications
hdiutil detach /Volumes/"VyDrill 1.0.0"
```

### 7.8 Verify the bundled JavaScript runtime runs

```bash
"$APP/Contents/MacOS/jsruntime/qjs" --help | head -3
```

### 7.9 End-to-end download job (automated)

The same probe that verifies the Linux and Windows bundles works on macOS.
It launches the bundle, creates a job through the bridge API and waits for
the media to appear:

```bash
python build/scripts/run_bundle_job.py \
    --bundle dist/installer-macos-arm64/VyDrill.app/Contents/MacOS \
    --exe vydrill \
    --out /tmp/vydrill-out
```

The probe fails unless the job reaches `COMPLETED`, the media really lands
on disk, and the bundle reports a healthy FFmpeg, a JavaScript runtime and
a challenge solver.

The health check on its own:

```bash
python build/scripts/verify_bundle_health.py \
    --bundle dist/installer-macos-arm64/VyDrill.app/Contents/MacOS \
    --expect-source static-ffmpeg --expect-arch arm64
```

### 7.10 The full installer sweep

Once the four artefacts are in `apps/installers/`, the same command that
verifies the Linux and Windows packages verifies the macOS ones too. Section
`5d` checks the payload, the Mach-O CPU type of the executable and of the
JavaScript runtime, the bundle name and the platform purity:

```bash
bash build/scripts/verify_installers.sh
```

The macOS section is skipped (not failed) while the artefacts are missing,
so the sweep can be run on a Linux release machine before the Mac build has
happened.

---

## 8. Copy the Artifacts Back

The `.dmg` and `.app.tar.xz` are written directly into `apps/installers/` on
the macOS host. Copy them to the release machine:

```bash
scp 'mac-builder:/path/to/vydrill/apps/installers/vydrill-1.0.0-macos-*.dmg' \
    'mac-builder:/path/to/vydrill/apps/installers/vydrill-1.0.0-macos-*.app.tar.xz' \
    apps/installers/
```

macOS artifacts use Apple's own signature and notarization — they do **not**
need the GPG or Authenticode signatures used for the Linux and Windows
packages.

---

## 9. Troubleshooting

### "cannot be opened because the developer cannot be verified"
The bundle is unsigned or not notarized. Check `codesign --verify` and
`xcrun stapler validate`. On the *building* Mac you can clear the quarantine
attribute with `xattr -dr com.apple.quarantine VyDrill.app`.

### "The application cannot be opened because it is not supported on this Mac"
The architecture does not match. On Apple Silicon, an `amd64` bundle needs
Rosetta 2: `softwareupdate --install-rosetta`.

### "cannot build the macOS arm64 bundle on a amd64 host"
The Python interpreter does not match the target architecture. PyInstaller
cannot cross-compile the Python runtime and extension modules. Run the build
with a matching interpreter:
- On Apple Silicon: use the system (arm64) Python for `--arch arm64`.
- For `--arch amd64` on Apple Silicon: use an Intel Python (installed under
  Rosetta or via `arch -x86_64 /usr/bin/python3`).
- On an Intel Mac: the system Python is amd64.

### The window never opens
The Cocoa backend needs PyObjC. Confirm it is installed in the *build*
virtualenv:

```bash
python -c "import AppKit, Foundation, WebKit, objc; print('pyobjc ok')"
```

Also confirm `webview.platforms.cocoa` made it into the bundle:

```bash
grep -c "webview.platforms.cocoa" dist/installer-macos-arm64/pyinstaller-macos-arm64/warn-vydrill.txt
```

`build/scripts/hooks/hook-webview.py` collects `webview.platforms.*` as hidden
imports — `build_macos.py` points `hookspath` at `build/scripts/hooks`, so it
applies automatically.

### Notarization is rejected ("The executable does not have a valid signature")
Usually a nested binary was not signed. The script signs **every** Mach-O it
finds in the bundle — not only the ones in `Contents/MacOS` — plus the
`*.framework` and `*.dylib` bundles, before it seals the outer `.app`. Check
for unsigned nested code:

```bash
codesign --verify --deep --strict --verbose=4 "$APP" 2>&1
spctl --assess --type execute --verbose=4 "$APP" 2>&1

# The binaries that the deep pass does not reach
codesign --verify --strict --verbose=2 "$APP/Contents/MacOS/jsruntime/qjs"
codesign --verify --strict --verbose=2 \
    "$APP/Contents/Resources/static_ffmpeg/bin/darwin_arm64/ffmpeg"
```

`notarytool` names the offending file in its log. Read the full log with:

```bash
xcrun notarytool log <submission-id> --keychain-profile vydrill-notary
```

### The `.dmg` is rejected by Gatekeeper but the `.app` is fine
The `.dmg` must be signed **and** notarized — Gatekeeper judges the
outermost file it is handed. The build does both (step 7 in section 6.2), so
this means the notarization step did not run or failed. Check the ticket and
the build log:

```bash
xcrun stapler validate apps/installers/vydrill-1.0.0-macos-arm64.dmg
codesign --verify --strict --verbose=2 apps/installers/vydrill-1.0.0-macos-arm64.dmg
```

If the ticket is missing, submit and staple it by hand:

```bash
xcrun notarytool submit apps/installers/vydrill-1.0.0-macos-arm64.dmg \
    --keychain-profile vydrill-notary --wait
xcrun stapler staple apps/installers/vydrill-1.0.0-macos-arm64.dmg
xcrun stapler validate apps/installers/vydrill-1.0.0-macos-arm64.dmg
```

### FFmpeg is missing from the bundle
Check the cache directories from step 4 and make sure the `ffmpeg` and
`ffprobe` files are present and executable. The build prints
`==> Bundling ffmpeg/ffprobe for <key> from <path>` on success, or a warning
if it could not find them.

---

## 10. Quick Reference

```bash
# One-shot release build
source build-venv/bin/activate
python build/scripts/build_ui.py
python build/scripts/build_macos.py \
    --arch both \
    --sign-identity "Developer ID Application: VyDrill Team (TEAMID)" \
    --notary-profile vydrill-notary

# Verify
codesign --verify --deep --strict --verbose=2 dist/installer-macos-arm64/VyDrill.app
xcrun stapler validate dist/installer-macos-arm64/VyDrill.app
spctl --assess --type execute --verbose=4 dist/installer-macos-arm64/VyDrill.app

# The disk image needs a ticket of its own
xcrun stapler validate apps/installers/vydrill-1.0.0-macos-arm64.dmg

# The full sweep over every installer
bash build/scripts/verify_installers.sh
```
