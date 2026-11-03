"""Database connection management."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from pathlib import Path
from types import TracebackType
from typing import Literal

from ..domain.errors import DatabaseError
from .migrations import apply_migrations


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection with VyDrill's standard pragmas.

    Foreign keys are enabled on every connection, and WAL mode is enabled for
    local concurrent readers. The database and its WAL/SHM files are always
    treated as one live state — never copy only the main file while active.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30.0)
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not open database at {path}: {exc}") from exc

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


class Database:
    """Thread-safe wrapper around a single SQLite connection.

    The engine is a sidecar with a worker pool, so connection access is
    serialised behind a lock. SQLite writes are fast and local; contention is
    not a practical concern at this scale.
    """

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn = get_connection(self.db_path)
        self.schema_version = apply_migrations(self._conn, self.db_path)

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, seq: list[tuple]) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.executemany(sql, seq)

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()

    def transaction(self) -> _Transaction:
        """Return a context manager that commits on success, rolls back on error."""
        return _Transaction(self)

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def integrity_check(self) -> bool:
        """Run SQLite's integrity check. Used after abnormal termination."""
        row = self.query_one("PRAGMA integrity_check")
        return row is not None and row[0] == "ok"

    def close(self) -> None:
        with self._lock:
            with contextlib.suppress(sqlite3.Error):
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.close()


class _Transaction:
    """Context manager wrapping ``Database.transaction()``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def __enter__(self) -> sqlite3.Connection:
        self._db._lock.acquire()
        return self._db._conn

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        try:
            if exc_type is None:
                self._db._conn.commit()
            else:
                self._db._conn.rollback()
        finally:
            self._db._lock.release()
        return False
