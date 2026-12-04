"""E02 Checkpoint-based rollback and progressive remediation (5% -> 25% -> 100%)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.adapters.storage.crypto import EncryptedBlob, FieldEncryptor

StepStatus = Literal["PENDING", "EXECUTED", "VERIFIED", "COMPENSATED", "REFUSED"]
PROGRESS_SCOPES: tuple[str, ...] = ("5%", "25%", "100%")


class ConcurrentEditRefusedError(RuntimeError):
    """Raised when target revision changed concurrently before progressive expansion."""


@dataclass(frozen=True, slots=True)
class CheckpointRecord:
    """Encrypted pre-mutation snapshot bound to target revision and expiry."""

    checkpoint_id: str
    action_id: str
    target_id: str
    previous_revision: str
    expected_after_revision: str
    encrypted_before: EncryptedBlob
    diff_digest: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ProgressStepRecord:
    """Partitioned progressive expansion step (5% -> 25% -> 100%)."""

    step_id: str
    checkpoint_id: str
    step_number: int
    scope: str
    args_digest: str
    status: StepStatus
    hold_seconds: int = 30
    compensation_ref: str | None = None


class CheckpointManager:
    """Manages encrypted checkpoints, partitioned rollout, and reverse compensation."""

    def __init__(self, encryptor: FieldEncryptor) -> None:
        self._encryptor = encryptor
        self._checkpoints: dict[str, CheckpointRecord] = {}
        self._steps: dict[str, list[ProgressStepRecord]] = {}

    def create_checkpoint(
        self,
        *,
        checkpoint_id: str,
        action_id: str,
        target_id: str,
        previous_revision: str,
        expected_after_revision: str,
        before_snapshot: dict[str, object],
        diff_payload: dict[str, object],
        ttl_seconds: int = 3600,
    ) -> CheckpointRecord:
        """Encrypt before-snapshot with AES-256-GCM and persist checkpoint metadata."""
        raw_snapshot = json.dumps(before_snapshot, sort_keys=True)
        blob = self._encryptor.encrypt(
            raw_snapshot,
            entity_type="checkpoint",
            entity_id=checkpoint_id,
            field_name="before_snapshot",
            schema_version=1,
        )
        diff_digest = hashlib.sha256(
            json.dumps(diff_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        rec = CheckpointRecord(
            checkpoint_id=checkpoint_id,
            action_id=action_id,
            target_id=target_id,
            previous_revision=previous_revision,
            expected_after_revision=expected_after_revision,
            encrypted_before=blob,
            diff_digest=diff_digest,
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )
        self._checkpoints[checkpoint_id] = rec
        self._steps[checkpoint_id] = []
        return rec

    def decrypt_before_snapshot(self, checkpoint_id: str) -> dict[str, object]:
        """Decrypt checkpoint snapshot for authorized rollback."""
        rec = self._checkpoints[checkpoint_id]
        raw = self._encryptor.decrypt_text(
            rec.encrypted_before,
            entity_type="checkpoint",
            entity_id=checkpoint_id,
            field_name="before_snapshot",
            schema_version=1,
        )
        parsed = json.loads(raw)
        assert isinstance(parsed, dict)
        return parsed

    def advance_step(
        self,
        *,
        checkpoint_id: str,
        current_target_revision: str,
        args_digest: str,
        hold_seconds: int = 30,
    ) -> ProgressStepRecord:
        """Advance to the next partitioned scope (5% -> 25% -> 100%) after revision check."""
        rec = self._checkpoints[checkpoint_id]
        if datetime.now(UTC) > rec.expires_at:
            raise ConcurrentEditRefusedError("Checkpoint expired before progressive expansion.")

        steps = self._steps[checkpoint_id]
        expected_rev = rec.previous_revision if len(steps) == 0 else rec.expected_after_revision
        if current_target_revision != expected_rev:
            raise ConcurrentEditRefusedError(
                f"Concurrent edit detected on {rec.target_id}: "
                f"expected '{expected_rev}', got '{current_target_revision}'."
            )

        idx = len(steps)
        if idx >= len(PROGRESS_SCOPES):
            raise ValueError("All progressive scopes (5% -> 25% -> 100%) already completed.")

        step = ProgressStepRecord(
            step_id=f"{checkpoint_id}-STEP-{idx + 1}",
            checkpoint_id=checkpoint_id,
            step_number=idx + 1,
            scope=PROGRESS_SCOPES[idx],
            args_digest=args_digest,
            status="EXECUTED",
            hold_seconds=hold_seconds,
        )
        steps.append(step)
        return step

    def compensate_reverse(self, checkpoint_id: str) -> list[ProgressStepRecord]:
        """Compensate executed progressive steps in strict reverse order on regression."""
        steps = self._steps[checkpoint_id]
        compensated: list[ProgressStepRecord] = []
        for idx in range(len(steps) - 1, -1, -1):
            st = steps[idx]
            if st.status in ("EXECUTED", "VERIFIED"):
                updated = ProgressStepRecord(
                    step_id=st.step_id,
                    checkpoint_id=st.checkpoint_id,
                    step_number=st.step_number,
                    scope=st.scope,
                    args_digest=st.args_digest,
                    status="COMPENSATED",
                    hold_seconds=st.hold_seconds,
                    compensation_ref=f"COMP-{st.step_id}",
                )
                steps[idx] = updated
                compensated.append(updated)
        return compensated

    def list_steps(self, checkpoint_id: str) -> tuple[ProgressStepRecord, ...]:
        """Return ordered progress steps for a checkpoint."""
        return tuple(self._steps.get(checkpoint_id, ()))
