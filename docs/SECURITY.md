# Security and Privacy

VyDrill is a local-first desktop application. It has no account system, no
cloud backend and no telemetry. This document describes the threats it is
designed against and the controls that address them.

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
Each source adapter is reviewed individually before it is enabled; the review
is recorded in the decision log.

The engine enforces this at the adapter layer: yt-dlp's own extraction
limits apply, and DRM-protected or access-restricted streams are surfaced as
an explicit error rather than worked around.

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

Tests: `backend/tests/test_filenames.py`.

### 2.4 IPC abuse

| Control | Implementation |
| ------- | -------------- |
| Command allowlist | The Rust host checks every command against a fixed list before forwarding it. The engine checks again. |
| No generic execution | There is no `execute`, `read_file`, `write_file` or `make_request` command. |
| Schema validation | Every payload is validated by the engine, regardless of what the frontend did. |
| Size limits | Protocol frames are capped at 8 MiB on both sides. |
| Protocol versioning | A version mismatch is rejected rather than misparsed. |
| Bounded stderr | FFmpeg stderr capture is capped at 256 KiB per job. |
| Bounded queues | The worker pool has a fixed concurrency; the UI never spawns unbounded work. |

### 2.5 Secret leakage

| Control | Implementation |
| ------- | -------------- |
| Redaction | `redact_text` and `redact` strip bearer tokens, cookies, passwords and secret query parameters (`token`, `key`, `secret`, `sig`, `password`, `auth`) from logs and captured stderr. |
| Redacted bundles | The diagnostic export runs the same redaction before writing. |
| No telemetry | Nothing is sent anywhere. URLs, paths and metadata stay local. |
| URL trimming | Logs record the source and error, not the full signed media URL. |
| Restricted permissions | Diagnostic archives are written with mode `0600`. |

### 2.6 Supply chain

| Control | Implementation |
| ------- | -------------- |
| Pinned dependencies | Lockfiles sit beside their manifests; releases use exact versions, never `latest`. |
| Checksums | Every bundled binary has a SHA-256 in its `build-manifest.json`. |
| Reproducible FFmpeg | Each target is built from source by `build/scripts/build-ffmpeg.sh` with recorded configure flags. |
| SBOM | Generated per release and published alongside the installers. |
| No silent binary replacement | VyDrill never downloads and executes a replacement binary. Updates are explicit and verified. |
| Dependency scanning | Enabled in CI. |

### 2.7 Malicious media files

Media files are untrusted input.

| Control | Implementation |
| ------- | -------------- |
| Patched FFmpeg | Bundled builds track upstream security fixes. |
| Timeouts | Every FFmpeg invocation has a timeout and a cancellation path. |
| Process groups | FFmpeg runs in its own process group so the whole tree can be terminated. |
| Resource limits | Concurrency defaults are conservative (2 downloads, 1 transcode). |
| Output verification | A job is only marked complete after the output exists, is non-empty, is probe-readable and has the expected streams and duration. |
| Temporary outputs | Work happens in a temp directory and is only published after verification. |

### 2.8 Accidental data loss

- Permanent deletions require confirmation.
- Removing a library record never deletes the file on disk.
- Database migrations create a verified timestamped backup first.
- Output files are never silently purged.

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

---

## 4. Reporting a vulnerability

Please report security issues privately rather than in a public issue.
Include the affected version, the platform, and a reproduction if you have
one.
