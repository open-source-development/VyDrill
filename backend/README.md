# VyDrill Engine

The Python media engine for **VyDrill — From Stream to Storage**.

This package runs as a sidecar process launched by the Tauri desktop host and
communicates over a versioned newline-delimited JSON protocol
(`vydrill_engine.ipc.protocol`). It owns:

- **Source adapters** — discovering and retrieving permitted media
- **The job queue** — persistent, bounded-concurrency, cancellable
- **Media processing** — FFprobe inspection and FFmpeg merge / remux / transcode
- **Persistence** — SQLite with versioned migrations
- **Diagnostics** — structured logs and redacted support bundles

## Install (development)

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
and to `~/.local/share/VyDrill/logs/vydrill.log`.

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

See `docs/ARCHITECTURE.md` for the full command list.
