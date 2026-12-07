# VyDrill Installer Build Guide

This document describes how to build signed installers for VyDrill on all platforms.

## Output Directory

`apps/installers/` — all installers are placed here.

## Build Targets

| Platform | Architecture | Package Type | Output File | Build Host |
|----------|-------------|--------------|-------------|------------|
| Linux | amd64 | .deb | `vydrill-1.0.0-linux-amd64.deb` | Linux amd64 |
| Linux | amd64 | .tar.xz | `vydrill-1.0.0-linux-amd64.tar.xz` | Linux amd64 |
| Linux | i386 | .deb | `vydrill-1.0.0-linux-i386.deb` | Linux amd64 (multilib) |
| Linux | i386 | .tar.xz | `vydrill-1.0.0-linux-i386.tar.xz` | Linux amd64 (multilib) |
| Windows | amd64 | .msi | `vydrill-1.0.0-windows-amd64.msi` | Linux (Wine) or Windows |
| Windows | amd64 | .tar.xz | `vydrill-1.0.0-windows-amd64.tar.xz` | Linux (Wine) or Windows |
| Windows | i386 | .msi | `vydrill-1.0.0-windows-i386.msi` | Linux (Wine) or Windows |
| Windows | i386 | .tar.xz | `vydrill-1.0.0-windows-i386.tar.xz` | Linux (Wine) or Windows |
| macOS | amd64 | .app.tar.xz | `vydrill-1.0.0-macos-amd64.app.tar.xz` | **macOS only** |
| macOS | amd64 | .dmg | `vydrill-1.0.0-macos-amd64.dmg` | **macOS only** |
| macOS | arm64 | .app.tar.xz | `vydrill-1.0.0-macos-arm64.app.tar.xz` | **macOS only** |
| macOS | arm64 | .dmg | `vydrill-1.0.0-macos-arm64.dmg` | **macOS only** |

See `BUILD_MACOS_RUNBOOK.md` for the macOS procedure.

---

## Self-Contained Design

All installers are **fully self-contained**. A clean target machine needs
nothing beyond the operating system:

- **Python 3.12 interpreter** bundled inside the executable (PyInstaller `onedir`)
- **Every Python dependency** bundled (yt-dlp, pywebview, cryptography, websockets,
  mutagen, curl_cffi, …)
- **FFmpeg + FFprobe** bundled at `<bundle>/static_ffmpeg/bin/<platform-key>/`
- **Native web-view runtime**:
  - Linux → WebKitGTK closure collected into `_internal/` plus typelibs in
    `_internal/gi_typelibs/`
  - Windows → WebView2 Fixed Version Runtime `158.0.4370.45` bundled at
    `<bundle>/webview2/<arch>/` (`x64` / `x86`), with `msedgewebview2.exe` at the
    flat bundle root; the matching **.NET Desktop Runtime 8.0.11** at `<bundle>/dotnet/`
  - macOS → the system's WKWebView (part of macOS itself)
- **Qt/PySide/PyQt excluded** on Linux via `build/scripts/qt_blocker_hook.py`
  (saves ~200 MB and avoids a Qt-vs-GTK backend fight)

No system Python, no Homebrew, no system FFmpeg and no web-view runtime
install are required on the target machine.

### Runtime layout

```
<bundle>/
├── vydrill                     # the executable (ELF / PE / Mach-O)
├── _internal/                  # Python runtime, deps, FFmpeg, WebKitGTK closure
│   ├── static_ffmpeg/bin/linux/{ffmpeg,ffprobe}
│   └── gi_typelibs/            # GObject introspection typelibs (Linux)
├── webview2/x64/               # Windows only: WebView2 Fixed Version Runtime
├── webview2/x86/               # Windows only: 32-bit WebView2 runtime
├── msedgewebview2.exe          # Windows only: flat-root runtime shim
├── dotnet/dotnet.exe           # Windows only: .NET Desktop Runtime 8.0.11
└── ...
```

### FFmpeg platform keys

The **runtime** folder name is fixed by `static_ffmpeg.run.get_platform_key()`:

| Platform | Runtime folder |
|---|---|
| Linux | `static_ffmpeg/bin/linux` |
| Windows (both arches) | `static_ffmpeg/bin/win32` |
| macOS Intel | `static_ffmpeg/bin/darwin` |
| macOS Apple Silicon | `static_ffmpeg/bin/darwin_arm64` |

The **build-time cache** is split per architecture:

| Cache directory | Contents |
|---|---|
| `build/runtime-cache/linux/` | Linux amd64 static build (johnvansickle) |
| `build/runtime-cache/linux-i386/` | Linux i386 (i686) static build |
| `build/runtime-cache/win32/` | Windows amd64 (`PE32+`) |
| `build/runtime-cache/win32-i386/` | Windows i386 (`PE32`) — from `yt-dlp/FFmpeg-Builds` |
| `build/runtime-cache/darwin/` | macOS Intel (`Mach-O x86_64`) |
| `build/runtime-cache/darwin_arm64/` | macOS Apple Silicon (`Mach-O arm64`) |

Override with `VYDRILL_FFMPEG_DIR=/path/to/binaries`.

> **Do not** use `zackees/ffmpeg_bins` `v8.0/win32.zip` for the 32-bit Windows
> build — that asset is misnamed and is actually a **PE32+ x86-64** binary.
> `build_installers.py::_assert_binary_arch()` raises `SystemExit` when the
> bundled ffmpeg does not match the target architecture, so this cannot ship
> silently.

---

## Main Build Script

`build/scripts/build_installers.py` — Linux (and Windows via Wine).

### Usage

```bash
# Build everything for the current platform
python build/scripts/build_installers.py

# Build only for amd64
python build/scripts/build_installers.py --arch amd64

# Build only for i386 (Linux only; needs an i386 toolchain)
python build/scripts/build_installers.py --arch i386

# Skip PyInstaller (use existing build output)
python build/scripts/build_installers.py --skip-pyinstaller

# Skip .deb or .msi
python build/scripts/build_installers.py --skip-deb --skip-msi

# Build only portable tar.xz
python build/scripts/build_installers.py --skip-deb --skip-msi --skip-tar
```

### Options

| Option | Description |
|--------|-------------|
| `--skip-pyinstaller` | Skip PyInstaller build, use existing `dist/installer-<platform>-<arch>/` output |
| `--skip-deb` | Skip .deb package build |
| `--skip-msi` | Skip .msi package build |
| `--skip-tar` | Skip .tar.xz portable archive build |
| `--arch amd64\|i386\|both` | Target architecture(s). Default `both` |
| `--platform linux\|windows\|both` | Target platform(s). Default `both` |

The PyInstaller bundle is always a **one-directory** build. The engine, the
JavaScript runtime, the challenge solver and FFmpeg are collected next to the
executable, and the installers are built from that tree — a single-file
executable would have to unpack them into a temporary directory on every
start, which breaks the bundle health checks and the path assumptions in the
shell.

---

## Platform-Specific Build Notes

### Linux (.deb + .tar.xz)

**Requirements:**
- Linux host (amd64 or i386)
- `pyinstaller`, `dpkg-deb`, `fakeroot`, `tar`, `xz`
- For the i386 target: `dpkg --add-architecture i386` and the i386 GTK/WebKit
  development packages

**amd64:** Builds natively on any x86_64 Linux system.
```bash
python build/scripts/build_installers.py --arch amd64 --platform linux
```

**i386 (32-bit):** Ubuntu's `python3.12` packages for i386 and amd64 conflict
(`Conflicts: python3.12:i386`), so the system interpreter cannot simply be
swapped.

Use the dedicated build script, which stages a **private, extracted i386
Python** and leaves the system Python completely untouched:

```bash
python3 scripts/build_i386_linux.py --yes
```

This script:
1. Downloads the i386 Python runtime `.deb` packages
2. Extracts them into a private prefix (`$HOME/python312-i386/`, override
   with `VYDRILL_I386_PYTHON_PREFIX`)
3. Removes the PEP 668 marker so `pip` works
4. Installs PyInstaller + dependencies directly into the extracted Python
5. Stages the i386 PyGObject bindings via a `.pth` file
6. Runs the build with the extracted i386 interpreter

The build then:
- Derives the `libpython` path from `sys.executable` and replaces PyInstaller's
  cached (possibly 64-bit) copy
- Adds `/usr/lib/i386-linux-gnu` to `LD_LIBRARY_PATH`
- Filters out wrong-architecture GI binaries with `_is_64bit_binary()` and
  purges 64-bit libraries from `_internal/` after the build
- Collects the i386 WebKitGTK closure and typelibs

Result: **0** 64-bit ELFs and **188** 32-bit ELFs in the i386 bundle;
`libpython3.12.so.1.0` and `libwebkit2gtk-4.1.so.0` are both `Intel 80386`.

### Windows (.msi + .tar.xz)

**Requirements (Linux build host):**
- Wine with two prefixes (64-bit and 32-bit), each with an embeddable
  Windows Python 3.12
- `msitools` (for `wixl`) — the native Linux MSI compiler
- The Windows Python wheels, downloaded with:
  ```bash
  pip download --only-binary=:all: --platform win_amd64 \
      --python-version 3.12 --implementation cp --abi cp312 <packages>
  ```
  and unpacked into the prefix's `site-packages`

**Build:**
```bash
python build/scripts/build_windows.py --arch both
```

`build_windows.py`:
1. Syncs the repository into `C:\vydrill` inside each Wine prefix
2. Runs PyInstaller under Wine with the Windows hooks
3. Adds the bundled WebView2 runtime and .NET runtime to the bundle
4. Removes the loaders of the other architectures and the `*.bak` backups
5. Builds the `.msi` with `wixl` on the Linux host
6. Builds the `.tar.xz` portable archive

**Important details:**
- The PyInstaller spec inside Wine must use
  `hookspath=['C:/vydrill/build/scripts/hooks']` and the runtime hooks
  `qt_blocker_hook.py`, `pyi_rth_dotnet.py` and `pyi_rth_pywebview.py`.
- `pyi_rth_dotnet.py` sets `DOTNET_ROOT` and adds
  `clr.AddReference('Microsoft.Win32.SystemEvents')`.
- The WebView2 loader DLL **must** match the bundled runtime version. Use the
  NuGet SDK `Microsoft.Web.WebView2` **1.0.4370.26** (not 1.0.3179.45) for the
  Fixed Version Runtime `158.0.4370.45`.
- pywebview's `edgechromium.py` appends loader directories in the fixed order
  `('win-arm64', 'win-x64', 'win-x86')`. That puts the ARM64 loader into an
  x64 process and produces `0x8007000B`. `build/scripts/patch_pywebview.py`
  rewrites the order so that the loader of the **running process** comes
  first. The architecture must be read from the process (the width of a
  pointer), not from `platform.machine()`: on Windows that reports the
  architecture of the *host*, so a 32-bit interpreter under WOW64 on a
  64-bit Windows reports `AMD64` and would load the x64 loader.
- Each Windows bundle ships **only** the WebView2 loader of its own
  architecture. `build_windows.py` removes the other two loader folders and
  the `*.bak` build backups after PyInstaller has run.
- `resolve_icon()` must return `assets/icon.ico` on Windows —
  `System.Drawing.Icon` rejects a PNG.
- MSI install logs must use a `Z:\...` path (the mapped host path);
  `C:\tmp\...` paths fail.

**Alternative: a native Windows host**

If you build on Windows, install the WiX toolset and use
`build_installers.py`:

```cmd
cd C:\vydrill
build-venv\Scripts\python.exe build\scripts\build_installers.py ^
    --arch amd64 --platform windows --skip-deb --skip-tar
```

### macOS (.app + .dmg)

**Requires a macOS host.** `build/scripts/build_macos.py` uses `hdiutil`,
`codesign`, `xcrun notarytool`, `sips` and `iconutil`.

```bash
python build/scripts/build_ui.py          # build the frontend first
python build/scripts/build_macos.py --arch both \
    --sign-identity "Developer ID Application: VyDrill Team (TEAMID)" \
    --notary-profile vydrill-notary
```

Full procedure, prerequisites and verification: **`BUILD_MACOS_RUNBOOK.md`**.

---

## Signing

`scripts/sign_installers.sh` handles the Linux and Windows formats:

```bash
VYDRILL_CERT_PASS='...' ./scripts/sign_installers.sh \
    --gpg-key 1600BAA9C673E1A4 \
    --cert certs/codesign.pfx \
    --ca-file certs/codesign.crt
```

| Option | Description |
|--------|-------------|
| `--gpg-key <key-id>` | GPG key for the `.deb` and `.tar.xz` signatures. Required |
| `--cert <pfx>` | PKCS#12 certificate for the Authenticode `.msi` signature |
| `--cert-pass <password>` | Password for the `.pfx`. Prefer `VYDRILL_CERT_PASS`; without either, the script prompts without echoing |
| `--ca-file <crt>` | CA file used for the post-sign verification |
| `--sign-role <role>` | `dpkg-sig` role. Default `builder` |
| `--timestamp <url>` | RFC3161 timestamp server. Default `http://timestamp.digicert.com` |
| `--skip-existing-msi` | Leave already-signed `.msi` files alone |

The certificate password is a secret. It is never written to this
repository, and the release pipeline reads it from the `VYDRILL_CERT_PASS`
environment variable (or from a CI secret of the same name).

The script is **idempotent**: stale `_gpg*` ar members are stripped from a
`.deb` before re-signing, so a repeated run always leaves exactly one
signature.

The script also runs an **integrity pre-flight** before it signs anything:

- every `.tar.xz` must pass `xz -t`
- every `.deb` must pass `dpkg-deb --info`

If any artefact fails, the script prints the failure and exits non-zero
**without signing anything**. This matters because a valid signature over a
truncated archive is worse than an unsigned one — it tells the user the
download is trustworthy when it is not.

```
==> Integrity OK: vydrill-1.0.0-linux-amd64.tar.xz
==> Integrity OK: vydrill-1.0.0-linux-i386.tar.xz
==> Integrity OK: vydrill-1.0.0-windows-amd64.tar.xz
==> Integrity OK: vydrill-1.0.0-windows-i386.tar.xz
==> Integrity OK: vydrill-1.0.0-linux-amd64.deb
==> Integrity OK: vydrill-1.0.0-linux-i386.deb
```

### Verification

```bash
# .deb
dpkg-sig --verify apps/installers/vydrill-1.0.0-linux-amd64.deb
dpkg-sig --verify apps/installers/vydrill-1.0.0-linux-i386.deb

# .tar.xz
gpg --verify apps/installers/vydrill-1.0.0-linux-amd64.tar.xz.asc \
             apps/installers/vydrill-1.0.0-linux-amd64.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-linux-i386.tar.xz.asc \
             apps/installers/vydrill-1.0.0-linux-i386.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-windows-amd64.tar.xz.asc \
             apps/installers/vydrill-1.0.0-windows-amd64.tar.xz
gpg --verify apps/installers/vydrill-1.0.0-windows-i386.tar.xz.asc \
             apps/installers/vydrill-1.0.0-windows-i386.tar.xz

# .msi
osslsigncode verify -CAfile certs/codesign.crt \
    -in apps/installers/vydrill-1.0.0-windows-amd64.msi
osslsigncode verify -CAfile certs/codesign.crt \
    -in apps/installers/vydrill-1.0.0-windows-i386.msi

# archive integrity (must pass before the signature means anything)
for f in apps/installers/*.tar.xz; do xz -t "$f"; done
```

> The signing certificate is **self-signed**, so its chain is untrusted by
> default. Always verify with `-CAfile certs/codesign.crt`.

macOS artifacts use Apple's own signature and notarization and need no
separate GPG/Authenticode signature.

### GPG public key

`certs/vydrill-release-signing-key.asc` — export the public key so others can
verify:

```bash
gpg --import certs/vydrill-release-signing-key.asc
```

Key: `0D1EA4C6C04EA311D9EFEE451600BAA9C673E1A4` / `1600BAA9C673E1A4`
uid: `VyDrill Release Signing Key <release@vydrill.io>` (RSA 4096, no passphrase)

---

## Testing

### Bundle health check (automated)

`build/scripts/verify_bundle_health.py` launches a frozen bundle detached,
waits for the bridge to listen, and queries `diagnostics.health`:

```bash
python build/scripts/verify_bundle_health.py \
    --bundle /path/to/extracted/bundle \
    --expect-source static-ffmpeg \
    --expect-arch i386
```

It hides the system FFmpeg (`PATH=/usr/bin:/bin`, `GI_TYPELIB_PATH=""`,
`XDG_DATA_DIRS=/nonexistent`) so a pass proves the bundle is genuinely
self-contained.

The Windows bundle is built with `console="False"`, so `sys.stdout` is
`None` inside it and there is nothing to scrape. The bridge address is
therefore read from the **instance lock file** `<data-root>/vydrill.lock`
(JSON with `pid`, `port`, `token`), which every platform writes. The same
tool runs a Windows bundle under Wine:

```bash
python build/scripts/verify_bundle_health.py \
    --bundle /path/to/extracted/windows-bundle \
    --wine --wine-prefix ~/.wine-py312 \
    --expect-source static-ffmpeg --expect-arch amd64
```

### End-to-end download job (automated)

A bundle can be structurally perfect and still fail to download anything.
`build/scripts/run_bundle_job.py` launches a shipped bundle exactly as a
user launches it, creates a job through the very same bridge command the
interface uses, and polls it until it reaches a terminal state:

```bash
# a Linux bundle
python build/scripts/run_bundle_job.py \
    --bundle /tmp/bundle-linux-amd64 \
    --out /tmp/vydrill-out

# a Windows bundle, under Wine
python build/scripts/run_bundle_job.py \
    --bundle /tmp/bundle-windows-amd64 --exe vydrill.exe \
    --wine --wine-prefix ~/.wine-py312 \
    --out /tmp/vydrill-out
```

The probe fails unless the job reaches `COMPLETED`, the media really lands
on disk, and the bundle reports a healthy FFmpeg, a JavaScript runtime and
a challenge solver. The video used is *Me at the zoo* — public, tiny, and
it exercises the whole pipeline (discovery, the YouTube challenge solver,
the JavaScript runtime, the download, the FFprobe verification and the
media write).

### Architecture audit

```bash
file apps/installers/vydrill-1.0.0-linux-amd64.deb     # ELF 64-bit … x86-64
file apps/installers/vydrill-1.0.0-linux-i386.deb      # ELF 32-bit … Intel 80386
file apps/installers/vydrill-1.0.0-windows-amd64.msi   # PE32+ executable
file apps/installers/vydrill-1.0.0-windows-i386.msi    # PE32 executable … Intel 80386
```

### Platform- and architecture-purity audit

A bundle must not carry a binary the target cannot load: no Windows PE file
in a Linux bundle, no ELF file in a Windows bundle, no 64-bit binary in
an i386 bundle, and no Mach-O of the wrong CPU type in a macOS bundle. The
same check is a **build gate** — `build_installers.py`, `build_windows.py`
and `build_macos.py` refuse to package an impure bundle — and it can be
run against an extracted bundle on its own:

```bash
# a Linux bundle (an i386 bundle also gets the 64-bit check)
python build/scripts/bundle_audit.py \
    --root /tmp/bundle-linux-amd64 --platform linux --arch amd64

# a Windows bundle
python build/scripts/bundle_audit.py \
    --root /tmp/bundle-windows-i386 --platform windows --arch i386 \
    --allow webview2/x86/dual_engine_adapter_x64.dll

# a macOS bundle (a universal binary satisfies both architectures)
python build/scripts/bundle_audit.py \
    --root dist/installer-macos-arm64/VyDrill.app --platform macos --arch arm64
```

The command exits non-zero and names every offending file when the bundle
is not pure. The single `--allow` exception is Microsoft's own
`webview2/x86/dual_engine_adapter_x64.dll`: the 32-bit WebView2 Fixed
Version Runtime drives a 64-bit browser process, so Microsoft ships that
adapter as part of the x86 layout.

What the build scripts prune to keep the bundles pure:

| Foreign payload | Removed by |
|-----------------|-----------|
| `_internal/webview/lib/**` (Windows/Android pywebview data) | `build_installers.py::_prune_windows_only_webview_libs()` |
| `_internal/webview/lib/runtimes/<other rid>/` | `build_windows.py::_prune_bundle()` |
| `_internal/clr_loader/ffi/dlls/<other arch>/` | `build_windows.py::_prune_bundle()` |
| `**/*.bak` (build backups) | `build_windows.py::_prune_bundle()` |

### .deb Installation Test
```bash
sudo dpkg -i apps/installers/vydrill-1.0.0-linux-amd64.deb
vydrill --version
vydrill  # should open the GUI window
sudo apt-get remove -y vydrill
```

For the 32-bit package, install it on a 32-bit system (or a 64-bit system with
i386 support enabled):
```bash
sudo dpkg --add-architecture i386
sudo dpkg -i apps/installers/vydrill-1.0.0-linux-i386.deb
vydrill --version
```

### .tar.xz Portable Test
```bash
tar -xJf apps/installers/vydrill-1.0.0-linux-amd64.tar.xz
cd vydrill-1.0.0-linux-amd64/
./vydrill --version
./vydrill  # should open the GUI window
```

For the 32-bit archive, run it under the 32-bit loader on a multilib host:
```bash
tar -xJf apps/installers/vydrill-1.0.0-linux-i386.tar.xz
cd vydrill-1.0.0-linux-i386/
linux32 ./vydrill --version
```

### .msi Installation Test (on Windows)
```cmd
msiexec /i vydrill-1.0.0-windows-amd64.msi /qn
vydrill --version
vydrill  # should open the GUI window
```

### .msi Installation Test (automated, under Wine)

`build/scripts/verify_msi_install.sh` creates a **clean** Wine prefix,
installs the MSI with `msiexec`, checks the installed payload, audits it
for foreign binaries, and then runs a real download job **from the
installed tree** — not from the staging directory:

```bash
bash build/scripts/verify_msi_install.sh \
    apps/installers/vydrill-1.0.0-windows-amd64.msi amd64
bash build/scripts/verify_msi_install.sh \
    apps/installers/vydrill-1.0.0-windows-i386.msi i386
```

A third argument selects the prefix (default
`/tmp/vydrill-msi-test-<arch>`). The i386 package is installed into a
**32-bit** prefix on purpose: the WebView2 runtime and the .NET runtime
inside the package are 32-bit, and mixing the two is exactly the defect
this test exists to catch.

### Native Windows verification (on a real Windows 10/11 machine)

Everything above runs on the build machine.  The one thing it cannot do is
prove that an installer works on the hardware the user actually has, and two
things make that hard to check by hand:

* the Windows bundle is built with `console="False"`, so it has **no console
  output at all** — there is nothing to paste into a bug report;
* its embedded WebView2 runtime cannot start under Wine, so the windowed
  application cannot be driven there either.

`build/scripts/verify_windows_bundle.ps1` solves both.  It needs **nothing
but Windows**: PowerShell ships with Windows 10 and Windows 11, so it runs on
a clean target machine with no Python, no .NET SDK and no extra tooling.

```powershell
# the installed tree
powershell -ExecutionPolicy Bypass -File build\scripts\verify_windows_bundle.ps1 `
    -Bundle "C:\Program Files\VyDrill" -ExpectArch amd64 -RunJob

# an extracted portable archive
powershell -ExecutionPolicy Bypass -File build\scripts\verify_windows_bundle.ps1 `
    -Bundle C:\Users\you\Downloads\vydrill-1.0.0-windows-amd64 -RunJob
```

It launches the bundle exactly as a user would, finds the bridge through the
instance lock file (`<data-root>\vydrill.lock`), and then checks **every red
row the Diagnostics screen can show**:

| Check | What it proves |
| --- | --- |
| FFmpeg and FFprobe `found` | the two binary rows are green |
| both resolve *inside* the bundle | the installation is self-contained |
| JavaScript runtime `available` | the third row is green |
| challenge solver `solver_available` | the fourth row is green |
| database `healthy` | the fifth row is green |
| architecture matches | the 32-bit package does not run as 64-bit |

With `-RunJob` it then performs a **real download** through the same command
the interface uses and waits for the job to reach `COMPLETED`.  That is the
check that catches the "lots of red errors" surface, because every red error
row in the queue was a job that ended in `FAILED`.

Finally it scans the application's own log (`<data-root>\logs\vydrill.log`)
for `ERROR` records and **prints every one of them**, so the report contains
the actual error text rather than a paraphrase.  The script exits `0` on
`RESULT: PASS` and `1` on `RESULT: FAIL`, and it prints the working folder
it kept so the log and the database can be inspected afterwards.

### Full installer sweep

`build/scripts/verify_installers.sh` runs every structural check against the
**shipped** files in `apps/installers/` — archive integrity, signatures,
payload presence, platform-/architecture-purity, the locale-encoding fix
inside the shipped PYZ, the WOW64 process-architecture fix, the WebView2
loader purity and the checksums:

```bash
bash build/scripts/verify_installers.sh
```

It prints a `passed:` / `failed:` summary and exits non-zero on any
failure.

---

## Build Output Verification

After a successful build, verify:
1. `apps/installers/` contains all expected files
2. Each package installs and runs without errors
3. `vydrill --version` outputs `VyDrill 1.0.0`
4. The GUI window opens (native web view) with the title
   `VyDrill — From Stream to Storage`
5. No system Python is required (test on a clean VM)
6. The bundled FFmpeg/FFprobe resolve to the bundle's own
   `static_ffmpeg/bin/<platform-key>/` — not the system copy
7. The reported architecture matches the bundle (a 32-bit bundle must report
   `i386`, not `x86_64`)

> **Architecture reporting:** `backend/vydrill_engine/platform/paths.py::detect_arch()`
> reports the **process** architecture, not the kernel's. A 32-bit process on a
> 64-bit kernel correctly reports `i386`. This matters because the bundled
> binary lookup (`platform/binaries.py`) keys off the same string.
