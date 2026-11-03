"""Job state machine (architecture §4.1 and §12.2).

Transitions are validated centrally so that no caller can put a job into an
illegal state. Illegal transitions raise :class:`InvalidTransitionError`
rather than silently corrupting queue metadata.
"""

from __future__ import annotations

from enum import StrEnum


class JobState(StrEnum):
    """All persisted job states."""

    DISCOVERING = "DISCOVERING"
    READY = "READY"
    QUEUED = "QUEUED"
    DOWNLOADING = "DOWNLOADING"
    PAUSED = "PAUSED"
    PROCESSING = "PROCESSING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_STATES: frozenset[JobState] = frozenset(
    {JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}
)

ACTIVE_STATES: frozenset[JobState] = frozenset(
    {
        JobState.DOWNLOADING,
        JobState.PROCESSING,
        JobState.VERIFYING,
    }
)

#: Legal transitions. Every non-terminal state may fail or be cancelled.
TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.DISCOVERING: frozenset({JobState.READY, JobState.FAILED, JobState.CANCELLED}),
    JobState.READY: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.QUEUED: frozenset({JobState.DOWNLOADING, JobState.CANCELLED, JobState.FAILED}),
    JobState.DOWNLOADING: frozenset(
        {
            JobState.PAUSED,
            JobState.PROCESSING,
            JobState.VERIFYING,
            JobState.QUEUED,
            JobState.FAILED,
            JobState.CANCELLED,
        }
    ),
    JobState.PAUSED: frozenset(
        {JobState.QUEUED, JobState.DOWNLOADING, JobState.CANCELLED, JobState.FAILED}
    ),
    JobState.PROCESSING: frozenset({JobState.VERIFYING, JobState.FAILED, JobState.CANCELLED}),
    JobState.VERIFYING: frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}),
    JobState.COMPLETED: frozenset(),
    JobState.FAILED: frozenset({JobState.QUEUED}),
    JobState.CANCELLED: frozenset({JobState.QUEUED}),
}


class InvalidTransitionError(ValueError):
    """Raised when a caller requests a state change that the machine forbids."""

    def __init__(self, current: JobState, target: JobState) -> None:
        super().__init__(
            f"Illegal job transition {current} -> {target}. "
            f"Allowed: {sorted(s.value for s in TRANSITIONS.get(current, frozenset()))}"
        )
        self.current = current
        self.target = target


def can_transition(current: JobState, target: JobState) -> bool:
    """Return whether ``current -> target`` is a legal transition."""
    return target in TRANSITIONS.get(current, frozenset())


def validate_transition(current: JobState, target: JobState) -> None:
    """Raise :class:`InvalidTransitionError` if the transition is illegal."""
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)


def is_terminal(state: JobState) -> bool:
    return state in TERMINAL_STATES


class JobPriority(StrEnum):
    """Relative scheduling priority for queue ordering."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    URGENT = "URGENT"


#: Higher number = scheduled first.
PRIORITY_WEIGHT: dict[JobPriority, int] = {
    JobPriority.LOW: 0,
    JobPriority.NORMAL: 1,
    JobPriority.HIGH: 2,
    JobPriority.URGENT: 3,
}
