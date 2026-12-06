"""Repository classes for the VyDrill data model (architecture §13.1)."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from ..domain.jobs import JobPriority, JobState
from ..domain.models import Job, JobConfig, OutputFile, new_id
from .db import Database


def _now() -> float:
    return time.time()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class JobRepository:
    """Persistence for jobs, attempts and events."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # -- jobs ---------------------------------------------------------------

    def create(self, job: Job) -> Job:
        self.db.execute(
            """
            INSERT INTO download_job (
                id, item_id, parent_job_id, state, priority, source_key, title,
                config_json, percent, speed, eta, error_code, error_message,
                attempt_no, adapter_key, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                job.id,
                job.item_id,
                job.parent_job_id,
                job.state.value,
                job.priority.value,
                job.source_key,
                job.title,
                _dumps(job.config.to_dict()) if job.config else None,
                job.percent,
                job.speed,
                job.eta,
                job.error_code,
                job.error_message,
                job.attempt_no,
                job.config.extra.get("adapter_key") if job.config else None,
                job.created_at,
                job.updated_at,
            ),
        )
        self.db.commit()
        return job

    def get(self, job_id: str) -> Job | None:
        row = self.db.query_one("SELECT * FROM download_job WHERE id = ?", (job_id,))
        return self._row_to_job(row) if row else None

    def list_jobs(
        self,
        states: list[JobState] | None = None,
        parent_job_id: str | None = None,
        limit: int = 200,
        offset: int = 0,
        search: str | None = None,
    ) -> list[Job]:
        clauses: list[str] = []
        params: list[Any] = []

        if states:
            placeholders = ",".join("?" for _ in states)
            clauses.append(f"state IN ({placeholders})")
            params.extend(s.value for s in states)
        if parent_job_id is not None:
            clauses.append("parent_job_id = ?")
            params.append(parent_job_id)
        if search:
            clauses.append("(title LIKE ? OR source_key LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        rows = self.db.query(
            f"""
            SELECT * FROM download_job
            {where}
            ORDER BY
                CASE priority WHEN 'URGENT' THEN 3 WHEN 'HIGH' THEN 2
                              WHEN 'NORMAL' THEN 1 ELSE 0 END DESC,
                created_at ASC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        )
        return [self._row_to_job(r) for r in rows]

    def count(self, states: list[JobState] | None = None) -> int:
        if states:
            placeholders = ",".join("?" for _ in states)
            row = self.db.query_one(
                f"SELECT COUNT(*) FROM download_job WHERE state IN ({placeholders})",
                tuple(s.value for s in states),
            )
        else:
            row = self.db.query_one("SELECT COUNT(*) FROM download_job")
        return int(row[0]) if row else 0

    def update_state(
        self,
        job_id: str,
        state: JobState,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
        title: str | None = None,
    ) -> None:
        sets = ["state = ?", "updated_at = ?"]
        params: list[Any] = [state.value, _now()]
        if error_code is not None:
            sets.append("error_code = ?")
            params.append(error_code)
        if error_message is not None:
            sets.append("error_message = ?")
            params.append(error_message)
        if title is not None:
            sets.append("title = ?")
            params.append(title)
        params.append(job_id)
        self.db.execute(f"UPDATE download_job SET {', '.join(sets)} WHERE id = ?", tuple(params))
        self.db.commit()

    def update_progress(
        self, job_id: str, percent: float, speed: float | None, eta: float | None
    ) -> None:
        self.db.execute(
            "UPDATE download_job SET percent = ?, speed = ?, eta = ?, updated_at = ? WHERE id = ?",
            (round(percent, 2), speed, eta, _now(), job_id),
        )
        self.db.commit()

    def update_config(self, job_id: str, config: JobConfig) -> None:
        self.db.execute(
            "UPDATE download_job SET config_json = ?, updated_at = ? WHERE id = ?",
            (_dumps(config.to_dict()), _now(), job_id),
        )
        self.db.commit()

    def delete(self, job_id: str) -> None:
        self.db.execute("DELETE FROM download_job WHERE id = ?", (job_id,))
        self.db.commit()

    def clear_history(self, keep_active: bool = True) -> int:
        """Delete terminal jobs. Returns the number removed.

        Children are removed before parents, and a parent is only removed once
        it has no children left — deleting a parent cascades to its children,
        which must never remove a job that is still running.
        """
        if not keep_active:
            cursor = self.db.execute("DELETE FROM download_job")
            self.db.commit()
            return cursor.rowcount or 0

        removed = 0
        cursor = self.db.execute(
            """
            DELETE FROM download_job
            WHERE state IN ('COMPLETED','FAILED','CANCELLED')
              AND parent_job_id IS NOT NULL
            """
        )
        removed += cursor.rowcount or 0
        cursor = self.db.execute(
            """
            DELETE FROM download_job
            WHERE state IN ('COMPLETED','FAILED','CANCELLED')
              AND parent_job_id IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM download_job AS child
                  WHERE child.parent_job_id = download_job.id
              )
            """
        )
        removed += cursor.rowcount or 0
        self.db.commit()
        return removed

    # -- attempts -----------------------------------------------------------

    def start_attempt(self, job_id: str, attempt_no: int) -> str:
        attempt_id = new_id()
        self.db.execute(
            """
            INSERT INTO job_attempt (id, job_id, attempt_no, started_at, outcome)
            VALUES (?,?,?,?,NULL)
            """,
            (attempt_id, job_id, attempt_no, _now()),
        )
        self.db.commit()
        return attempt_id

    def end_attempt(self, attempt_id: str, outcome: str, error_code: str | None = None) -> None:
        self.db.execute(
            "UPDATE job_attempt SET ended_at = ?, outcome = ?, error_code = ? WHERE id = ?",
            (_now(), outcome, error_code, attempt_id),
        )
        self.db.commit()

    # -- events -------------------------------------------------------------

    def add_event(
        self, job_id: str, event_type: str, payload: dict[str, Any] | None = None
    ) -> None:
        self.db.execute(
            "INSERT INTO job_event (id, job_id, event_type, payload_json, created_at) VALUES (?,?,?,?,?)",
            (new_id(), job_id, event_type, _dumps(payload or {}), _now()),
        )
        self.db.commit()

    def events(self, job_id: str, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM job_event WHERE job_id = ? ORDER BY created_at ASC LIMIT ?",
            (job_id, limit),
        )
        return [
            {
                "id": r["id"],
                "event_type": r["event_type"],
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # -- mapping ------------------------------------------------------------

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        config_json = row["config_json"]
        config = JobConfig.from_dict(json.loads(config_json)) if config_json else None
        return Job(
            id=row["id"],
            state=JobState(row["state"]),
            priority=JobPriority(row["priority"]),
            config=config,
            item_id=row["item_id"],
            parent_job_id=row["parent_job_id"],
            source_key=row["source_key"],
            title=row["title"],
            attempt_no=row["attempt_no"],
            percent=row["percent"] or 0.0,
            speed=row["speed"],
            eta=row["eta"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class OutputRepository:
    """Persistence for produced output artifacts."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, output: OutputFile) -> OutputFile:
        self.db.execute(
            """
            INSERT INTO output_file
                (id, job_id, path, container, video_codec, audio_codec,
                 size_bytes, sha256, verified_at, partial)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                output.id,
                output.job_id,
                output.path,
                output.container,
                output.video_codec,
                output.audio_codec,
                output.size_bytes,
                output.sha256,
                output.verified_at,
                int(output.partial),
            ),
        )
        self.db.commit()
        return output

    def list_for_job(self, job_id: str) -> list[OutputFile]:
        rows = self.db.query("SELECT * FROM output_file WHERE job_id = ?", (job_id,))
        return [self._row_to_output(r) for r in rows]

    def list_all(self, limit: int = 500) -> list[OutputFile]:
        rows = self.db.query(
            "SELECT * FROM output_file ORDER BY COALESCE(verified_at, 0) DESC LIMIT ?", (limit,)
        )
        return [self._row_to_output(r) for r in rows]

    def find_by_path(self, path: str) -> OutputFile | None:
        row = self.db.query_one("SELECT * FROM output_file WHERE path = ?", (path,))
        return self._row_to_output(row) if row else None

    def delete(self, output_id: str) -> None:
        self.db.execute("DELETE FROM output_file WHERE id = ?", (output_id,))
        self.db.commit()

    @staticmethod
    def _row_to_output(row: sqlite3.Row) -> OutputFile:
        return OutputFile(
            id=row["id"],
            job_id=row["job_id"],
            path=row["path"],
            container=row["container"],
            video_codec=row["video_codec"],
            audio_codec=row["audio_codec"],
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            verified_at=row["verified_at"],
            partial=bool(row["partial"]),
        )


class SettingRepository:
    """Key/value application preferences."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.query_one("SELECT value_json FROM app_setting WHERE key = ?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value_json"])
        except json.JSONDecodeError:
            return default

    def set(self, key: str, value: Any) -> None:
        self.db.execute(
            """
            INSERT INTO app_setting (key, value_json, updated_at) VALUES (?,?,?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
                                          updated_at = excluded.updated_at
            """,
            (key, _dumps(value), _now()),
        )
        self.db.commit()

    def all(self) -> dict[str, Any]:
        rows = self.db.query("SELECT key, value_json FROM app_setting")
        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except json.JSONDecodeError:
                continue
        return result

    def delete(self, key: str) -> None:
        self.db.execute("DELETE FROM app_setting WHERE key = ?", (key,))
        self.db.commit()


class SourceRepository:
    """Registry of configured source adapters."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def register(self, adapter_key: str, display_name: str, policy_url: str | None = None) -> None:
        self.db.execute(
            """
            INSERT INTO source (id, adapter_key, display_name, policy_url, enabled, created_at)
            VALUES (?,?,?,?,1,?)
            ON CONFLICT(adapter_key) DO UPDATE SET
                display_name = excluded.display_name,
                policy_url   = excluded.policy_url
            """,
            (new_id(), adapter_key, display_name, policy_url, _now()),
        )
        self.db.commit()

    def list(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM source ORDER BY display_name")
        return [dict(r) for r in rows]

    def set_enabled(self, adapter_key: str, enabled: bool) -> None:
        self.db.execute(
            "UPDATE source SET enabled = ? WHERE adapter_key = ?", (int(enabled), adapter_key)
        )
        self.db.commit()


class LibraryRepository:
    """Searchable index of completed outputs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def index(self, output: OutputFile, title: str, tags: list[str] | None = None) -> str:
        library_id = new_id()
        self.db.execute(
            """
            INSERT INTO library_item (id, output_file_id, title, tags_json, last_seen_at, missing)
            VALUES (?,?,?,?,?,0)
            """,
            (library_id, output.id, title, _dumps(tags or []), _now()),
        )
        self.db.commit()
        return library_id

    def search(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        if query:
            rows = self.db.query(
                """
                SELECT l.*, o.path, o.size_bytes, o.container, o.video_codec, o.audio_codec,
                       o.verified_at
                FROM library_item l
                JOIN output_file o ON o.id = l.output_file_id
                WHERE l.title LIKE ? OR o.path LIKE ?
                ORDER BY l.last_seen_at DESC LIMIT ?
                """,
                (f"%{query}%", f"%{query}%", limit),
            )
        else:
            rows = self.db.query(
                """
                SELECT l.*, o.path, o.size_bytes, o.container, o.video_codec, o.audio_codec,
                       o.verified_at
                FROM library_item l
                JOIN output_file o ON o.id = l.output_file_id
                ORDER BY l.last_seen_at DESC LIMIT ?
                """,
                (limit,),
            )
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "path": r["path"],
                "size_bytes": r["size_bytes"],
                "container": r["container"],
                "video_codec": r["video_codec"],
                "audio_codec": r["audio_codec"],
                "verified_at": r["verified_at"],
                "missing": bool(r["missing"]),
                "tags": json.loads(r["tags_json"] or "[]"),
                "last_seen_at": r["last_seen_at"],
            }
            for r in rows
        ]

    def mark_missing(self, library_id: str, missing: bool = True) -> None:
        self.db.execute(
            "UPDATE library_item SET missing = ?, last_seen_at = ? WHERE id = ?",
            (int(missing), _now(), library_id),
        )
        self.db.commit()

    def remove(self, library_id: str) -> None:
        """Remove the library record only. The media file is never deleted."""
        self.db.execute("DELETE FROM library_item WHERE id = ?", (library_id,))
        self.db.commit()

    def remove_for_output(self, output_id: str) -> None:
        """Remove every library record that points at one output file."""
        self.db.execute("DELETE FROM library_item WHERE output_file_id = ?", (output_id,))
        self.db.commit()

    def find_by_path(self, path: str) -> dict[str, Any] | None:
        """Return the library record for a media path, if there is one."""
        return self._find_one("o.path = ?", (path,))

    def find_by_library_id(self, library_id: str) -> dict[str, Any] | None:
        """Return the library record with this id, if there is one."""
        return self._find_one("l.id = ?", (library_id,))

    def _find_one(self, clause: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        """Return one library record joined with its output file."""
        row = self.db.query_one(
            f"""
            SELECT l.*, o.path, o.size_bytes, o.container, o.video_codec, o.audio_codec,
                   o.verified_at
            FROM library_item l
            JOIN output_file o ON o.id = l.output_file_id
            WHERE {clause}
            LIMIT 1
            """,
            params,
        )
        if row is None:
            return None
        return {
            "id": row["id"],
            "output_file_id": row["output_file_id"],
            "title": row["title"],
            "path": row["path"],
            "size_bytes": row["size_bytes"],
            "container": row["container"],
            "video_codec": row["video_codec"],
            "audio_codec": row["audio_codec"],
            "verified_at": row["verified_at"],
            "missing": bool(row["missing"]),
            "tags": json.loads(row["tags_json"] or "[]"),
            "last_seen_at": row["last_seen_at"],
        }
