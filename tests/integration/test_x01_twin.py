"""X01 integration tests for E01 SimPy Digital Twin and Q-011 parameter-synthesis gating."""

from __future__ import annotations

from app.core.domain.enums import IncidentStatus
from extensions.twin import TwinParams, evaluate_ai_parameter_synthesis, simulate_plan


def test_x01_simpy_twin_baseline_vs_candidate_pass_and_risk() -> None:
    """SimPy Twin flags simulated=True, PASS on safe pool increase, RISK on starvation."""
    degraded_baseline = TwinParams(
        arrival_rps=100.0, max_connections=5, max_pending_requests=10, service_time_ms=80.0
    )
    safe_candidate = TwinParams(
        arrival_rps=100.0, max_connections=200, max_pending_requests=1024, service_time_ms=80.0
    )
    report_pass = simulate_plan(degraded_baseline, safe_candidate, seed=42, duration_sec=5.0)
    assert report_pass.simulated is True
    assert report_pass.risk_result == "PASS"
    assert report_pass.candidate_metrics.error_rate < report_pass.baseline_metrics.error_rate

    risky_candidate = TwinParams(
        arrival_rps=100.0, max_connections=2, max_pending_requests=4, service_time_ms=80.0
    )
    report_risk = simulate_plan(safe_candidate, risky_candidate, seed=42, duration_sec=5.0)
    assert report_risk.simulated is True
    assert report_risk.risk_result == "RISK"


def test_q011_bounded_ai_parameter_synthesis_gating() -> None:
    """Q-011: disabled by default; PASS -> AWAITING_APPROVAL; RISK/unknown -> ESCALATED."""
    baseline = TwinParams(arrival_rps=100.0, max_connections=5, max_pending_requests=10)

    # Disabled by default -> NEEDS_REVIEW
    disabled = evaluate_ai_parameter_synthesis(
        twin_enabled=True,
        ai_parameter_synthesis=False,
        proposed_knob="maxConnections",
        proposed_value=200,
        baseline=baseline,
    )
    assert disabled.allowed is False
    assert disabled.next_status == IncidentStatus.NEEDS_REVIEW

    # Enabled + PASS -> AWAITING_APPROVAL (mandatory human approval even at L3)
    passed = evaluate_ai_parameter_synthesis(
        twin_enabled=True,
        ai_parameter_synthesis=True,
        proposed_knob="maxConnections",
        proposed_value=200,
        baseline=baseline,
    )
    assert passed.allowed is True
    assert passed.requires_human_approval is True
    assert passed.next_status == IncidentStatus.AWAITING_APPROVAL

    # Unknown knob -> ESCALATED
    unknown = evaluate_ai_parameter_synthesis(
        twin_enabled=True,
        ai_parameter_synthesis=True,
        proposed_knob="arbitrary_shell_cmd",
        proposed_value=1,
        baseline=baseline,
    )
    assert unknown.allowed is False
    assert unknown.next_status == IncidentStatus.ESCALATED
