"""Unit tests for pure domain models, time helpers, identity policy, and §12 errors."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from app.core import ports
from app.core.domain import (
    ApprovalRequiredError,
    DependencyUnavailableError,
    ErrorCode,
    ForbiddenError,
    HistoryEventType,
    IncidentStatus,
    InvalidInputError,
    InvalidStateTransitionError,
    MetricSample,
    MetricSeries,
    NotFoundError,
    RecentHumanChangeError,
    Role,
    SelfHealConflictError,
    ServiceNode,
    VerificationRequiredError,
    require_finite,
    to_bst_iso,
    to_utc,
)


def test_utc_and_bst_timestamp_normalization() -> None:
    """2026-12-03T02:01:00+06:00 normalizes to 2026-12-02T20:01:00Z and back to +06:00."""
    bst_input = "2026-12-03T02:01:00+06:00"
    utc_dt = to_utc(bst_input)
    assert utc_dt == datetime(2026, 12, 2, 20, 1, 0, tzinfo=UTC)
    assert to_bst_iso(utc_dt) == "2026-12-03T02:01:00+06:00"

    with pytest.raises(ValueError, match="timezone offset"):
        to_utc(datetime(2026, 12, 3, 2, 1, 0))


def test_distinct_entity_identity_fx_rates_service_vs_cache() -> None:
    """Identical values on fx-rates-service vs fx-rates-cache remain distinct (REQ-011)."""
    ts = datetime(2026, 12, 3, 20, 0, 0, tzinfo=UTC)
    svc_a = ServiceNode(
        id="fx-rates-service",
        name="FX Rates",
        owning_team="TEAM-FX",
        on_edge_path=True,
    )
    svc_b = ServiceNode(
        id="fx-rates-cache",
        name="FX Rates",
        owning_team="TEAM-FX",
        on_edge_path=False,
    )
    assert svc_a != svc_b

    series_a = MetricSeries(
        metric_name="http_requests_total",
        service="fx-rates-service",
        labels={"status_code": "503"},
        raw_labels={"status_code": "503"},
        samples=(MetricSample(timestamp=ts, value=12.0),),
    )
    series_b = MetricSeries(
        metric_name="http_requests_total",
        service="fx-rates-cache",
        labels={"status_code": "503"},
        raw_labels={"status_code": "503"},
        samples=(MetricSample(timestamp=ts, value=12.0),),
    )
    assert series_a != series_b


def test_nonfinite_float_rejected() -> None:
    """NaN and Infinity are rejected in require_finite and MetricSample."""
    ts = datetime(2026, 12, 3, 20, 0, 0, tzinfo=UTC)
    assert require_finite(0.999) == 0.999
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            require_finite(bad)
        with pytest.raises(ValueError, match="finite"):
            MetricSample(timestamp=ts, value=bad)


def test_all_domain_errors_serialize_to_section_12_shape() -> None:
    """Every DomainError exposes non-empty error, message, detail and exact HTTP status."""
    errors = [
        (InvalidInputError("Bad field", "Provide service"), ErrorCode.INVALID_INPUT, 422),
        (NotFoundError("Missing incident", "INC-999 not found"), ErrorCode.NOT_FOUND, 404),
        (ForbiddenError("Denied", "Requires platform_engineer"), ErrorCode.FORBIDDEN, 403),
        (
            ApprovalRequiredError("Needs approval", "Platform engineer"),
            ErrorCode.APPROVAL_REQUIRED,
            409,
        ),
        (
            InvalidStateTransitionError("Illegal", "Cannot close from DETECTED"),
            ErrorCode.INVALID_STATE_TRANSITION,
            409,
        ),
        (
            RecentHumanChangeError("Recent edit", "Changed 5m ago by human"),
            ErrorCode.RECENT_HUMAN_CHANGE,
            409,
        ),
        (
            SelfHealConflictError("GitOps conflict", "ArgoCD owns target"),
            ErrorCode.SELF_HEAL_CONFLICT,
            409,
        ),
        (
            VerificationRequiredError("Unverified", "Record verification first"),
            ErrorCode.VERIFICATION_REQUIRED,
            409,
        ),
        (
            DependencyUnavailableError("LLM down", "Falling back to rules"),
            ErrorCode.DEPENDENCY_UNAVAILABLE,
            503,
        ),
    ]
    for err, expected_code, expected_status in errors:
        body = err.to_dict()
        assert body["error"] == expected_code.value
        assert body["message"]
        assert body["detail"]
        assert err.http_status == expected_status


def test_mandatory_enums_and_ten_ports_present() -> None:
    """Exact 10 statuses, 6 roles, >=13 history events, and 10 ports are defined."""
    assert len(IncidentStatus) == 10
    assert len(Role) == 6
    assert len(HistoryEventType) >= 13
    expected_ports = (
        "MetricsQuery",
        "LogQuery",
        "TraceQuery",
        "ChangeEventPort",
        "RemediationPort",
        "ReasoningPort",
        "NotificationPort",
        "AuditStore",
        "Clock",
        "IncidentCommand",
    )
    for port_name in expected_ports:
        assert hasattr(ports, port_name)
    assert Decimal("0.999") > Decimal("0.99")
