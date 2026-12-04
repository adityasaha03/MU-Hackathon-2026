"""Unit tests for R3 retry amplification and explainable severity (Cases D, E, N)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.core.domain.enums import Severity
from app.core.domain.models import BlastRadius, ServiceNode, SLOResult, TierEvaluation
from app.core.policies.severity import PodStatus, assign_severity
from app.core.stages.correlate_blast import compute_blast_radius, compute_retry_amplification


def test_case_d_retry_amplification_counters() -> None:
    """Case D: 3600/32400 (11.1%) attempts fail, 1200/30000 (4%) user fail, 3x, 1.08x load."""
    amp = compute_retry_amplification(
        requests=(),
        upstream_rq_total=32400,
        upstream_rq_retry=2400,
        upstream_rq_failed=3600,
        unique_failed_requests=1200,
    )
    assert amp.user_visible_requests == 30000
    assert amp.user_visible_errors == 1200
    assert amp.attempts_per_failed_request == Decimal("3")
    assert amp.load_amplification_factor == Decimal("1.08")
    assert amp.user_visible_error_rate == Decimal("0.04")
    assert round(amp.internal_attempt_error_rate, 4) == Decimal("0.1111")
    assert amp.derived_from_counters is True


def test_case_e_single_crashed_pod_is_sev2_naming_pod() -> None:
    """1 crashed pod out of 6 with zero edge burn -> SEV-2 naming the exact pod."""
    pods = [
        PodStatus(
            pod_name=f"payments-api-{i}",
            service="payments-api",
            ready=(i != 3),
            phase="CrashLoopBackOff" if i == 3 else "Running",
        )
        for i in range(6)
    ]
    sev, reason = assign_severity(
        slo_result=None,
        blast_radius=None,
        attribution_confirmed=True,
        pod_statuses=pods,
    )
    assert sev == Severity.SEV_2
    assert "payments-api-3" in reason


def test_settlement_service_internal_errors_stay_sev3_not_sev1() -> None:
    """Off-path settlement-service logging 500 internal errors -> SEV-3, NOT SEV-1."""
    topo = {
        "settlement-service": ServiceNode(
            id="settlement-service",
            name="Settlement Service",
            owning_team="TEAM-LEDGER",
            on_edge_path=False,
        )
    }
    br = compute_blast_radius(
        "settlement-service",
        topo,
        slo_result=None,
        requests=(),
    )
    assert br.severity == Severity.SEV_3
    assert "zero" in br.severity_reason.lower()


def test_case_n_two_slow_routes_is_sev2_and_edge_burn_is_sev1() -> None:
    """Case N: 2 slow routes only -> SEV-2; firing Tier 1 edge burn -> SEV-1."""
    sev_n, reason_n = assign_severity(
        slo_result=None,
        blast_radius=None,
        attribution_confirmed=True,
        slow_routes=("/v1/pay", "/v1/refund"),
    )
    assert sev_n == Severity.SEV_2
    assert "/v1/pay" in reason_n and "/v1/refund" in reason_n

    now = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    firing_slo = SLOResult(
        service="payments-api",
        numerator_success=29000,
        denominator_eligible=30000,
        raw_total=30000,
        sli_value=Decimal("0.9667"),
        error_budget_remaining=Decimal("0.5"),
        error_budget_consumed=Decimal("0.5"),
        excluded_counts={},
        counterfactual_sli={},
        tier_evaluations=(
            TierEvaluation(
                tier=1,
                name="critical_page",
                long_burn_rate=Decimal("33.3"),
                short_burn_rate=Decimal("33.3"),
                threshold=Decimal("14.4"),
                firing=True,
            ),
        ),
        coverage=Decimal("1.0"),
        low_traffic_triggered=False,
        evaluated_at=now,
        config_version=1,
    )
    sev_1, _ = assign_severity(
        firing_slo,
        BlastRadius(
            affected_services=("payments-api",),
            affected_routes=("/v1/pay",),
            affected_journeys=("checkout",),
            user_visible_errors=1000,
            internal_failed_attempts=1000,
            attempts_per_failed_request=Decimal("1"),
            load_amplification=Decimal("1"),
            severity=Severity.SEV_1,
            severity_reason="",
        ),
        attribution_confirmed=True,
        on_edge_path=True,
    )
    assert sev_1 == Severity.SEV_1
