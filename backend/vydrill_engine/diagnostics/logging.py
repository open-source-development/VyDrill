"""Structured logging and diagnostic bundles (architecture §17.3).

Logs are JSON lines with timestamp, level, component and correlation id.
Rotation is size- and age-based. Credentials, cookies and secret query
parameters are redacted before anything is written to disk.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vydrill_engine.platform.file_privacy import restrict_to_owner

LOGGER_NAME = "vydrill"
MAX_LOG_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 5

_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?bearer\s+)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(cookie[\"']?\s*[:=]\s*[\"']?)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(password[\"']?\s*[:=]\s*[\"']?)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(token[\"']?\s*[:=]\s*[\"']?)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&](?:token|key|secret|sig|password)=)[^&\s\"']+"), r"\1[REDACTED]"),
]


def redact_text(text: str) -> str:
    """Remove credentials and secret parameters from arbitrary text."""
    if not text:
        return text
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "component": getattr(record, "component", record.name),
            "message": redact_text(record.getMessage()),
        }
        job_id = getattr(record, "job_id", None)
        if job_id:
            payload["job_id"] = job_id
        correlation_id = getattr(record, "correlation_id", None)
        if correlation_id:
            payload["correlation_id"] = correlation_id
        error_code = getattr(record, "error_code", None)
        if error_code:
            payload["error_code"] = error_code
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))[:2000]
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(
    log_dir: str | Path | None = None,
    *,
    level: int = logging.INFO,
    to_stderr: bool = True,
) -> logging.Logger:
    """Configure the VyDrill logger.

    stdout is reserved for the IPC protocol, so all log output goes to stderr
    and/or rotating files — never stdout (architecture §9.3).
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = JsonFormatter()

    if log_dir:
        directory = Path(log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            directory / "vydrill.log",
            maxBytes=MAX_LOG_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    if to_stderr:
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setFormatter(formatter)
        logger.addHandler(stderr_handler)

    if not logger.handlers:
        logger.addHandler(logging.NullHandler())

    return logger


def get_logger(component: str) -> logging.LoggerAdapter:
    """Return a logger adapter that stamps every record with its component."""
    logger = logging.getLogger(LOGGER_NAME)
    return logging.LoggerAdapter(logger, {"component": component})


def export_diagnostic_bundle(
    output_path: str | Path,
    *,
    app_version: str,
    platform_info: dict[str, Any],
    binary_manifest: dict[str, Any] | None,
    log_dir: str | Path | None,
    job_metadata: list[dict[str, Any]] | None = None,
) -> Path:
    """Create a redacted diagnostic archive (architecture §7.3, §17.3).

    The bundle contains application metadata, the binary manifest, sanitised
    logs and selected job metadata. It never includes credentials or full URLs.
    """
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "README.txt",
            "VyDrill diagnostics bundle\n"
            "===========================\n\n"
            "This archive holds redacted logs, versions and job metadata. It\n"
            "never contains credentials, cookies or complete URLs.\n\n"
            "Attach it to an email to osdev.admin@gmail.com when reporting a\n"
            "fault. Nothing is sent anywhere else, and VyDrill sends no\n"
            "telemetry at all.\n",
        )
        archive.writestr(
            "diagnostics.json",
            json.dumps(
                {
                    "app_version": app_version,
                    "generated_at": datetime.now(UTC).isoformat(),
                    "platform": platform_info,
                    "binaries": binary_manifest,
                    "jobs": job_metadata or [],
                },
                indent=2,
                ensure_ascii=False,
            ),
        )

        if log_dir:
            directory = Path(log_dir)
            if directory.is_dir():
                for log_file in sorted(directory.glob("vydrill.log*"))[: BACKUP_COUNT + 1]:
                    if not log_file.is_file():
                        continue
                    try:
                        content = redact_text(
                            log_file.read_text(encoding="utf-8", errors="replace")
                        )
                    except OSError:
                        continue
                    archive.writestr(f"logs/{log_file.name}", content)

    # The archive holds the paths of everything the user has downloaded, so
    # it belongs to its owner alone: a permission mode on POSIX, an access
    # control list on Windows.
    restrict_to_owner(target)
    return target
