# Retired: the Rust/Tauri desktop host

> **Status: retired.** This directory is kept for reference only. It is not
> built, not tested and not shipped by any pipeline. Nothing in the current
> VyDrill tree imports or executes the code here.

## What this was

`tauri-host/` is the original desktop host of VyDrill. It was a Rust
application built with [Tauri 2](https://tauri.app) that:

* created the application window and owned the webview,
* started the Python engine as a **sidecar** process and spoke the
  newline-delimited JSON protocol to it over stdin/stdout,
* held the command allowlist that the webview was allowed to call,
* relayed engine events back to the webview.

## Why it was retired

The Tauri host made every platform-specific installer part of the product:
`.deb` and `.rpm` packages on Linux, `.msi` and `.exe` installers on Windows,
`.dmg` and `.pkg` bundles on macOS, plus per-architecture sidecar binaries.
That is exactly what VyDrill 1.0 was built to avoid: **one** delivery that runs
on every operating system.

The host also duplicated responsibilities the engine already owns. The command
allowlist existed twice — once in Rust and once in the engine — and the two
copies drifted. The engine's own `ipc/server.py` is now the single allowlist,
and the bridge in `apps/desktop/shell/vydrill_desktop/bridge.py` forwards to
it.

## What replaces it

| Concern | Retired host | Current shell |
| --- | --- | --- |
| Window | Tauri webview | `pywebview` — the OS webview (WebView2 / WKWebView / WebKitGTK) |
| Transport | NDJSON over a sidecar pipe | Loopback HTTP + SSE bridge (`bridge.py`) |
| Command allowlist | `ALLOWED_COMMANDS` in Rust | `ipc/server.py` — one allowlist only |
| Packaging | Per-OS installers | One Python distribution (`pip install vydrill`) |

The sidecar protocol itself is **not** dead: `python -m vydrill_engine` still
speaks newline-delimited JSON for headless use and automation. It is now
driven by the bridge rather than by a Rust host.

## Keeping this directory

The source is retained because it documents the original protocol design and
because a future native host may reuse parts of it. It is excluded from
continuous integration and from every build script. If it is ever revived it
must start from a fresh change record against `docs/ARCHITECTURE.md`.
