"""Unit tests for E05-A sanitize_for_purpose deterministic DLP/allowlist boundary."""

from __future__ import annotations

from app.adapters.storage.privacy_sanitizer import Denied, SanitizedPayload, sanitize_for_purpose
from app.core.domain.enums import Role


def test_bearer_token_and_card_number_denied_without_leaking_secret() -> None:
    """Synthetic bearer token or card marker returns Denied without echoing the secret."""
    secret_tok = "Bearer super_secret_demo_token_12345"
    res_tok = sanitize_for_purpose(
        {"service": "payments-api", "summary": f"Header {secret_tok}"},
        Role.SRE,
        "hosted_llm",
        "attribution",
    )
    assert isinstance(res_tok, Denied)
    assert res_tok.rule_triggered == "BEARER_TOKEN_DETECTED"
    assert "super_secret_demo_token_12345" not in res_tok.reason

    card = "4111-2222-3333-4444"
    res_card = sanitize_for_purpose(
        {"service": "payments-api", "summary": f"Card {card}"},
        Role.SRE,
        "chat_notification",
        "alert",
    )
    assert isinstance(res_card, Denied)
    assert res_card.rule_triggered == "PAYMENT_CARD_DETECTED"
    assert card not in res_card.reason


def test_raw_logs_blocked_externally_while_telemetry_and_pseudonym_preserved() -> None:
    """raw_logs blocked for hosted_llm; safe telemetry preserved & merchant_id pseudonymized."""
    blocked = sanitize_for_purpose(
        {"service": "payments-api", "raw_logs": ["line 1"]},
        Role.SRE,
        "hosted_llm",
        "attribution",
    )
    assert isinstance(blocked, Denied)
    assert blocked.rule_triggered == "RAW_PRIVATE_FIELD_BLOCKED"

    ok = sanitize_for_purpose(
        {
            "incident_id": "INC-1",
            "service": "payments-api",
            "evidence_ids": ["EV-1"],
            "sli_value": "0.858",
            "merchant_id": "M-1007",
            "extra_internal_note": "dropped_from_external",
        },
        Role.SRE,
        "hosted_llm",
        "attribution",
    )
    assert isinstance(ok, SanitizedPayload)
    assert ok.data["service"] == "payments-api"
    assert ok.data["evidence_ids"] == ["EV-1"]
    assert ok.data["merchant_id"] != "M-1007"
    assert ok.data["merchant_id"].startswith("merch_")
    assert "extra_internal_note" not in ok.data
    assert "extra_internal_note" in ok.redacted_fields
