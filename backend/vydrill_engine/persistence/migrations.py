"""Versioned schema migrations (architecture §13.3 and §13.4).

Each migration is a numbered tuple of SQL statements. Migrations run inside a
transaction; the schema version is tracked in ``schema_version``. Before a
migration runs, a timestamped backup of the database is created and verified.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC
from pathlib import Path

from ..domain.errors import MigrationError

LATEST_SCHEMA_VERSION = 3

#: ``version -> (description, [sql, ...])``
MIGRATIONS: dict[int, tuple[str, list[str]]] = {
    1: (
        "Initial schema: sources, playlists, media items, jobs, attempts, events, "
        "process tasks, outputs, settings, profiles, subtitles, library.",
        [
            """
            CREATE TABLE IF NOT EXISTS source (
                id           TEXT PRIMARY KEY,
                adapter_key  TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                policy_url   TEXT,
                enabled      INTEGER NOT NULL DEFAULT 1,
                created_at   REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS playlist (
                id           TEXT PRIMARY KEY,
                source_id    TEXT REFERENCES source(id) ON DELETE CASCADE,
                source_key   TEXT NOT NULL,
                title        TEXT NOT NULL,
                metadata_json TEXT,
                created_at   REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS media_item (
                id           TEXT PRIMARY KEY,
                playlist_id  TEXT REFERENCES playlist(id) ON DELETE CASCADE,
                source_key   TEXT NOT NULL,
                ordinal      INTEGER NOT NULL DEFAULT 0,
                title        TEXT NOT NULL,
                duration     REAL,
                metadata_json TEXT,
                created_at   REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS download_job (
                id            TEXT PRIMARY KEY,
                item_id       TEXT REFERENCES media_item(id) ON DELETE SET NULL,
                parent_job_id TEXT REFERENCES download_job(id) ON DELETE CASCADE,
                state         TEXT NOT NULL
                    CHECK (state IN ('DISCOVERING','READY','QUEUED','DOWNLOADING','PAUSED',
                                     'PROCESSING','VERIFYING','COMPLETED','FAILED','CANCELLED')),
                priority      TEXT NOT NULL DEFAULT 'NORMAL'
                    CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
                source_key    TEXT,
                title         TEXT,
                config_json   TEXT,
                percent       REAL NOT NULL DEFAULT 0,
                speed         REAL,
                eta           REAL,
                error_code    TEXT,
                error_message TEXT,
                attempt_no    INTEGER NOT NULL DEFAULT 0,
                created_at    REAL NOT NULL,
                updated_at    REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS job_attempt (
                id         TEXT PRIMARY KEY,
                job_id     TEXT NOT NULL REFERENCES download_job(id) ON DELETE CASCADE,
                attempt_no INTEGER NOT NULL,
                started_at REAL NOT NULL,
                ended_at   REAL,
                outcome    TEXT,
                error_code TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS job_event (
                id          TEXT PRIMARY KEY,
                job_id      TEXT NOT NULL REFERENCES download_job(id) ON DELETE CASCADE,
                event_type  TEXT NOT NULL,
                payload_json TEXT,
                created_at  REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS process_task (
                id                   TEXT PRIMARY KEY,
                job_id               TEXT NOT NULL REFERENCES download_job(id) ON DELETE CASCADE,
                task_type            TEXT NOT NULL,
                ffmpeg_args_redacted TEXT,
                state                TEXT NOT NULL,
                started_at           REAL,
                ended_at             REAL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS output_file (
                id          TEXT PRIMARY KEY,
                job_id      TEXT NOT NULL REFERENCES download_job(id) ON DELETE CASCADE,
                path        TEXT NOT NULL,
                container   TEXT,
                video_codec TEXT,
                audio_codec TEXT,
                size_bytes  INTEGER NOT NULL DEFAULT 0,
                sha256      TEXT,
                verified_at REAL,
                partial     INTEGER NOT NULL DEFAULT 0
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS app_setting (
                key        TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS download_profile (
                id           TEXT PRIMARY KEY,
                name         TEXT NOT NULL UNIQUE,
                profile_json TEXT NOT NULL,
                is_builtin   INTEGER NOT NULL DEFAULT 0
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS subtitle_track (
                id          TEXT PRIMARY KEY,
                item_id     TEXT REFERENCES media_item(id) ON DELETE CASCADE,
                language    TEXT NOT NULL,
                format      TEXT,
                source_path TEXT,
                output_path TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS library_item (
                id            TEXT PRIMARY KEY,
                output_file_id TEXT NOT NULL REFERENCES output_file(id) ON DELETE CASCADE,
                title         TEXT NOT NULL,
                tags_json     TEXT,
                last_seen_at  REAL NOT NULL,
                missing       INTEGER NOT NULL DEFAULT 0
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_job_state ON download_job(state)",
            "CREATE INDEX IF NOT EXISTS idx_job_created ON download_job(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_job_parent ON download_job(parent_job_id)",
            "CREATE INDEX IF NOT EXISTS idx_event_job ON job_event(job_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_output_path ON output_file(path)",
            "CREATE INDEX IF NOT EXISTS idx_item_playlist ON media_item(playlist_id, ordinal)",
        ],
    ),
    2: (
        "Add performance indexes for job listing and library search.",
        [
            "CREATE INDEX IF NOT EXISTS idx_job_priority ON download_job(priority, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_attempt_job ON job_attempt(job_id, attempt_no)",
            "CREATE INDEX IF NOT EXISTS idx_library_title ON library_item(title)",
        ],
    ),
    3: (
        "Add playlist progress counters and job source adapter key.",
        [
            "ALTER TABLE playlist ADD COLUMN total_items INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE playlist ADD COLUMN completed_items INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE playlist ADD COLUMN failed_items INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE download_job ADD COLUMN adapter_key TEXT",
        ],
    ),
}


def _backup_database(db_path: Path) -> Path | None:
    """Create a verified timestamped backup of the database file."""
    if not db_path.exists():
        return None
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = _timestamp_suffix()
    backup_path = backup_dir / f"{db_path.name}.{stamp}.bak"
    shutil.copy2(db_path, backup_path)
    # Verify the backup can actually be opened.
    try:
        with sqlite3.connect(backup_path) as probe:
            probe.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:  # pragma: no cover - defensive
        raise MigrationError(f"Database backup verification failed: {exc}") from exc
    return backup_path


def _timestamp_suffix() -> str:
    from datetime import datetime

    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def apply_migrations(conn: sqlite3.Connection, db_path: Path | None = None) -> int:
    """Apply all pending migrations and return the resulting schema version.

    Args:
        conn: Open connection with foreign keys enabled.
        db_path: Path to the database file, used for pre-migration backups.

    Returns:
        The schema version after migration.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        " version INTEGER PRIMARY KEY,"
        " applied_at REAL NOT NULL,"
        " description TEXT"
        ")"
    )
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    current = row[0] or 0

    if current >= LATEST_SCHEMA_VERSION:
        return current

    pending = sorted(v for v in MIGRATIONS if v > current)
    if not pending:
        return current

    if current > 0 and db_path is not None:
        _backup_database(db_path)

    for version in pending:
        description, statements = MIGRATIONS[version]
        try:
            with conn:  # transaction
                for statement in statements:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_version (version, applied_at, description) VALUES (?, ?, ?)",
                    (version, _now(), description),
                )
        except sqlite3.Error as exc:
            raise MigrationError(
                f"Migration to schema v{version} failed: {exc}. "
                f"The original database has been preserved; see backups in {db_path.parent / 'backups' if db_path else 'the data directory'}."
            ) from exc

    return LATEST_SCHEMA_VERSION


def _now() -> float:
    import time

    return time.time()
