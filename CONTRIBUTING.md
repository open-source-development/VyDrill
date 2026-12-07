# Contributing to VyDrill

Thank you for taking the time to help. VyDrill is a local-first media
acquisition and processing application: a React + TypeScript interface on top
of a pure-Python media engine, with a native desktop shell and an Android
build that share the same engine.

This document explains how to get the project running, how the code is laid
out, and what a pull request is expected to contain.

---

## Table of contents

- [Code of conduct](#code-of-conduct)
- [Licence](#licence)
- [Before you start](#before-you-start)
- [Setting up the project](#setting-up-the-project)
- [Running the application](#running-the-application)
- [Tests, linting and type checks](#tests-linting-and-type-checks)
  - [What continuous integration runs](#what-continuous-integration-runs)
- [Repository layout](#repository-layout)
- [How a change is structured](#how-a-change-is-structured)
- [Commit and pull request conventions](#commit-and-pull-request-conventions)
- [Reporting a bug](#reporting-a-bug)
- [Building the release artefacts](#building-the-release-artefacts)
- [Security](#security)

---

## Code of conduct

By participating you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md).

## Licence

VyDrill is distributed under the **VyDrill Educational Use Licence** in
[`LICENSE`](LICENSE). It is not an OSI-approved open-source licence, and it
does **not** grant the right to redistribute the project or to publish a
modified version.

If you would like to contribute, you are asked to agree that your contribution
is licensed under the same terms. Open a pull request and the licence
acceptance is part of the template. If you need different terms — a
commercial licence, a redistribution right, or an open-source relicensing of
the project — say so in the pull request and it will be discussed before any
code is merged.

---

## Before you start

| You want to change | You need |
| ------------------ | -------- |
| The interface | Node.js ≥ 20, Python ≥ 3.11 |
| The engine or the shell | Python ≥ 3.11 |
| The Android application | The Android SDK/NDK, `python-for-android`, JDK 17 |
| The desktop installers | PyInstaller, a platform toolchain, and GPG (see [below](#building-the-release-artefacts)) |

There is **no Rust toolchain** and **no native compiler step** for the
application itself. The Tauri/Rust host that VyDrill shipped before 1.0.0 was
retired and has been removed from the tree entirely; the pure-Python shell in
`apps/desktop/shell/` is the only desktop host.

---

## Setting up the project

### 1. The engine and the desktop shell

```bash
python3 -m venv --system-site-packages backend/.venv
source backend/.venv/bin/activate
pip install -e ".[dev,ffmpeg]"
pip install "yt-dlp-ejs>=0.8.0"        # the JavaScript challenge solver
```

`--system-site-packages` is recommended on Linux because the GTK bindings
(`python3-gi`) live in the system Python's package directory, which a virtual
environment does not see by default. Without them the native window cannot
open. The launcher repairs this by itself, so a plain `python3 -m venv` also
works for running the application — but the explicit form is what CI uses.

### 2. The interface

```bash
npm --prefix apps/desktop/frontend ci
npm --prefix apps/desktop/frontend run build
python build/scripts/build_ui.py
```

`build_ui.py` copies the compiled interface into
`apps/desktop/shell/vydrill_desktop/static/`, which is the directory the
application actually serves. **That directory is tracked in git** — it is what
lets a user run VyDrill with nothing but Python installed. If you change the
interface, rebuild it and commit the result together with your source
change.

### 3. Platform prerequisites for the native window

| Platform | Packages |
| -------- | -------- |
| Debian / Ubuntu | `libwebkit2gtk-4.1-0 gir1.2-webkit2-4.1 gir1.2-javascriptcoregtk-4.1 gir1.2-gtk-3.0 python3-gi python3-gi-cairo` |
| Fedora | `webkit2gtk4.1 gtk3 python3-gobject` |
| Arch | `webkit2gtk-4.1 gtk3 python-gobject` |
| macOS | none — WKWebView ships with the system |
| Windows | none — the WebView2 runtime is provisioned by the installer |

The WebKitGTK runtime has two halves installed by two different packages: the
shared libraries and the GObject-introspection typelibs. The libraries alone
are not enough — without the typelibs the window cannot be opened.

---

## Running the application

```bash
# From the repository root, with the virtual environment active:
vydrill
```

Other ways in:

```bash
./run.sh                  # macOS / Linux — sets the environment up and starts
./run.sh --browser        # same application, in a local browser instead of a window
./run.sh --no-window      # the local service only, no window
vydrill --port 43377      # bind a known port on the loopback interface
```

The browser surface is **not** a second implementation. It is the same
production frontend bundle, the same Python engine and the same bridge, served
over `http://127.0.0.1:<port>/`.

---

## Tests, linting and type checks

Run these four before you open a pull request. They are exactly what CI runs.

```bash
# Python — the engine and the desktop shell
pytest

# Python — lint and types
ruff check .
mypy

# Frontend — lint, types and tests
npm --prefix apps/desktop/frontend run lint
npm --prefix apps/desktop/frontend run typecheck
npm --prefix apps/desktop/frontend test
```

A few things to know about the suite:

- The frontend suite contains a **live integration test** that starts the real
  Python engine. The engine and its dependencies must be installed.
- Tests marked `network` need real network access; tests marked `slow` take
  longer than the default budget. Both are opt-in:
  `pytest -m "not network"`.
- The engine tests are under `backend/tests/`, the shell tests under
  `apps/desktop/shell/tests/`.
- The media tests need **FFmpeg and FFprobe** on the machine. They skip
  themselves when the tools are absent, so install them before you trust a
  green run: `apt install ffmpeg`, `brew install ffmpeg` or
  `choco install ffmpeg`.

### What continuous integration runs

| Workflow | Runner | What it covers |
| -------- | ------ | -------------- |
| `ci.yml` — *Lint and type check* | Linux | `ruff` and `mypy` |
| `ci.yml` — *Python 3.11 / 3.12* | Linux, Windows | the whole test suite |
| `ci.yml` — *Frontend* | Linux | lint, types, tests, production build |
| `ci.yml` — *Distribution* | Linux | the wheel, the source distribution, the portable bundle |
| `ci.yml` — *Repository hygiene* | Linux | dependency audits, secret scans, packaging guards |
| `ci-macos.yml` — *Python 3.12* | macOS (Intel) | the whole test suite |

Two details are worth knowing:

- **FFmpeg is provisioned on every runner.** The engine needs FFmpeg and
  FFprobe to probe a file, to discover the formats it may offer and to
  convert anything; the installers bundle them. The test environment
  therefore installs them too, with the package manager of the runner
  (`.github/actions/provision-ffmpeg`). Without them the media tests would
  quietly skip themselves, and the coverage would silently disappear.
- **The macOS leg has a workflow of its own.** The macOS runner pool is the
  scarcest resource in the hosted fleet, and a job that waits for a runner
  can be cancelled by the platform before it is ever scheduled. Running the
  macOS leg on its own — as a single job, and additionally on a nightly
  schedule — keeps a starved runner from turning the main matrix red.
- **The macOS job runs on the Intel image.** `macos-latest` points at the
  Apple Silicon image, and the hosted arm64 macOS capacity is currently so
  constrained that a job waiting for one is cancelled after fifteen minutes
  with *"The job was not acquired by Runner of type hosted even after
  multiple attempts"*. The Intel image (`macos-26-intel`) is a separate,
  healthy pool. The suite is architecture-independent; the parts of the
  macOS build that are not are covered by `build/scripts/build_macos.py`,
  which needs a macOS host with a signing identity.

Every failing job publishes the names of the failing tests in its job summary
and as annotations on the check, so a failure can be diagnosed without access
to the private logs.

---

## Repository layout

```text
VyDrill/
├── apps/
│   ├── desktop/
│   │   ├── frontend/          React + TypeScript interface (the source)
│   │   └── shell/             pure-Python desktop shell, bridge and window
│   ├── Mobile_apk/            the Android build (python-for-android)
│   └── installers/            the built release artefacts (not in git)
├── backend/
│   ├── vydrill_engine/        the media engine
│   └── tests/                 the engine's tests
├── build/
│   ├── scripts/               build, verify and packaging scripts
│   ├── manifests/             the pinned FFmpeg manifests
│   └── patches/               the build-time patches
├── certs/                     the PUBLIC release keys only
├── docs/                      architecture, release notes and screenshots
├── scripts/                   signing, publishing and platform preparation
├── tools/ffmpeg/              FFmpeg manifests and licences
└── pyproject.toml             the single distribution definition
```

The retired Rust/Tauri host and the retired PyInstaller sidecar build were
removed from the tree; the engine is composed in-process by the shell now.

### The layers

| Layer | Directory | Responsibility |
| ----- | --------- | -------------- |
| Interface | `apps/desktop/frontend/` | React + TypeScript, Tailwind, semantic theme tokens |
| Shell | `apps/desktop/shell/vydrill_desktop/` | Native window, loopback bridge, static assets |
| Engine | `backend/vydrill_engine/` | Source adapters, queue, SQLite, FFmpeg, diagnostics |
| Build | `build/scripts/` | Frontend build, PyInstaller packaging, installer sweeps |

The frontend **never** speaks to the engine directly. It talks to the bridge
over a small, explicitly allowlisted HTTP + server-sent-events protocol, and
the bridge is the only caller of `IpcServer.handle_message()`.

---

## How a change is structured

### Changing the interface

1. Change the source under `apps/desktop/frontend/src/`.
2. Add or update the Vitest test next to it.
3. Rebuild: `npm --prefix apps/desktop/frontend run build && python build/scripts/build_ui.py`.
4. Commit the rebuilt `apps/desktop/shell/vydrill_desktop/static/` files
   alongside your source change.

### Changing the engine

1. Change the code under `backend/vydrill_engine/`.
2. Add a test under `backend/tests/`. A bug fix gets a test that fails before
   the fix and passes after it — that is the rule, not a suggestion.
3. If you add a bridge command, add it to the allowlist and cover it.

### Changing the build or the packaging

The build scripts are strict on purpose:

- `build/scripts/bundle_audit.py` is the **platform- and architecture-purity
  gate**. A bundle that carries a foreign binary — a PE file in a Linux
  bundle, a 64-bit binary in an i386 bundle — is rejected *before* it is
  packaged and signed.
- `build/scripts/verify_installers.sh` is the full structural sweep over
  `apps/installers/`.
- `build/scripts/verify_bundle_health.py` checks a finished bundle's JS
  runtime, challenge solver and FFmpeg source.
- `build/scripts/run_bundle_job.py` launches a bundle exactly as a user would
  and runs a real download job to `COMPLETED`.

A change to the packaging is not finished until the sweep passes.

### Coding style

- Python: `ruff` with the rules configured in `pyproject.toml`. Line length
  100. Type annotations on every public function — `mypy` runs with
  `disallow_untyped_defs = true`.
- TypeScript: the ESLint and TypeScript configurations in
  `apps/desktop/frontend/`.
- Comments explain **why**, not what. Where a workaround exists for a quirk
  of an operating system or of a third-party library, say so and name the
  quirk — that is the only way the next person can tell a deliberate
  decision from an accident.
- English is the language of the code, the comments and the documentation.

---

## Commit and pull request conventions

Commits use the Conventional Commits prefix:

```text
feat(engine): add a source adapter for <site>
fix(media): decode FFprobe JSON as UTF-8 on Windows
docs(readme): document the native Windows verifier
build(installer): prune the foreign WebView2 loaders
chore(deps): bump yt-dlp to 2026.10.26
```

A pull request should:

1. **Do one thing.** A refactor and a behaviour change belong in two pull
   requests.
2. **Explain the why.** The description says what changed, why it changed,
   and how it was verified. "Fixed the bug" is not a description.
3. **Come with tests.** New behaviour gets a test; a bug fix gets a test that
   reproduces the bug.
4. **Not include build output** unless the output is tracked on purpose — the
   compiled interface under `apps/desktop/shell/vydrill_desktop/static/` is
   the one exception.
5. **Not include secrets.** No keys, no certificates, no `.env` files. See
   [`SECURITY.md`](SECURITY.md).

If you are unsure whether a change is wanted, open an issue first. A pull
request that is closed with an explanation is not a wasted pull request.

---

## Reporting a bug

Use the **Bug report** issue template. The most useful thing you can attach
is the diagnostics bundle: open the **Diagnostics** screen and use its export
button. It contains the binary health check, the JavaScript runtime and
solver versions, the FFmpeg capabilities and the recent engine log — and
nothing that identifies the machine.

A good bug report says:

- what you did,
- what you expected,
- what happened instead,
- the operating system, its version and its architecture,
- the diagnostics bundle.

---

## Building the release artefacts

The desktop installers are built per operating system and architecture. The
full documentation is in [`BUILD_INSTALLERS.md`](BUILD_INSTALLERS.md) for
Linux and Windows and [`BUILD_MACOS_RUNBOOK.md`](BUILD_MACOS_RUNBOOK.md) for
macOS.

```bash
# Linux
python build/scripts/build_installers.py --arch amd64

# Windows (run from a Windows host, or under Wine)
python build/scripts/build_windows.py --arch amd64
```

Before any artefact is published it must pass:

```bash
bash build/scripts/verify_installers.sh
```

The signing material is **never** in this repository. `.gitignore` excludes
`*.pfx`, `*.p12`, `*.key`, `*.pem`, `*.jks`, `*.keystore` and `.env*`, and
only the public GPG key (`certs/vydrill-release-signing-key.asc`) and the
public certificate (`certs/codesign.crt`) are tracked. If you ever find
yourself needing to add a private key, stop — that is a bug in the
repository, not a task.

---

## Security

Please do **not** open a public issue for a security problem. Follow the
reporting process in [`SECURITY.md`](SECURITY.md) instead.
