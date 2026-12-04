"""Canonical salted SHA-256 digesting and records for E05-C/D ledger contracts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

AnchorStatus = Literal["PENDING", "ANCHORED", "FAILED", "MISMATCH"]
VerificationStatus = Literal["MATCH", "MISMATCH", "NOT_ANCHORED", "UNAVAILABLE"]

APPROVAL_KIND_LABELS: dict[int, str] = {
    1: "approval",
    2: "rejection",
    3: "edit_and_approve",
    4: "incident_closure",
    5: "model_promotion",
}

MODEL_FAMILY_LABELS: dict[int, str] = {
    1: "FL",
    2: "RL",
}


def canonical_json(payload: Any) -> str:
    """Serialize payload into deterministic canonical JSON without whitespace."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_hex(data: bytes | str) -> str:
    """Return 0x-prefixed 64-hex-char SHA-256 digest."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return "0x" + hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True, slots=True)
class AuditEventInput:
    """Sanitized auditable domain event input for E05 batching (no raw secrets)."""

    event_id: str
    audit_seq: int
    entity_id: str
    event_type: str
    stage: str
    actor_role: str
    timestamp: str
    note_digest: str = ""

    def canonical_digest(self) -> str:
        """Compute deterministic SHA-256 digest for one event."""
        if self.audit_seq <= 0:
            raise ValueError("audit_seq must be positive.")
        payload = {
            "event_id": self.event_id,
            "audit_seq": self.audit_seq,
            "entity_id": self.entity_id,
            "event_type": self.event_type,
            "stage": self.stage,
            "actor_role": self.actor_role,
            "timestamp": self.timestamp,
            "note_digest": self.note_digest,
        }
        return sha256_hex(canonical_json(payload))


def compute_batch_digest(
    *,
    schema_version: int,
    first_seq: int,
    last_seq: int,
    previous_batch_digest: str | None,
    event_digests: list[str],
    salt: bytes,
) -> str:
    """Compute canonical salted SHA-256 digest for an AuditAnchor batch."""
    if schema_version <= 0:
        raise ValueError("schema_version must be positive.")
    if first_seq <= 0 or last_seq < first_seq:
        raise ValueError("Invalid batch sequence range.")
    if not event_digests:
        raise ValueError("Audit batch must contain at least one event.")
    if not salt:
        raise ValueError("Batch salt must be non-empty.")

    envelope = {
        "schema_version": schema_version,
        "first_seq": first_seq,
        "last_seq": last_seq,
        "previous_batch_digest": previous_batch_digest,
        "event_digests": event_digests,
        "salt_hex": salt.hex(),
    }
    return sha256_hex(canonical_json(envelope))


def compute_approval_receipt_digest(
    *,
    receipt_id: str,
    decision_event_id: str,
    approval_id: str | None,
    kind_code: int,
    actor_role: str,
    decision_scope: str,
    target_digest: str,
    salt: bytes,
) -> str:
    """Compute canonical salted SHA-256 digest for an ApprovalReceipt (kinds 1..5)."""
    if kind_code not in APPROVAL_KIND_LABELS:
        raise ValueError(f"Unsupported approval kind_code: {kind_code} (expected 1..5).")
    if not salt:
        raise ValueError("Receipt salt must be non-empty.")

    envelope = {
        "receipt_id": receipt_id,
        "decision_event_id": decision_event_id,
        "approval_id": approval_id,
        "kind_code": kind_code,
        "actor_role": actor_role,
        "decision_scope": decision_scope,
        "target_digest": target_digest,
        "salt_hex": salt.hex(),
    }
    return sha256_hex(canonical_json(envelope))


@dataclass(slots=True)
class AuditBatchRecord:
    """In-memory / DB-mirrored AuditAnchor batch record."""

    batch_id: str
    schema_version: int
    first_seq: int
    last_seq: int
    previous_batch_digest: str | None
    batch_digest: str
    salt_cipher: bytes
    salt_nonce: bytes
    key_id: str
    event_digests: list[tuple[str, int, str]]
    chain_id: int
    contract_address: str
    status: AnchorStatus = "PENDING"
    tx_hash: str | None = None
    block_number: int | None = None
    confirmed_at: datetime | None = None
    verification_status: VerificationStatus | None = None
    verified_at: datetime | None = None
    last_error: str | None = None


@dataclass(slots=True)
class ApprovalReceiptRecord:
    """In-memory / DB-mirrored ApprovalReceipt record (E05-D)."""

    receipt_id: str
    decision_event_id: str
    approval_id: str | None
    kind_code: int
    digest: str
    salt_cipher: bytes
    salt_nonce: bytes
    key_id: str
    chain_id: int
    contract_address: str
    status: AnchorStatus = "PENDING"
    tx_hash: str | None = None
    block_number: int | None = None
    confirmed_at: datetime | None = None
    verification_status: VerificationStatus | None = None
    verified_at: datetime | None = None
    last_error: str | None = None


@dataclass(slots=True)
class ModelRegistryRecord:
    """In-memory / DB-mirrored ModelRegistry record (E05-D)."""

    model_id: str
    model_version_id: str
    family_code: int
    version: int
    artifact_digest: str
    metrics_digest: str
    promotion_receipt_id: str
    chain_id: int
    contract_address: str
    status: AnchorStatus = "PENDING"
    tx_hash: str | None = None
    block_number: int | None = None
    confirmed_at: datetime | None = None
    verification_status: VerificationStatus | None = None
    verified_at: datetime | None = None
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Cryptographic verification outcome returned by read-only verify endpoints."""

    target_id: str
    verification_status: VerificationStatus
    expected_digest: str
    onchain_digest: str | None
    reason: str
    details: dict[str, Any] = field(default_factory=dict)
