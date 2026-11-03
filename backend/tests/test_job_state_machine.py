"""Tests for the job state machine (architecture §4.1)."""

from __future__ import annotations

import pytest

from vydrill_engine.domain.jobs import (
    InvalidTransitionError,
    JobPriority,
    JobState,
    can_transition,
    is_terminal,
    validate_transition,
)


def test_terminal_states_have_no_exits() -> None:
    for state in (JobState.COMPLETED,):
        assert not can_transition(state, JobState.QUEUED)
        assert not can_transition(state, JobState.DOWNLOADING)


def test_cancelled_job_can_be_retried() -> None:
    assert can_transition(JobState.CANCELLED, JobState.QUEUED)
    assert can_transition(JobState.FAILED, JobState.QUEUED)


def test_completed_job_cannot_be_retried() -> None:
    assert not can_transition(JobState.COMPLETED, JobState.QUEUED)


def test_processing_cannot_go_back_to_downloading() -> None:
    assert not can_transition(JobState.PROCESSING, JobState.DOWNLOADING)


def test_illegal_transition_raises() -> None:
    with pytest.raises(InvalidTransitionError):
        validate_transition(JobState.COMPLETED, JobState.DOWNLOADING)


def test_legal_transition_passes() -> None:
    validate_transition(JobState.DISCOVERING, JobState.READY)
    validate_transition(JobState.QUEUED, JobState.DOWNLOADING)
    validate_transition(JobState.DOWNLOADING, JobState.PROCESSING)
    validate_transition(JobState.PROCESSING, JobState.VERIFYING)
    validate_transition(JobState.VERIFYING, JobState.COMPLETED)


def test_is_terminal() -> None:
    assert is_terminal(JobState.COMPLETED)
    assert is_terminal(JobState.FAILED)
    assert is_terminal(JobState.CANCELLED)
    assert not is_terminal(JobState.DOWNLOADING)


def test_priority_weight_ordering() -> None:
    from vydrill_engine.domain.jobs import PRIORITY_WEIGHT

    assert PRIORITY_WEIGHT[JobPriority.URGENT] > PRIORITY_WEIGHT[JobPriority.HIGH]
    assert PRIORITY_WEIGHT[JobPriority.HIGH] > PRIORITY_WEIGHT[JobPriority.NORMAL]
    assert PRIORITY_WEIGHT[JobPriority.NORMAL] > PRIORITY_WEIGHT[JobPriority.LOW]
