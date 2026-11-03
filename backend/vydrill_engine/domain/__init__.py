"""Domain layer: models, job state machine, error taxonomy."""

from .errors import VyDrillError
from .jobs import JobPriority, JobState, can_transition, validate_transition
from .models import (
    ContainerFormat,
    Job,
    JobConfig,
    MediaFormat,
    MediaInfo,
    MediaKind,
    MediaProbe,
    OutputFile,
    PlaylistEntry,
    PlaylistInfo,
    ProcessingMode,
)

__all__ = [
    "ContainerFormat",
    "Job",
    "JobConfig",
    "JobPriority",
    "JobState",
    "MediaFormat",
    "MediaInfo",
    "MediaKind",
    "MediaProbe",
    "OutputFile",
    "PlaylistEntry",
    "PlaylistInfo",
    "ProcessingMode",
    "VyDrillError",
    "can_transition",
    "validate_transition",
]
