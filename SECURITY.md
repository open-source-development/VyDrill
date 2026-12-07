# Security and Privacy

VyDrill is a local-first native desktop application. Its exact production
frontend can also be opened in a modern browser on the same machine through
the local bridge; that browser is another client of the same Python process,
not a hosted service or a second application. VyDrill has no account system,
no cloud backend and no telemetry. This document describes the threats it is
designed against and the controls that address them.

---

## Table of contents

1. [Product boundary](#1-product-boundary)
2. [Threat model](#2-threat-model)
3. [Privacy](#3-privacy)
4. [Reporting a vulnerability](#4-reporting-a-vulnerability)
5. [Supported versions](#5-supported-versions)

---

## 1. Product boundary

VyDrill retrieves media **only** where the user owns the content, has
permission, or the source explicitly authorises downloading.

It must **not**:

- bypass DRM, paywalls or any technical protection measure;
- bypass authentication controls, age gates or membership restrictions;
- access content the source has marked private or unavailable;
- scrape sites in violation of their terms, `robots.txt` or rate limits.

A URL being publicly viewable does not automatically make it downloadable.
Each source adapter is reviewed individually before it is enabled.

The engine enforces this at the adapter layer: yt-dlp's own extraction
limits apply, and DRM-protected or access-restricted streams are surfaced as
an explicit error rather than worked around.

The universal adapter gives VyDrill coverage of every site yt-dlp supports.
That coverage does **not** relax this boundary — the shared translator maps
DRM, private, members-only, age-restricted, geo-blocked and copyright-blocked
failures onto explicit, non-retryable error codes, and a source whose metadata
reports DRM is refused before any transfer starts.

---

## 2. Threat model

### 2.1 Malicious URLs and SSRF

A desktop app can still be abused to reach services on the user's own
network — routers, NAS devices, cloud metadata endpoints, internal admin
panels. `UrlPolicyService` blocks this.

| Control | Implementation |
| ------- | -------------- |
| Scheme allowlist | Only `https` by default. `file`, `ftp`, `gopher`, `data`, `javascript`, `ws`, `wss` are rejected outright. |
| Loopback blocking | `127.0.0.0/8`, `::1` and the names `localhost`, `localhost.localdomain`, `ip6-localhost`, `ip6-loopback` are blocked by name and by address, so DNS is not required to catch them. |
| Private network blocking | RFC 1918 ranges, carrier-grade NAT, link-local, multicast, reserved and unspecified addresses are rejected. |
| Cloud metadata blocking | `169.254.169.254`, `metadata.google.internal` and friends are blocked by name. |
| IPv4-mapped IPv6 | `::ffff:127.0.0.1` is unwrapped and re-checked, so it cannot bypass the IPv4 rules. |
| DNS rebinding | The hostname is resolved and **every** returned address is checked, not just the first. |
| Host allowlist | Adapters may restrict requests to known official hosts. |
| Redirect re-validation | Each redirect hop is re-checked against the same rules. |

Tests: `backend/tests/test_url_policy.py`.

### 2.2 Shell injection

FFmpeg and FFprobe are always invoked with an **argument list**, never a
shell command string.

```python
# Correct — no shell, no interpolation.
subprocess.run([ffmpeg, "-i", user_supplied_path, output], shell=False)

# Never done anywhere in VyDrill.
subprocess.run(f"ffmpeg -i {user_supplied_path}", shell=True)
```

Titles, filenames, URLs and metadata are attacker-controlled. They are
sanitised before they ever reach a process argument list.

### 2.3 Path traversal

A source can set its title to anything, including `../../.ssh/authorized_keys`.

| Control | Implementation |
| ------- | -------------- |
| Sanitisation | `sanitize_filename` strips path separators, control characters, reserved Windows device names (`CON`, `NUL`, `COM1`…), leading dots and trailing dots/spaces. |
| Containment | `ensure_within` canonicalises both paths and refuses any target outside the user's chosen output folder. |
| Collision handling | Existing files are never silently overwritten; the policy is `ask`, `auto-number`, `skip` or explicit `overwrite`. |
| Unicode | Names are normalised to NFC so meaningful characters survive without creating path ambiguity. |
| Conversion safety | A conversion writes to a distinct destination. The user's source file is never overwritten and never deleted unless the user explicitly asks. |

Tests: `backend/tests/test_filenames.py`, `backend/tests/test_processing_pipeline.py`.

### 2.4 The local bridge

The desktop shell serves the interface over HTTP on the loopback interface.
The native window and a modern browser on the same machine are clients of
this one bridge and reach the same local engine. This is a real local attack
surface, and it is defended on several independent layers.

| Control | Implementation |
| ------- | -------------- |
| Loopback bind | The server binds to `127.0.0.1` on an OS-assigned port or on the exact port selected with `--port`. It is never reachable from the network. |
| Plain-root bootstrap | A direct local browser GET of `/` or `/index.html` serves the **real production application** and installs the per-session private cookie described below. The token is not required in the address bar. This root response is not a mock or preview. |
| Per-session token | A random 32-byte token is generated at startup. It is compared with `secrets.compare_digest` and authorises the application assets, commands, event stream and media routes. |
| Protected-resource credential | Application assets, commands, SSE events and media bytes require either the private session cookie or the explicit token (`X-VyDrill-Token`, or the `token` query parameter where a request cannot carry a header). The cookie is `HttpOnly` and `SameSite=Strict`, so page scripts cannot read it and it is not sent on cross-site requests. |
| Token hygiene | The native window may use a tokenized opening URL; the ordinary browser entry uses the plain root URL and never puts the token in the address bar. The token is never written to a log. |
| Native-window access | The native desktop window continues to work and may use its tokenized opening URL. Its ordinary script, stylesheet, image and media requests use the same session cookie or explicit-token path as a browser. |
| One application and backend | The browser loads the exact production frontend bundle and uses the same Python engine, bridge, stream sessions, queue, files, downloads, settings, clipboard and dialog commands as the native window. There is no mock backend, hosted or remote service, or separate browser build. |
| `Host` validation | A request whose `Host` header is not a loopback name is refused, which blocks DNS rebinding. This applies to the root, assets and protected routes alike. |
| `Origin` validation | A present `Origin` header must also be a loopback host, which blocks a cross-site request from a page in the user's browser. This applies to every route, the root included. |
| No CORS | The bridge sends no `Access-Control-*` header, so another origin cannot read any response. |
| Content-Security-Policy | The served interface carries `default-src 'self'` with explicit allowances; scripts are `'self'`-only. The one inline script — the theme script that runs before the first paint — is allowed by its SHA-256 hash, never by `'unsafe-inline'`. |
| Confined static serving | A static path that resolves outside the asset directory is refused. |
| Bounded payloads | A request body over 8 MiB is refused and the connection is closed. |
| Strict JSON | A body that is not a JSON object is refused. |
| No dispatch of its own | The bridge performs no command routing. It forwards the name to the engine's allowlist and returns the engine's answer unchanged. |
| `X-Content-Type-Options` | Every response carries `nosniff`. |

The health probe remains token-free, and the plain root is the local
bootstrap described above. Every other application asset and protected route
follows the cookie-or-token rule. Tests:
`apps/desktop/shell/tests/test_bridge.py`.

### 2.5 IPC abuse

| Control | Implementation |
| ------- | -------------- |
| Command allowlist | The engine checks every command against a fixed list. An unknown command is refused with `COMMAND_NOT_ALLOWED` and is never executed. |
| No generic execution | There is no `execute`, `read_file`, `write_file` or `make_request` command. |
| Schema validation | Every payload is validated by the engine, regardless of what the frontend did. An unknown configuration field is rejected rather than ignored. |
| Size limits | Protocol frames are capped at 8 MiB on both sides. |
| Protocol versioning | A version mismatch is rejected rather than misparsed. |
| Bounded stderr | FFmpeg stderr capture is capped at 256 KiB per job. |
| Bounded queues | The worker pool has a fixed concurrency; the UI never spawns unbounded work. |

### 2.6 Secret leakage

| Control | Implementation |
| ------- | -------------- |
| Redaction | `redact_text` and `redact` strip bearer tokens, cookies, passwords and secret query parameters (`token`, `key`, `secret`, `sig`, `password`, `auth`) from logs and captured stderr. |
| Redacted bundles | The diagnostic export runs the same redaction before writing. |
| No telemetry | Nothing is sent anywhere. URLs, paths and metadata stay local. |
| URL trimming | Logs record the source and error, not the full signed media URL. |
| Restricted permissions | Diagnostic archives are written with mode `0600`. |
| The bridge token | The session token is never logged and never included in a diagnostic bundle. |

### 2.7 Supply chain

| Control | Implementation |
| ------- | -------------- |
| Pinned dependencies | Lockfiles sit beside their manifests; releases use exact versions, never `latest`. |
| No native build step for the application | The application is pure Python, so the wheel's contents are auditable without a compiler toolchain. |
| Checksums | Every asset shipped in the interface has a SHA-256 in `vydrill-ui.json`. |
| SBOM | Generated per release and published alongside the artefacts. |
| No silent binary replacement | `diagnostics.fetch_binaries` is the only download trigger, it is user-initiated, and it never replaces a working binary without the user asking. |
| Dependency scanning | `pip-audit --strict` and `npm audit --audit-level=high` run in CI. |
| No committed binaries | A CI check fails the build if an FFmpeg executable is found in the repository. |
| No private signing material | `.gitignore` excludes `*.pfx`, `*.p12`, `*.key`, `*.pem`, `*.jks`, `*.keystore` and `.env*`. Only the public GPG key and the public certificate are tracked. |

### 2.8 Malicious media files

Media files are untrusted input.

| Control | Implementation |
| ------- | -------------- |
| Current FFmpeg | The resolved FFmpeg is either the user's own build or the build supplied by `static-ffmpeg`, which tracks upstream security fixes. |
| Timeouts | Every FFmpeg invocation has a timeout and a cancellation path. |
| Process groups | FFmpeg runs in its own process group so the whole tree can be terminated. |
| Resource limits | Concurrency defaults are conservative (2 downloads, 1 transcode). |
| Output verification | A job is only marked complete after the output exists, is non-empty, is probe-readable and has the expected streams and duration. |
| Temporary outputs | Work happens in a temp directory and is only published after verification. |

### 2.9 Accidental data loss

- Permanent deletions require confirmation.
- Removing a library record never deletes the file on disk.
- Clearing the history removes job records only, never media files.
- Database migrations create a verified timestamped backup first.
- Output files are never silently purged.
- A conversion never overwrites or deletes its source file.

---

## 3. Privacy

| Data | Where it lives | Sent anywhere? |
| ---- | --------------- | -------------- |
| Job state, history, settings | Local SQLite database | No |
| Downloaded media | The user's chosen output folder | No |
| Logs | Local rotating log files | No |
| Cache and thumbnails | Local cache directory | No |
| Diagnostic bundles | Created only when the user asks | No |

There is no account system, no cloud sync, no analytics and no crash
reporting. Settings state this explicitly, and `telemetry` is hard-wired to
`false` in the settings allowlist.

A `clear history` action removes job records only; a separate
`clear cache` action removes the cache only. Neither touches downloaded media.

The local bridge never leaves the machine: it binds to `127.0.0.1` and sends
no data anywhere.

---

## 4. Reporting a vulnerability

Please report security issues **privately**, not in a public issue.

**Email:** osdev.admin@gmail.com

Please include:

- the affected version of VyDrill and the platform,
- a description of the issue and its impact,
- a reproduction, if you have one,
- any proof-of-concept material — **as text in the email or as an
  attachment**, not as a public link to a fork.

You will get an acknowledgement of the report. If the issue is confirmed, a
fix and a credit will be published in the next release. If the report is
declined, you will be told why.

**Please do not:**

- open a public issue or a pull request for an unfixed vulnerability,
- run the exploit against anything other than your own machine,
- disclose the issue publicly before a fix is available.

### Scope

The following are **in scope**:

- the local bridge's authentication, authorisation and origin checks;
- the IPC command allowlist and the payload validation;
- the URL policy, the filename sanitisation and the path containment;
- the redaction of secrets in logs and diagnostic bundles;
- the integrity of the release artefacts and the verification instructions.

The following are **out of scope**:

- yt-dlp's own behaviour, and the behaviour of the sites it talks to;
- FFmpeg's own behaviour;
- the absence of DRM circumvention — that is the product's boundary by
  design, not a defect;
- reports from automated scanners that do not demonstrate a concrete impact
  on VyDrill.

---

## 5. Supported versions

| Version | Supported |
| ------- | --------- |
| 1.0.x | Yes |
| < 1.0 | No — upgrade to the latest release |

Security fixes are published in the next release of the supported line.
