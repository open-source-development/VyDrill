"""SQLite persistence layer (architecture §13).

The database stores metadata and job state only — never media binaries.
Foreign keys are enabled on every connection, and schema changes go through
versioned migrations.
"""

from .db import Database, get_connection
from .migrations import LATEST_SCHEMA_VERSION, MIGRATIONS, apply_migrations
from .repositories import (
    JobRepository,
    LibraryRepository,
    OutputRepository,
    SettingRepository,
    SourceRepository,
)

__all__ = [
    "LATEST_SCHEMA_VERSION",
    "MIGRATIONS",
    "Database",
    "JobRepository",
    "LibraryRepository",
    "OutputRepository",
    "SettingRepository",
    "SourceRepository",
    "apply_migrations",
    "get_connection",
]
