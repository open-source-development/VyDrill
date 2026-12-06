# Building VyDrill Windows Installers

This document describes how to build VyDrill Windows installers (.msi and .tar.xz)
on a Windows host machine.

## Prerequisites

### 1. Install Python

Download and install Python 3.11+ from https://www.python.org/downloads/windows/

During installation, make sure to:
- Check "Add Python to PATH"
- Install for all users

### 2. Create Build Virtual Environment

```cmd
cd C:\path\to\vydrill
python -m venv build-venv
build-venv\Scripts\activate
```

### 3. Install Python Build Dependencies

```cmd
build-venv\Scripts\pip install pyinstaller yt-dlp pywebview cryptography requests websockets mutagen secretstorage curl_cffi urllib3
```

### 4. Install WiX Toolset

The .msi installer requires the WiX toolset (`candle.exe` and `light.exe`).

Download from: https://wixtoolset.org/releases/

For WiX v3.x:
- Download and install `wix311-binaries.zip` or the MSI installer
- Add `candle.exe` and `light.exe` to your PATH (typically in `C:\Program Files (x86)\WiX Toolset v3.11\bin`)

For WiX v4.x:
- Download and install the latest release
- The `candle` and `light` commands are available after installation

Verify installation:
```cmd
candle -nologo
light -nologo
```

## Build Steps

1. Copy this repository to the Windows machine:
   ```
   xcopy /E /I C:\source\vydrill C:\vydrill
   ```

2. Open a command prompt and navigate to the repository:
   ```cmd
   cd C:\vydrill
   build-venv\Scripts\activate
   ```

3. Build the Windows installers:
   ```cmd
   build-venv\Scripts\python.exe build/scripts/build_installers.py --arch both --platform windows --skip-deb --skip-tar
   ```

   To build only amd64:
   ```cmd
   build-venv\Scripts\python.exe build/scripts/build_installers.py --arch amd64 --platform windows --skip-deb --skip-tar
   ```

   To build only portable .tar.xz (no WiX needed):
   ```cmd
   build-venv\Scripts\python.exe build/scripts/build_installers.py --arch both --platform windows --skip-deb --skip-msi
   ```

### Building the 32-bit (i386) Windows installer

PyInstaller can only target a different architecture when the Python
interpreter itself is that architecture.  A 64-bit Python cannot produce a
32-bit `.exe`, so the i386 build needs a **32-bit Python installation**.

On a 64-bit Windows host, install the 32-bit Python from
https://www.python.org/downloads/windows/ (the "Windows installer (32-bit)"
or "Windows embeddable package (32-bit)") and create a separate venv with it:

```cmd
C:\Python312-32\python.exe -m venv build-venv-i386
build-venv-i386\Scripts\pip install pyinstaller yt-dlp pywebview cryptography requests websockets mutagen secretstorage curl_cffi urllib3
build-venv-i386\Scripts\python.exe build/scripts/build_installers.py --arch i386 --platform windows --skip-deb --skip-tar
```

The build script verifies the resulting executable's architecture and fails
with a clear message if the interpreter architecture does not match the
requested target.

### WiX notes

The generated `.wxs` preserves the PyInstaller bundle's nested directory
structure (`vydrill.exe` plus `_internal/...`).  It also strips the bundled
GTK icon theme and `__pycache__` directories, which keeps the component count
around 1,100 instead of ~60,000.

If `light` reports an error about `WixUIExtension`, either use WiX v3.11+
(installed by default) or drop the `-ext WixUIExtension` argument and remove
the `<UIRef Id="WixUI_Minimal" />` line from the template in
`build/scripts/build_installers.py`.

## Output

Installers are placed in `apps/installers/`:

| File | Description |
|------|-------------|
| `vydrill-1.0.0-windows-amd64.msi` | 64-bit Windows installer |
| `vydrill-1.0.0-windows-i386.msi` | 32-bit Windows installer |
| `vydrill-1.0.0-windows-amd64.tar.xz` | 64-bit portable archive |
| `vydrill-1.0.0-windows-i386.tar.xz` | 32-bit portable archive |

## Signing Windows Installers

Use `signtool` from the Windows SDK to sign the .msi files:

```cmd
signtool sign /a /t http://timestamp.digicert.com /n "VyDrill Team" apps\installers\vydrill-1.0.0-windows-amd64.msi
signtool sign /a /t http://timestamp.digicert.com /n "VyDrill Team" apps\installers\vydrill-1.0.0-windows-i386.msi
```

Verify signature:
```cmd
signtool verify /pa apps\installers\vydrill-1.0.0-windows-amd64.msi
```

## Testing

On a clean Windows machine:

```cmd
msiexec /i vydrill-1.0.0-windows-amd64.msi /qn
vydrill --version
vydrill  # should open the GUI window
```

Or for the portable archive:
```cmd
tar -xJf vydrill-1.0.0-windows-amd64.tar.xz
cd vydrill-1.0.0-windows-amd64\
vydrill.exe --version
vydrill.exe
```

## Notes

- The .msi cannot be built on Linux — it requires WiX toolset which is Windows-only.
- The .tar.xz portable archive can be built on any platform (Linux or Windows).
- For 32-bit Windows builds, use the `i386` arch flag on a 64-bit Windows host (PyInstaller can build 32-bit executables on 64-bit Windows).
- FFmpeg is provisioned at runtime via `static-ffmpeg` — no need to bundle it in the installer.
