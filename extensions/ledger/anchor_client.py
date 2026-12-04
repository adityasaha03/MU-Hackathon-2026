"""E05-C/D Private Blockchain Ledger Client (Besu QBFT / Web3.py + InMemory test backend)."""

from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar, Protocol

from app.adapters.storage.crypto import CryptoError, EncryptedBlob, FieldEncryptor

from extensions.ledger.canonical import (
    APPROVAL_KIND_LABELS,
    MODEL_FAMILY_LABELS,
    ApprovalReceiptRecord,
    AuditBatchRecord,
    AuditEventInput,
    ModelRegistryRecord,
    VerificationResult,
    compute_approval_receipt_digest,
    compute_batch_digest,
)

DEFAULT_CHAIN_ID = 13370
DEFAULT_AUDIT_ANCHOR_ADDRESS = "0x1000000000000000000000000000000000000001"
DEFAULT_APPROVAL_RECEIPT_ADDRESS = "0x1000000000000000000000000000000000000002"
DEFAULT_MODEL_REGISTRY_ADDRESS = "0x1000000000000000000000000000000000000003"


class ChainUnavailableError(RuntimeError):
    """Raised when the Besu QBFT RPC endpoint is unreachable or times out."""


class ChainConflictError(ValueError):
    """Raised when attempting to overwrite an append-only contract entry."""


@dataclass(frozen=True, slots=True)
class TxReceipt:
    """Minimal confirmed transaction receipt."""

    tx_hash: str
    block_number: int
    chain_id: int
    contract_address: str
    confirmed_at: datetime


class ChainBackend(Protocol):
    """Backend interface implemented by Web3BesuClient and InMemoryLedgerContract."""

    @property
    def chain_id(self) -> int: ...

    def submit_audit_batch(self, batch: AuditBatchRecord) -> TxReceipt: ...

    def read_audit_batch(self, batch_id: str) -> dict[str, Any] | None: ...

    def submit_approval_receipt(self, receipt: ApprovalReceiptRecord) -> TxReceipt: ...

    def read_approval_receipt(self, receipt_id: str) -> dict[str, Any] | None: ...

    def submit_model_registration(self, entry: ModelRegistryRecord) -> TxReceipt: ...

    def read_model_registration(self, model_id: str) -> dict[str, Any] | None: ...


class InMemoryLedgerContract:
    """Deterministic append-only local contract simulator for E05-C/D contracts."""

    def __init__(self, *, chain_id: int = DEFAULT_CHAIN_ID) -> None:
        self._chain_id = chain_id
        self._block_number = 100
        self._lock = threading.Lock()
        self.outage: bool = False
        self._batches: dict[str, dict[str, Any]] = {}
        self._receipts: dict[str, dict[str, Any]] = {}
        self._models: dict[str, dict[str, Any]] = {}

    @property
    def chain_id(self) -> int:
        return self._chain_id

    def _next_receipt(self, key: str, contract_address: str) -> TxReceipt:
        self._block_number += 1
        tx_digest = hashlib.sha256(f"{key}:{self._block_number}".encode()).hexdigest()
        return TxReceipt(
            tx_hash="0x" + tx_digest,
            block_number=self._block_number,
            chain_id=self._chain_id,
            contract_address=contract_address,
            confirmed_at=datetime.now(UTC),
        )

    def _require_online(self) -> None:
        if self.outage:
            raise ChainUnavailableError("Besu QBFT RPC endpoint unreachable (simulated outage).")

    def submit_audit_batch(self, batch: AuditBatchRecord) -> TxReceipt:
        self._require_online()
        with self._lock:
            existing = self._batches.get(batch.batch_id)
            if existing is not None:
                if existing["batch_digest"] == batch.batch_digest:
                    return TxReceipt(
                        tx_hash=existing["tx_hash"],
                        block_number=existing["block_number"],
                        chain_id=self._chain_id,
                        contract_address=batch.contract_address,
                        confirmed_at=existing["confirmed_at"],
                    )
                raise ChainConflictError(
                    f"Batch '{batch.batch_id}' already anchored with conflicting digest."
                )
            receipt = self._next_receipt(batch.batch_id, batch.contract_address)
            self._batches[batch.batch_id] = {
                "schema_version": batch.schema_version,
                "first_seq": batch.first_seq,
                "last_seq": batch.last_seq,
                "previous_batch_digest": batch.previous_batch_digest,
                "batch_digest": batch.batch_digest,
                "tx_hash": receipt.tx_hash,
                "block_number": receipt.block_number,
                "confirmed_at": receipt.confirmed_at,
            }
            return receipt

    def read_audit_batch(self, batch_id: str) -> dict[str, Any] | None:
        self._require_online()
        return self._batches.get(batch_id)

    def submit_approval_receipt(self, receipt: ApprovalReceiptRecord) -> TxReceipt:
        self._require_online()
        with self._lock:
            existing = self._receipts.get(receipt.receipt_id)
            if existing is not None:
                if existing["digest"] == receipt.digest:
                    return TxReceipt(
                        tx_hash=existing["tx_hash"],
                        block_number=existing["block_number"],
                        chain_id=self._chain_id,
                        contract_address=receipt.contract_address,
                        confirmed_at=existing["confirmed_at"],
                    )
                raise ChainConflictError(
                    f"Receipt '{receipt.receipt_id}' already anchored with conflicting digest."
                )
            tx = self._next_receipt(receipt.receipt_id, receipt.contract_address)
            self._receipts[receipt.receipt_id] = {
                "kind_code": receipt.kind_code,
                "digest": receipt.digest,
                "tx_hash": tx.tx_hash,
                "block_number": tx.block_number,
                "confirmed_at": tx.confirmed_at,
            }
            return tx

    def read_approval_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        self._require_online()
        return self._receipts.get(receipt_id)

    def submit_model_registration(self, entry: ModelRegistryRecord) -> TxReceipt:
        self._require_online()
        with self._lock:
            existing = self._models.get(entry.model_id)
            if existing is not None:
                if existing["artifact_digest"] == entry.artifact_digest:
                    return TxReceipt(
                        tx_hash=existing["tx_hash"],
                        block_number=existing["block_number"],
                        chain_id=self._chain_id,
                        contract_address=entry.contract_address,
                        confirmed_at=existing["confirmed_at"],
                    )
                raise ChainConflictError(
                    f"Model '{entry.model_id}' already registered with conflicting digest."
                )
            tx = self._next_receipt(entry.model_id, entry.contract_address)
            self._models[entry.model_id] = {
                "family_code": entry.family_code,
                "version": entry.version,
                "artifact_digest": entry.artifact_digest,
                "metrics_digest": entry.metrics_digest,
                "promotion_receipt_id": entry.promotion_receipt_id,
                "tx_hash": tx.tx_hash,
                "block_number": tx.block_number,
                "confirmed_at": tx.confirmed_at,
            }
            return tx

    def read_model_registration(self, model_id: str) -> dict[str, Any] | None:
        self._require_online()
        return self._models.get(model_id)


class Web3BesuClient:
    """Real Web3.py JSON-RPC client for 4-validator Hyperledger Besu QBFT."""

    AUDIT_ANCHOR_ABI: ClassVar[list[dict[str, Any]]] = [
        {
            "name": "anchorBatch",
            "type": "function",
            "stateMutability": "nonpayable",
            "inputs": [
                {"name": "batchId", "type": "bytes32"},
                {"name": "schemaVersion", "type": "uint32"},
                {"name": "firstSeq", "type": "uint64"},
                {"name": "lastSeq", "type": "uint64"},
                {"name": "previousBatchDigest", "type": "bytes32"},
                {"name": "batchDigest", "type": "bytes32"},
            ],
            "outputs": [],
        },
        {
            "name": "getBatch",
            "type": "function",
            "stateMutability": "view",
            "inputs": [{"name": "batchId", "type": "bytes32"}],
            "outputs": [
                {"name": "schemaVersion", "type": "uint32"},
                {"name": "firstSeq", "type": "uint64"},
                {"name": "lastSeq", "type": "uint64"},
                {"name": "previousBatchDigest", "type": "bytes32"},
                {"name": "batchDigest", "type": "bytes32"},
                {"name": "anchoredAt", "type": "uint256"},
                {"name": "exists", "type": "bool"},
            ],
        },
    ]

    def __init__(
        self,
        rpc_url: str,
        *,
        chain_id: int = DEFAULT_CHAIN_ID,
        private_key: str | None = None,
        audit_anchor_address: str = DEFAULT_AUDIT_ANCHOR_ADDRESS,
    ) -> None:
        from web3 import Web3
        from web3.types import TxParams

        self._w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 5}))
        self._tx_params_cls = TxParams
        self._chain_id = chain_id
        self._private_key = private_key
        self._audit_anchor_address = Web3.to_checksum_address(audit_anchor_address)
        self._nonce_lock = threading.Lock()

    @property
    def chain_id(self) -> int:
        return self._chain_id

    @staticmethod
    def _to_bytes32(value: str | None) -> bytes:
        if not value:
            return b"\x00" * 32
        cleaned = value[2:] if value.startswith("0x") else value
        if len(cleaned) == 64 and all(c in "0123456789abcdefABCDEF" for c in cleaned):
            return bytes.fromhex(cleaned)
        return hashlib.sha256(value.encode("utf-8")).digest()

    def _require_connected(self) -> None:
        try:
            if not self._w3.is_connected():
                raise ChainUnavailableError("Besu QBFT node is not connected.")
        except Exception as exc:
            raise ChainUnavailableError(f"Besu RPC error: {exc}") from exc

    def submit_audit_batch(self, batch: AuditBatchRecord) -> TxReceipt:
        self._require_connected()
        if not self._private_key:
            raise ChainUnavailableError("BESU_SIGNER_KEY is not configured.")
        with self._nonce_lock:
            acct = self._w3.eth.account.from_key(self._private_key)
            contract = self._w3.eth.contract(
                address=self._audit_anchor_address,
                abi=self.AUDIT_ANCHOR_ABI,
            )
            nonce = self._w3.eth.get_transaction_count(acct.address, "pending")
            tx_params: Any = {
                "chainId": self._chain_id,
                "from": acct.address,
                "nonce": nonce,
                "gas": 300_000,
                "gasPrice": 0,
            }
            tx = contract.functions.anchorBatch(
                self._to_bytes32(batch.batch_id),
                batch.schema_version,
                batch.first_seq,
                batch.last_seq,
                self._to_bytes32(batch.previous_batch_digest),
                self._to_bytes32(batch.batch_digest),
            ).build_transaction(tx_params)
            signed = acct.sign_transaction(tx)
            tx_hash = self._w3.eth.send_raw_transaction(signed.raw_transaction)
            receipt = self._w3.eth.wait_for_transaction_receipt(tx_hash, timeout=15)
            return TxReceipt(
                tx_hash=receipt["transactionHash"].hex(),
                block_number=int(receipt["blockNumber"]),
                chain_id=self._chain_id,
                contract_address=self._audit_anchor_address,
                confirmed_at=datetime.now(UTC),
            )

    def read_audit_batch(self, batch_id: str) -> dict[str, Any] | None:
        self._require_connected()
        contract = self._w3.eth.contract(
            address=self._audit_anchor_address,
            abi=self.AUDIT_ANCHOR_ABI,
        )
        schema_v, first_seq, last_seq, prev_d, batch_d, _, exists = (
            contract.functions.getBatch(self._to_bytes32(batch_id)).call()
        )
        if not exists:
            return None
        return {
            "schema_version": int(schema_v),
            "first_seq": int(first_seq),
            "last_seq": int(last_seq),
            "previous_batch_digest": "0x" + bytes(prev_d).hex(),
            "batch_digest": "0x" + bytes(batch_d).hex(),
        }

    def submit_approval_receipt(self, receipt: ApprovalReceiptRecord) -> TxReceipt:
        raise ChainUnavailableError("ApprovalReceipt Web3 contract address not deployed.")

    def read_approval_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        raise ChainUnavailableError("ApprovalReceipt Web3 contract address not deployed.")

    def submit_model_registration(self, entry: ModelRegistryRecord) -> TxReceipt:
        raise ChainUnavailableError("ModelRegistry Web3 contract address not deployed.")

    def read_model_registration(self, model_id: str) -> dict[str, Any] | None:
        raise ChainUnavailableError("ModelRegistry Web3 contract address not deployed.")


class LedgerAnchorService:
    """High-level E05-C/D anchor & verification orchestrator failing open on chain outage."""

    def __init__(
        self,
        backend: ChainBackend,
        encryptor: FieldEncryptor,
        *,
        audit_contract: str = DEFAULT_AUDIT_ANCHOR_ADDRESS,
        receipt_contract: str = DEFAULT_APPROVAL_RECEIPT_ADDRESS,
        registry_contract: str = DEFAULT_MODEL_REGISTRY_ADDRESS,
    ) -> None:
        self._backend = backend
        self._encryptor = encryptor
        self._audit_contract = audit_contract
        self._receipt_contract = receipt_contract
        self._registry_contract = registry_contract
        self.batches: dict[str, AuditBatchRecord] = {}
        self.receipts: dict[str, ApprovalReceiptRecord] = {}
        self.models: dict[str, ModelRegistryRecord] = {}

    def create_audit_batch(
        self,
        *,
        batch_id: str,
        events: list[AuditEventInput],
        previous_batch: AuditBatchRecord | None = None,
        schema_version: int = 1,
    ) -> AuditBatchRecord:
        if batch_id in self.batches:
            raise ValueError(f"Audit batch '{batch_id}' already exists.")
        if not events:
            raise ValueError("Cannot create an empty audit batch.")
        ordered = sorted(events, key=lambda e: e.audit_seq)
        first_seq = ordered[0].audit_seq
        last_seq = ordered[-1].audit_seq
        expected_seqs = list(range(first_seq, last_seq + 1))
        if [e.audit_seq for e in ordered] != expected_seqs:
            raise ValueError("Audit batch events must have contiguous audit_seq values.")
        if previous_batch is not None and first_seq != previous_batch.last_seq + 1:
            raise ValueError(
                f"Batch '{batch_id}' first_seq={first_seq} must follow "
                f"previous last_seq={previous_batch.last_seq}."
            )
        prev_digest = previous_batch.batch_digest if previous_batch is not None else None
        event_digests = [(e.event_id, e.audit_seq, e.canonical_digest()) for e in ordered]
        salt = os.urandom(16)
        batch_digest = compute_batch_digest(
            schema_version=schema_version,
            first_seq=first_seq,
            last_seq=last_seq,
            previous_batch_digest=prev_digest,
            event_digests=[d for _, _, d in event_digests],
            salt=salt,
        )
        salt_blob = self._encryptor.encrypt(
            salt,
            entity_type="audit_batch",
            entity_id=batch_id,
            field_name="salt",
            schema_version=schema_version,
        )
        record = AuditBatchRecord(
            batch_id=batch_id,
            schema_version=schema_version,
            first_seq=first_seq,
            last_seq=last_seq,
            previous_batch_digest=prev_digest,
            batch_digest=batch_digest,
            salt_cipher=salt_blob.ciphertext,
            salt_nonce=salt_blob.nonce,
            key_id=salt_blob.key_id,
            event_digests=event_digests,
            chain_id=self._backend.chain_id,
            contract_address=self._audit_contract,
        )
        self.batches[batch_id] = record
        return record

    def anchor_batch(self, batch_id: str) -> AuditBatchRecord:
        record = self.batches[batch_id]
        try:
            receipt = self._backend.submit_audit_batch(record)
        except ChainUnavailableError as exc:
            record.status = "FAILED"
            record.last_error = str(exc)[:200]
            return record
        except ChainConflictError as exc:
            record.status = "MISMATCH"
            record.last_error = str(exc)[:200]
            return record

        record.status = "ANCHORED"
        record.tx_hash = receipt.tx_hash
        record.block_number = receipt.block_number
        record.confirmed_at = receipt.confirmed_at
        record.last_error = None
        return record

    def verify_audit_batch(
        self,
        batch_id: str,
        *,
        source_events: list[AuditEventInput],
    ) -> VerificationResult:
        record = self.batches[batch_id]
        try:
            salt = self._encryptor.decrypt(
                EncryptedBlob(
                    ciphertext=record.salt_cipher,
                    nonce=record.salt_nonce,
                    key_id=record.key_id,
                ),
                entity_type="audit_batch",
                entity_id=batch_id,
                field_name="salt",
                schema_version=record.schema_version,
            )
        except CryptoError as exc:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="MISMATCH",
                expected_digest=record.batch_digest,
                onchain_digest=None,
                reason=f"Salt decryption failed: {exc}",
            )

        ordered = sorted(source_events, key=lambda e: e.audit_seq)
        expected_seqs = list(range(record.first_seq, record.last_seq + 1))
        if [e.audit_seq for e in ordered] != expected_seqs:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="MISMATCH",
                expected_digest=record.batch_digest,
                onchain_digest=None,
                reason="Missing or non-contiguous source events detected during recomputation.",
            )

        recomputed = compute_batch_digest(
            schema_version=record.schema_version,
            first_seq=record.first_seq,
            last_seq=record.last_seq,
            previous_batch_digest=record.previous_batch_digest,
            event_digests=[e.canonical_digest() for e in ordered],
            salt=salt,
        )
        if recomputed != record.batch_digest:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="MISMATCH",
                expected_digest=record.batch_digest,
                onchain_digest=recomputed,
                reason=(
                    "Recomputed batch digest differs from committed batch digest "
                    "(tamper detected)."
                ),
            )

        try:
            onchain = self._backend.read_audit_batch(batch_id)
        except ChainUnavailableError as exc:
            record.verification_status = "UNAVAILABLE"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="UNAVAILABLE",
                expected_digest=recomputed,
                onchain_digest=None,
                reason=f"Besu RPC unavailable: {exc}",
            )

        if onchain is None:
            record.verification_status = "NOT_ANCHORED"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="NOT_ANCHORED",
                expected_digest=recomputed,
                onchain_digest=None,
                reason="Batch has not been anchored on-chain yet.",
            )

        onchain_digest = str(onchain["batch_digest"])
        if onchain_digest != recomputed:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=batch_id,
                verification_status="MISMATCH",
                expected_digest=recomputed,
                onchain_digest=onchain_digest,
                reason="On-chain AuditAnchor digest does not match recomputed digest.",
            )

        record.verification_status = "MATCH"
        record.verified_at = datetime.now(UTC)
        return VerificationResult(
            target_id=batch_id,
            verification_status="MATCH",
            expected_digest=recomputed,
            onchain_digest=onchain_digest,
            reason="Recomputed canonical salted digest matches AuditAnchor on-chain record.",
            details={
                "first_seq": record.first_seq,
                "last_seq": record.last_seq,
                "tx_hash": record.tx_hash,
                "block_number": record.block_number,
            },
        )

    def create_approval_receipt(
        self,
        *,
        receipt_id: str,
        decision_event_id: str,
        approval_id: str | None,
        kind_code: int,
        actor_role: str,
        decision_scope: str,
        target_digest: str,
    ) -> ApprovalReceiptRecord:
        if kind_code not in APPROVAL_KIND_LABELS:
            raise ValueError(f"Unsupported approval kind_code {kind_code}; expected 1..5.")
        salt = os.urandom(16)
        digest = compute_approval_receipt_digest(
            receipt_id=receipt_id,
            decision_event_id=decision_event_id,
            approval_id=approval_id,
            kind_code=kind_code,
            actor_role=actor_role,
            decision_scope=decision_scope,
            target_digest=target_digest,
            salt=salt,
        )
        salt_blob = self._encryptor.encrypt(
            salt,
            entity_type="approval_receipt",
            entity_id=receipt_id,
            field_name="salt",
            schema_version=1,
        )
        record = ApprovalReceiptRecord(
            receipt_id=receipt_id,
            decision_event_id=decision_event_id,
            approval_id=approval_id,
            kind_code=kind_code,
            digest=digest,
            salt_cipher=salt_blob.ciphertext,
            salt_nonce=salt_blob.nonce,
            key_id=salt_blob.key_id,
            chain_id=self._backend.chain_id,
            contract_address=self._receipt_contract,
        )
        self.receipts[receipt_id] = record
        return record

    def anchor_approval_receipt(self, receipt_id: str) -> ApprovalReceiptRecord:
        record = self.receipts[receipt_id]
        try:
            tx = self._backend.submit_approval_receipt(record)
        except ChainUnavailableError as exc:
            record.status = "FAILED"
            record.last_error = str(exc)[:200]
            return record
        except ChainConflictError as exc:
            record.status = "MISMATCH"
            record.last_error = str(exc)[:200]
            return record

        record.status = "ANCHORED"
        record.tx_hash = tx.tx_hash
        record.block_number = tx.block_number
        record.confirmed_at = tx.confirmed_at
        record.last_error = None
        return record

    def verify_approval_receipt(self, receipt_id: str) -> VerificationResult:
        record = self.receipts[receipt_id]
        try:
            onchain = self._backend.read_approval_receipt(receipt_id)
        except ChainUnavailableError as exc:
            record.verification_status = "UNAVAILABLE"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=receipt_id,
                verification_status="UNAVAILABLE",
                expected_digest=record.digest,
                onchain_digest=None,
                reason=f"Besu RPC unavailable: {exc}",
            )

        if onchain is None:
            record.verification_status = "NOT_ANCHORED"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=receipt_id,
                verification_status="NOT_ANCHORED",
                expected_digest=record.digest,
                onchain_digest=None,
                reason="ApprovalReceipt has not been anchored on-chain yet.",
            )

        onchain_digest = str(onchain["digest"])
        if onchain_digest != record.digest or int(onchain["kind_code"]) != record.kind_code:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=receipt_id,
                verification_status="MISMATCH",
                expected_digest=record.digest,
                onchain_digest=onchain_digest,
                reason="On-chain ApprovalReceipt digest or kind_code mismatch.",
            )

        record.verification_status = "MATCH"
        record.verified_at = datetime.now(UTC)
        return VerificationResult(
            target_id=receipt_id,
            verification_status="MATCH",
            expected_digest=record.digest,
            onchain_digest=onchain_digest,
            reason="ApprovalReceipt digest and kind_code verified on-chain.",
            details={
                "kind_code": record.kind_code,
                "kind_label": APPROVAL_KIND_LABELS[record.kind_code],
                "tx_hash": record.tx_hash,
            },
        )

    def register_model(
        self,
        *,
        model_id: str,
        model_version_id: str,
        family_code: int,
        version: int,
        artifact_digest: str,
        metrics_digest: str,
        promotion_receipt_id: str,
    ) -> ModelRegistryRecord:
        if family_code not in MODEL_FAMILY_LABELS:
            raise ValueError(f"Unsupported family_code {family_code}; expected 1 (FL) or 2 (RL).")
        if version <= 0:
            raise ValueError("Model version must be positive.")
        promo = self.receipts.get(promotion_receipt_id)
        if promo is None or promo.kind_code != 5 or promo.status != "ANCHORED":
            raise ValueError(
                "Model registration requires an ANCHORED kind=5 (model_promotion) ApprovalReceipt."
            )
        record = ModelRegistryRecord(
            model_id=model_id,
            model_version_id=model_version_id,
            family_code=family_code,
            version=version,
            artifact_digest=artifact_digest,
            metrics_digest=metrics_digest,
            promotion_receipt_id=promotion_receipt_id,
            chain_id=self._backend.chain_id,
            contract_address=self._registry_contract,
        )
        self.models[model_id] = record
        return record

    def anchor_model_registration(self, model_id: str) -> ModelRegistryRecord:
        record = self.models[model_id]
        try:
            tx = self._backend.submit_model_registration(record)
        except ChainUnavailableError as exc:
            record.status = "FAILED"
            record.last_error = str(exc)[:200]
            return record
        except ChainConflictError as exc:
            record.status = "MISMATCH"
            record.last_error = str(exc)[:200]
            return record

        record.status = "ANCHORED"
        record.tx_hash = tx.tx_hash
        record.block_number = tx.block_number
        record.confirmed_at = tx.confirmed_at
        record.last_error = None
        return record

    def verify_model_registration(
        self,
        model_id: str,
        *,
        local_artifact_digest: str | None = None,
    ) -> VerificationResult:
        record = self.models[model_id]
        if local_artifact_digest is not None and local_artifact_digest != record.artifact_digest:
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=model_id,
                verification_status="MISMATCH",
                expected_digest=record.artifact_digest,
                onchain_digest=local_artifact_digest,
                reason="Local frozen model artifact digest does not match registered digest.",
            )

        try:
            onchain = self._backend.read_model_registration(model_id)
        except ChainUnavailableError as exc:
            record.verification_status = "UNAVAILABLE"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=model_id,
                verification_status="UNAVAILABLE",
                expected_digest=record.artifact_digest,
                onchain_digest=None,
                reason=f"Besu RPC unavailable: {exc}",
            )

        if onchain is None:
            record.verification_status = "NOT_ANCHORED"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=model_id,
                verification_status="NOT_ANCHORED",
                expected_digest=record.artifact_digest,
                onchain_digest=None,
                reason="ModelRegistry entry has not been anchored on-chain yet.",
            )

        onchain_digest = str(onchain["artifact_digest"])
        if (
            onchain_digest != record.artifact_digest
            or str(onchain["metrics_digest"]) != record.metrics_digest
            or int(onchain["family_code"]) != record.family_code
            or int(onchain["version"]) != record.version
        ):
            record.verification_status = "MISMATCH"
            record.verified_at = datetime.now(UTC)
            return VerificationResult(
                target_id=model_id,
                verification_status="MISMATCH",
                expected_digest=record.artifact_digest,
                onchain_digest=onchain_digest,
                reason="On-chain ModelRegistry entry does not match frozen model metadata.",
            )

        record.verification_status = "MATCH"
        record.verified_at = datetime.now(UTC)
        return VerificationResult(
            target_id=model_id,
            verification_status="MATCH",
            expected_digest=record.artifact_digest,
            onchain_digest=onchain_digest,
            reason="Frozen model artifact & metrics digests verified against ModelRegistry.",
            details={
                "family": MODEL_FAMILY_LABELS[record.family_code],
                "version": record.version,
                "tx_hash": record.tx_hash,
            },
        )
