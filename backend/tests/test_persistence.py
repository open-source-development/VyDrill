"""Tests for the SQLite persistence layer (architecture §13)."""

from __future__ import annotations

from pathlib import Path

from vydrill_engine.domain.jobs import JobPriority, JobState
from vydrill_engine.domain.models import Job, JobConfig, OutputFile
from vydrill_engine.persistence.db import Database
from vydrill_engine.persistence.migrations import LATEST_SCHEMA_VERSION, apply_migrations
from vydrill_engine.persistence.repositories import (
    JobRepository,
    LibraryRepository,
    OutputRepository,
    SettingRepository,
    SourceRepository,
)


def make_config(url: str = "https://www.youtube.com/watch?v=x") -> JobConfig:
    return JobConfig(url=url, output_dir="/tmp/vydrill-test")


def test_migrations_apply_and_are_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    assert db.schema_version == LATEST_SCHEMA_VERSION
    # Running again must not raise or change the version.
    assert apply_migrations(db.connection, db.db_path) == LATEST_SCHEMA_VERSION
    db.close()


def test_foreign_keys_are_enabled(database: Database) -> None:
    row = database.query_one("PRAGMA foreign_keys")
    assert row[0] == 1


def test_job_roundtrip(database: Database) -> None:
    repo = JobRepository(database)
    job = Job(state=JobState.QUEUED, priority=JobPriority.HIGH, config=make_config(), title="Test")
    repo.create(job)

    loaded = repo.get(job.id)
    assert loaded is not None
    assert loaded.title == "Test"
    assert loaded.state == JobState.QUEUED
    assert loaded.priority == JobPriority.HIGH
    assert loaded.config is not None
    assert loaded.config.url == "https://www.youtube.com/watch?v=x"


def test_job_list_filters_by_state(database: Database) -> None:
    repo = JobRepository(database)
    repo.create(Job(state=JobState.QUEUED, config=make_config()))
    repo.create(Job(state=JobState.COMPLETED, config=make_config()))
    repo.create(Job(state=JobState.FAILED, config=make_config()))

    queued = repo.list_jobs(states=[JobState.QUEUED])
    assert len(queued) == 1
    assert repo.count([JobState.QUEUED]) == 1
    assert repo.count() == 3


def test_job_priority_ordering(database: Database) -> None:
    repo = JobRepository(database)
    low = Job(state=JobState.QUEUED, priority=JobPriority.LOW, config=make_config())
    urgent = Job(state=JobState.QUEUED, priority=JobPriority.URGENT, config=make_config())
    repo.create(low)
    repo.create(urgent)

    ordered = repo.list_jobs(states=[JobState.QUEUED])
    assert ordered[0].id == urgent.id


def test_job_events_are_recorded(database: Database) -> None:
    repo = JobRepository(database)
    job = Job(state=JobState.QUEUED, config=make_config())
    repo.create(job)
    repo.add_event(job.id, "job.progress", {"percent": 42})

    events = repo.events(job.id)
    assert len(events) == 1
    assert events[0]["event_type"] == "job.progress"
    assert events[0]["payload"]["percent"] == 42


def test_attempt_lifecycle(database: Database) -> None:
    repo = JobRepository(database)
    job = Job(state=JobState.QUEUED, config=make_config())
    repo.create(job)

    attempt_id = repo.start_attempt(job.id, 1)
    repo.end_attempt(attempt_id, "COMPLETED")

    rows = database.query("SELECT * FROM job_attempt WHERE id = ?", (attempt_id,))
    assert rows[0]["outcome"] == "COMPLETED"
    assert rows[0]["ended_at"] is not None


def test_output_and_library(database: Database, tmp_path: Path) -> None:
    jobs = JobRepository(database)
    outputs = OutputRepository(database)
    library = LibraryRepository(database)

    job = Job(state=JobState.COMPLETED, config=make_config())
    jobs.create(job)

    media = tmp_path / "video.mp4"
    media.write_bytes(b"fake media")

    output = outputs.create(
        OutputFile(job_id=job.id, path=str(media), container="mp4", size_bytes=9)
    )
    library.index(output, "My Video")

    results = library.search("Video")
    assert len(results) == 1
    assert results[0]["path"] == str(media)

    # Removing the library record must not delete the file.
    library.remove(results[0]["id"])
    assert media.exists()
    assert library.search("Video") == []


def test_settings_roundtrip(database: Database) -> None:
    repo = SettingRepository(database)
    repo.set("theme", "dark")
    repo.set("download_concurrency", 4)
    assert repo.get("theme") == "dark"
    assert repo.get("download_concurrency") == 4
    assert repo.get("missing", "fallback") == "fallback"
    assert repo.all()["theme"] == "dark"


def test_source_registration(database: Database) -> None:
    repo = SourceRepository(database)
    repo.register("youtube", "YouTube", "https://youtube.com/tos")
    sources = repo.list()
    assert len(sources) == 1
    assert sources[0]["adapter_key"] == "youtube"


def test_clear_history_keeps_active(database: Database) -> None:
    repo = JobRepository(database)
    repo.create(Job(state=JobState.COMPLETED, config=make_config()))
    repo.create(Job(state=JobState.DOWNLOADING, config=make_config()))
    removed = repo.clear_history(keep_active=True)
    assert removed == 1
    assert repo.count() == 1


def test_integrity_check(database: Database) -> None:
    assert database.integrity_check()


def test_state_transition_is_persisted(database: Database) -> None:
    repo = JobRepository(database)
    job = Job(state=JobState.QUEUED, config=make_config())
    repo.create(job)
    repo.update_state(job.id, JobState.DOWNLOADING)
    assert repo.get(job.id).state == JobState.DOWNLOADING
