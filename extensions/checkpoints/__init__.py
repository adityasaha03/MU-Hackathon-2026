"""E02 Checkpoint-based rollback and progressive remediation extension."""

from extensions.checkpoints.manager import (
    PROGRESS_SCOPES,
    CheckpointManager,
    CheckpointRecord,
    ConcurrentEditRefusedError,
    ProgressStepRecord,
)

__all__ = [
    "PROGRESS_SCOPES",
    "CheckpointManager",
    "CheckpointRecord",
    "ConcurrentEditRefusedError",
    "ProgressStepRecord",
]
