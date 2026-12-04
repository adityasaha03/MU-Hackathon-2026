"""EXT-005 (E05-A/B): Privacy sanitization, AES-256-GCM crypto, and RBAC security events."""

from __future__ import annotations

import os

import pytest
from app.adapters.storage.crypto import CryptoError, EncryptedBlob, FieldEncryptor
from app.adapters.storage.privacy_sanitizer import Denied, SanitizedPayload, sanitize_for_purpose
from app.api.auth import issue_token
from app.api.main import create_app
from app.core.domain.enums import Role
from fastapi.testclient import TestClient


def test_e05a_dlp_blocks_secrets_and_unallowlisted_egress() -> None:
    secret_payload = {
        "incident_id": "INC-101",
        "summary": "Bearer sk-live-secret-token-1234567890 leaked",
    }
    denied_llm = sanitize_for_purpose(
        secret_payload,
        Role.SRE,
        destination="hosted_llm",
        purpose="attribution",
    )
    assert isinstance(denied_llm, Denied)

    denied_dest = sanitize_for_purpose(
        {"incident_id": "INC-101"},
        Role.SRE,
        destination="unknown_external_webhook",
        purpose="notify",
    )
    assert isinstance(denied_dest, Denied)
    assert denied_dest.rule_triggered == "DESTINATION_NOT_ALLOWLISTED"

    safe_payload = {
        "incident_id": "INC-101",
        "service": "payments-api",
        "severity": "P1",
    }
    allowed = sanitize_for_purpose(
        safe_payload,
        Role.SRE,
        destination="blockchain_anchor",
        purpose="audit_anchor",
    )
    assert isinstance(allowed, SanitizedPayload)


def test_e05b_aes256_gcm_fails_closed_on_tamper_or_wrong_aad() -> None:
    enc = FieldEncryptor(key_bytes=os.urandom(32), key_id="e05-test-v1")
    blob = enc.encrypt(
        "raw-sensitive-secret",
        entity_type="restricted_payload",
        entity_id="RP-1",
        field_name="rationale",
    )
    assert len(blob.nonce) == 12
    assert enc.decrypt(
        blob,
        entity_type="restricted_payload",
        entity_id="RP-1",
        field_name="rationale",
    ) == b"raw-sensitive-secret"

    tampered = EncryptedBlob(
        ciphertext=bytes([blob.ciphertext[0] ^ 0xFF]) + blob.ciphertext[1:],
        nonce=blob.nonce,
        key_id=blob.key_id,
    )
    with pytest.raises(CryptoError):
        enc.decrypt(
            tampered,
            entity_type="restricted_payload",
            entity_id="RP-1",
            field_name="rationale",
        )

    with pytest.raises(CryptoError):
        enc.decrypt(
            blob,
            entity_type="restricted_payload",
            entity_id="RP-2",
            field_name="rationale",
        )


def test_security_events_endpoint_enforces_security_reviewer_rbac() -> None:
    app = create_app()
    app.state.security_events = [
        {"id": "SEC-1", "rule": "RAW_PRIVATE_FIELD_BLOCKED", "destination": "hosted_llm"}
    ]
    client = TestClient(app)

    sre_token = issue_token(Role.SRE)
    r_forbidden = client.get(
        "/security/events",
        headers={"Authorization": f"Bearer {sre_token}"},
    )
    assert r_forbidden.status_code == 403

    sec_token = issue_token(Role.SECURITY_REVIEWER)
    r_ok = client.get(
        "/security/events",
        headers={"Authorization": f"Bearer {sec_token}"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["count"] == 1
