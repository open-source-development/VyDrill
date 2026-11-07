# Retired build scripts

Nothing in this directory is part of a build any more. The scripts are kept
for reference and for the history of the release engineering.

## `build-sidecar-pyinstaller.sh`

Built the Python engine as a frozen, single-file executable with PyInstaller
and placed it next to the Tauri host so that Tauri could ship it as a
"sidecar".

It was retired because it was the reason VyDrill needed a separate artefact
per operating system and per CPU:

| Target | Sidecar binary |
| --- | --- |
| `linux-x86_64` | `vydrill-engine-x86_64-unknown-linux-gnu` |
| `linux-arm64` | `vydrill-engine-aarch64-unknown-linux-gnu` |
| `windows-x86_64` | `vydrill-engine-x86_64-pc-windows-msvc.exe` |
| `macos-x86_64` | `vydrill-engine-x86_64-apple-darwin` |
| `macos-arm64` | `vydrill-engine-aarch64-apple-darwin` |

PyInstaller is not a cross-compiler: each binary had to be produced on its own
operating system, which meant five build machines for one release.

## What replaced it

The engine now runs **in-process** inside the Python desktop shell. There is
no sidecar binary to freeze, ship or sign, so the whole application is one
pure-Python wheel:

```
pip install vydrill
vydrill
```

The equivalent of the script's "verify the frozen binary answers a ping"
check now lives in the distribution build: `build/scripts/build_distribution.py`
builds the wheel and the portable bundle, and the continuous integration
pipeline starts the built application and verifies that it answers on the
bridge.

The newline-delimited JSON protocol the sidecar spoke is **not** gone — it is
still the engine's headless protocol (`python -m vydrill_engine`), and the
sidecar tests still cover it.
