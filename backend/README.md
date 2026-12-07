# VyDrill Engine

The Python media engine for **VyDrill — From Stream to Storage**.

The engine is composed **in-process** by the desktop shell
(`apps/desktop/shell/vydrill_desktop`), and it also speaks a versioned
newline-delimited JSON protocol over stdin/stdout
(`vydrill_engine.ipc.protocol`) for automation and for the test harnesses.
It owns:

- **Source adapters** — discovering and retrieving permitted media, from any
  site yt-dlp supports
- **The job queue** — persistent, bounded-concurrency, cancellable
- **Media processing** — FFprobe inspection and FFmpeg merge / remux / transcode
  / audio extraction
- **Persistence** — SQLite with versioned migrations
- **Diagnostics** — structured logs and redacted support bundles

## Install (development)

The engine ships as part of the single `vydrill` distribution. For
development, install it from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Run standalone

```bash
vydrill-engine
# or
python -m vydrill_engine
```

The process reads NDJSON requests on stdin and writes NDJSON responses and
events on stdout. **stdout carries protocol traffic only** — logs go to stderr
and to the rotating log file in the data root.

## Protocol

Request:

```json
{"protocol_version": 1, "request_id": "r-1", "type": "source.discover", "payload": {"url": "https://..."}}
```

Response:

```json
{"protocol_version": 1, "request_id": "r-1", "type": "response", "ok": true, "payload": {}}
```

Event:

```json
{"protocol_version": 1, "request_id": "", "type": "job.progress", "payload": {"job_id": "...", "percent": 42}}
```

A request whose `protocol_version` the engine does not speak is rejected with
`PROTOCOL_INVALID`. The same allowlist and error mapping serve every
transport, because `IpcServer.handle_message` is the single dispatch point.

The engine's own allowlist is the single source of truth — see
`backend/vydrill_engine/ipc/server.py` for the full command list, and
`backend/vydrill_engine/ipc/protocol.py` for the frame format.

## Data roots

The engine stores its data in the OS-standard location by default. Two
environment variables override it on **every** operating system, which is how
the automated harnesses keep out of a real user profile:

| Variable | Holds |
| -------- | ----- |
| `VYDRILL_DATA_ROOT` | The database, downloads, logs, cache and temp files |
| `VYDRILL_CONFIG_ROOT` | The settings and profiles |

## Tests

```bash
python -m pytest
```

Run from the repository root; the suite covers both `backend/tests` and
`apps/desktop/shell/tests`.
