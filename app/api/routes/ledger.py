"""E05-A/B/C/D Privacy, AuditAnchor, ApprovalReceipt, and ModelRegistry HTTP routes (B17)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from extensions.ledger.anchor_client import InMemoryLedgerContract, LedgerAnchorService
from extensions.ledger.canonical import AuditEventInput
from fastapi import APIRouter, Depends, Request

from app.adapters.storage.crypto import FieldEncryptor
from app.api.auth import Principal, require_permission
from app.core.domain.errors import NotFoundError

router = APIRouter(tags=["ledger-privacy"])


def get_ledger_service(request: Request) -> LedgerAnchorService:
    svc: LedgerAnchorService | None = getattr(request.app.state, "ledger_service", None)
    if svc is None:
        svc = LedgerAnchorService(
            backend=InMemoryLedgerContract(),
            encryptor=FieldEncryptor(),
        )
        request.app.state.ledger_service = svc
    return svc


def _serialize_verification(res: Any) -> dict[str, Any]:
    return {
        "target_id": res.target_id,
        "verification_status": res.verification_status,
        "expected_digest": res.expected_digest,
        "onchain_digest": res.onchain_digest,
        "reason": res.reason,
        "details": res.details,
    }


@router.get("/audit/anchors/{batch_id}")
async def get_audit_anchor(
    batch_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    batch = svc.batches.get(batch_id)
    if batch is None:
        raise NotFoundError(
            f"Audit anchor batch '{batch_id}' not found.",
            detail="Verify the batch_id exists before querying.",
        )
    data = asdict(batch)
    data.pop("salt_cipher", None)
    data.pop("salt_nonce", None)
    return data


@router.post("/audit/anchors/{batch_id}/verify")
async def verify_audit_anchor(
    batch_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("ledger:verify"))],
    source_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    batch = svc.batches.get(batch_id)
    if batch is None:
        raise NotFoundError(
            f"Audit anchor batch '{batch_id}' not found.",
            detail="Verify the batch_id exists before querying.",
        )
    events_store: dict[str, list[AuditEventInput]] = getattr(
        request.app.state, "ledger_source_events", {}
    )
    resolved_events = (
        [AuditEventInput(**e) for e in source_events]
        if source_events is not None
        else events_store.get(batch_id, [])
    )
    result = svc.verify_audit_batch(batch_id, source_events=resolved_events)
    return _serialize_verification(result)


@router.get("/audit/receipts/{receipt_id}")
async def get_approval_receipt(
    receipt_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    receipt = svc.receipts.get(receipt_id)
    if receipt is None:
        raise NotFoundError(
            f"Approval receipt '{receipt_id}' not found.",
            detail="Verify the receipt_id exists before querying.",
        )
    data = asdict(receipt)
    data.pop("salt_cipher", None)
    data.pop("salt_nonce", None)
    return data


@router.post("/audit/receipts/{receipt_id}/verify")
async def verify_approval_receipt(
    receipt_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("ledger:verify"))],
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    if receipt_id not in svc.receipts:
        raise NotFoundError(
            f"Approval receipt '{receipt_id}' not found.",
            detail="Verify the receipt_id exists before verifying.",
        )
    return _serialize_verification(svc.verify_approval_receipt(receipt_id))


@router.get("/learning/models/{model_id}/registry")
async def get_model_registry_entry(
    model_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    entry = svc.models.get(model_id)
    if entry is None:
        raise NotFoundError(
            f"ModelRegistry entry '{model_id}' not found.",
            detail="Verify the model_id exists before querying.",
        )
    return asdict(entry)


@router.post("/learning/models/{model_id}/verify")
async def verify_model_registry_entry(
    model_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("ledger:verify"))],
    local_artifact_digest: str | None = None,
) -> dict[str, Any]:
    svc = get_ledger_service(request)
    if model_id not in svc.models:
        raise NotFoundError(
            f"ModelRegistry entry '{model_id}' not found.",
            detail="Verify the model_id exists before verifying.",
        )
    result = svc.verify_model_registration(
        model_id, local_artifact_digest=local_artifact_digest
    )
    return _serialize_verification(result)


@router.get("/security/events")
async def get_security_events(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:security_events"))],
) -> dict[str, Any]:
    """Return RBAC-restricted E05-A/B DLP allow/deny and encryption audit events."""
    events: list[dict[str, Any]] = list(getattr(request.app.state, "security_events", []))
    return {"count": len(events), "events": events}
