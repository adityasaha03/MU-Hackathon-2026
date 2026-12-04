"""E05-A deterministic DLP, allowlist, and pseudonymization boundary."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from app.core.domain.enums import Role

_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_API_KEY_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,})\b"
)
_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {"password", "secret", "token", "api_key", "private_key", "authorization", "cookie"}
)
_BLOCKED_RAW_FIELDS_FOR_EXTERNAL: frozenset[str] = frozenset(
    {"raw_logs", "raw_payload", "auth_header", "cookie"}
)

_ALLOWLISTED_DESTINATIONS: frozenset[str] = frozenset(
    {"hosted_llm", "chat_notification", "audit_export", "internal_ui", "blockchain_anchor"}
)

_SAFE_TELEMETRY_FIELDS: frozenset[str] = frozenset(
    {
        "incident_id",
        "service",
        "status",
        "severity",
        "summary",
        "evidence_ids",
        "metrics",
        "sli_value",
        "burn_rate",
        "query_records",
        "object_kind",
        "object_name",
        "field",
        "previous_value",
        "current_value",
        "change_event",
        "merchant_id",
    }
)


@dataclass(frozen=True, slots=True)
class SanitizedPayload:
    """Approved, sanitized egress payload with pseudonymization metadata."""

    destination: str
    purpose: str
    principal_role: Role
    data: dict[str, Any]
    redacted_fields: tuple[str, ...] = ()
    pseudonymized_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Denied:
    """Fail-closed DLP denial (never echoes secret material in reason)."""

    destination: str
    purpose: str
    rule_triggered: str
    reason: str


def _pseudonymize_merchant(merchant_id: str, salt: str = "cha-bagan-e05a") -> str:
    digest = hashlib.sha256(f"{salt}:{merchant_id}".encode()).hexdigest()[:12]
    return f"merch_{digest}"


def _contains_sensitive_pattern(text: str) -> str | None:
    if _BEARER_RE.search(text):
        return "BEARER_TOKEN_DETECTED"
    if _API_KEY_RE.search(text):
        return "API_KEY_DETECTED"
    if _CARD_RE.search(text):
        return "PAYMENT_CARD_DETECTED"
    return None


def _scan_recursive(
    obj: Any,
    path: str = "",
) -> tuple[str | None, str | None]:
    """Return (rule_triggered, field_path) if sensitive/ambiguous data is found."""
    if isinstance(obj, bytes):
        return "AMBIGUOUS_BINARY_ENCODING", path or "root"
    if isinstance(obj, str):
        rule = _contains_sensitive_pattern(obj)
        if rule:
            return rule, path or "root"
        return None, None
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            sub_path = f"{path}.{key_str}" if path else key_str
            if key_str.lower() in _SENSITIVE_KEYS:
                return "SENSITIVE_KEY_DETECTED", sub_path
            rule, bad_path = _scan_recursive(v, sub_path)
            if rule:
                return rule, bad_path
        return None, None
    if isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            rule, bad_path = _scan_recursive(item, f"{path}[{idx}]")
            if rule:
                return rule, bad_path
    return None, None


def sanitize_for_purpose(
    data: dict[str, Any],
    principal_role: Role,
    destination: str,
    purpose: str,
) -> SanitizedPayload | Denied:
    """Deterministic E05-A DLP & allowlist egress gate (fails closed on secrets/encoding)."""
    if destination not in _ALLOWLISTED_DESTINATIONS:
        return Denied(
            destination=destination,
            purpose=purpose,
            rule_triggered="DESTINATION_NOT_ALLOWLISTED",
            reason=f"Destination '{destination}' is not in E05-A egress allowlist.",
        )

    if not isinstance(data, dict):
        return Denied(
            destination=destination,
            purpose=purpose,
            rule_triggered="AMBIGUOUS_PAYLOAD_TYPE",
            reason="Egress payload must be a structured dictionary.",
        )

    is_external = destination in {"hosted_llm", "chat_notification"}
    if is_external:
        for blocked_key in _BLOCKED_RAW_FIELDS_FOR_EXTERNAL:
            if blocked_key in data:
                return Denied(
                    destination=destination,
                    purpose=purpose,
                    rule_triggered="RAW_PRIVATE_FIELD_BLOCKED",
                    reason=(
                        f"Field '{blocked_key}' is blocked for destination '{destination}'."
                    ),
                )

    rule, bad_path = _scan_recursive(data)
    if rule is not None:
        return Denied(
            destination=destination,
            purpose=purpose,
            rule_triggered=rule,
            reason=f"Blocked sensitive or ambiguous content at field '{bad_path}' ({rule}).",
        )

    sanitized: dict[str, Any] = {}
    pseudonymized: list[str] = []
    redacted: list[str] = []

    for key, val in data.items():
        if is_external and key not in _SAFE_TELEMETRY_FIELDS:
            redacted.append(key)
            continue
        if key == "merchant_id" and isinstance(val, str) and destination != "internal_ui":
            sanitized[key] = _pseudonymize_merchant(val)
            pseudonymized.append(key)
        else:
            sanitized[key] = val

    return SanitizedPayload(
        destination=destination,
        purpose=purpose,
        principal_role=principal_role,
        data=sanitized,
        redacted_fields=tuple(redacted),
        pseudonymized_fields=tuple(pseudonymized),
    )
