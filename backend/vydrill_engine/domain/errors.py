"""Structured exception taxonomy (architecture §17.1).

Every error surfaced to the UI carries a stable machine-readable ``code`` and a
human-readable message. Raw stack traces are never sent to the frontend; they
are written to the job log instead.
"""

from __future__ import annotations

from typing import Any


class VyDrillError(Exception):
    """Base class for all VyDrill engine errors."""

    code: str = "INTERNAL_ERROR"
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Render the error envelope defined in architecture §15.3."""
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"{type(self).__name__}(code={self.code!r}, message={self.message!r})"


# --- INPUT_* ---------------------------------------------------------------


class InputError(VyDrillError):
    code = "INPUT_INVALID"


class InvalidUrlError(InputError):
    code = "INPUT_INVALID_URL"


class InvalidOutputPathError(InputError):
    code = "INPUT_INVALID_OUTPUT_PATH"


class InvalidOptionError(InputError):
    code = "INPUT_INVALID_OPTION"


# --- SOURCE_* --------------------------------------------------------------


class SourceError(VyDrillError):
    code = "SOURCE_ERROR"
    retryable = True


class SourceNotSupportedError(SourceError):
    code = "SOURCE_NOT_SUPPORTED"
    retryable = False


class SourceUnavailableError(SourceError):
    code = "SOURCE_UNAVAILABLE"


class SourceRateLimitedError(SourceError):
    code = "SOURCE_RATE_LIMITED"
    retryable = True


class SourcePermissionError(SourceError):
    code = "SOURCE_PERMISSION_DENIED"
    retryable = False


class SourcePolicyError(SourceError):
    """The request is well-formed but policy-disallowed."""

    code = "SOURCE_POLICY_DENIED"
    retryable = False


# --- NETWORK_* -------------------------------------------------------------


class NetworkError(VyDrillError):
    code = "NETWORK_ERROR"
    retryable = True


class NetworkTimeoutError(NetworkError):
    code = "NETWORK_TIMEOUT"


class NetworkConnectionError(NetworkError):
    code = "NETWORK_CONNECTION_FAILED"


# --- MEDIA_* ---------------------------------------------------------------


class MediaError(VyDrillError):
    code = "MEDIA_ERROR"


class UnsupportedCodecError(MediaError):
    code = "MEDIA_UNSUPPORTED_CODEC"


class CorruptMediaError(MediaError):
    code = "MEDIA_CORRUPT"


class MediaProcessError(MediaError):
    code = "MEDIA_PROCESS_FAILED"


class OutputVerificationError(MediaError):
    code = "MEDIA_OUTPUT_VERIFICATION_FAILED"


# --- STORAGE_* -------------------------------------------------------------


class StorageError(VyDrillError):
    code = "STORAGE_ERROR"


class DiskFullError(StorageError):
    code = "STORAGE_DISK_FULL"


class PermissionDeniedError(StorageError):
    code = "STORAGE_PERMISSION_DENIED"


class FileCollisionError(StorageError):
    code = "STORAGE_FILE_COLLISION"


# --- PROCESS_* -------------------------------------------------------------


class ProcessError(VyDrillError):
    code = "PROCESS_ERROR"


class BinaryNotFoundError(ProcessError):
    code = "PROCESS_BINARY_NOT_FOUND"
    retryable = False


class SidecarError(ProcessError):
    code = "PROCESS_SIDECAR_FAILED"


# --- DB_* ------------------------------------------------------------------


class DatabaseError(VyDrillError):
    code = "DB_ERROR"


class MigrationError(DatabaseError):
    code = "DB_MIGRATION_FAILED"


# --- SECURITY_* ------------------------------------------------------------


class SecurityError(VyDrillError):
    code = "SECURITY_POLICY_VIOLATION"
    retryable = False


class SsrfBlockedError(SecurityError):
    code = "SECURITY_PRIVATE_ADDRESS_BLOCKED"


class PathTraversalError(SecurityError):
    code = "SECURITY_PATH_TRAVERSAL"
