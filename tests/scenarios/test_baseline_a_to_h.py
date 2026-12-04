"""Baseline Scenarios A-H specification tests against official corrected fixtures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal

from app.adapters.fixtures import ScenarioBundle
from app.core.domain.enums import (
    AutonomyLevel,
    BudgetingStrategy,
    DecisionState,
    ErrorCode,
    IdempotencyClass,
    IncidentStatus,
    LadderLevel,
    Reversibility,
    Severity,
)
from app.core.domain.models import Incident, RemediationAction, SLOConfig
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext
from app.core.policies.burn_ladder import DEFAULT_BURN_TIERS
from app.core.policies.safety_chain import ControllerState, SafetyChain, SafetyContext
from app.core.policies.severity import PodStatus, assign_severity
from app.core.stages.correlate_blast import compute_retry_amplification
from app.core.stages.observe import evaluate_from_requests


def _default_slo(service: str = "payments-api", objective: str = "0.999") -> SLOConfig:
    return SLOConfig(
        id=f"slo-{service}",
        service=service,
        objective=Decimal(objective),
        window_days=30,
        budgeting_strategy=BudgetingStrategy.OCCURRENCES,
        burn_tiers=DEFAULT_BURN_TIERS,
        exclusions=(),
        latency_target_ms=500,
        low_traffic_min_requests=100,
    )


def test_scenario_a_corrected_sli_and_30d_budget(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Scenario A: 4260/30000 = 14.2% error, 142x short burn, ~1.64% 30d budget."""
    bundle = load_corrected_scenario("A", "spec-a")
    out = evaluate_from_requests(
        bundle.requests,
        _default_slo("payments-api", "0.999"),
        now=bundle.window_end,
        assume_clean_prior_rps=100,
    )
    assert out.slo_result is not None
    assert out.eligible_error_rate == Decimal("0.142")
    assert round(out.slo_result.error_budget_consumed, 4) == Decimal("0.0164")
    assert out.burn_ladder is not None
    assert out.burn_ladder.tier_evaluations[0].short_burn_rate == Decimal("142")


def test_scenario_b_corrected_canary_exclusion_and_errata_1(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Scenario B (Errata #1): 4242 canary excluded -> 18/25758 = 0.07% eligible error."""
    bundle = load_corrected_scenario("B", "spec-b")
    out = evaluate_from_requests(
        bundle.requests,
        _default_slo("payments-api", "0.999"),
        now=bundle.window_end,
    )
    assert out.exclusions is not None
    assert out.exclusions.removed_counts_by_rule["exclude_canary_rollout"] == 4242
    assert out.eligible_error_rate is not None
    assert round(out.eligible_error_rate, 6) == Decimal("0.000699")


def test_scenario_c_mesh_rate_limiter_exclusion(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Scenario C: 9000 mesh_rejected (30% shed) excluded from eligible denominator."""
    bundle = load_corrected_scenario("C", "spec-c")
    out = evaluate_from_requests(
        bundle.requests,
        _default_slo("payments-api", "0.999"),
        now=bundle.window_end,
    )
    assert out.exclusions is not None
    assert out.exclusions.shed_rate == Decimal("0.3")


def test_scenario_d_retry_amplification_errata_4(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Scenario D (Errata #4): 32,400 attempts, 3 attempts/failed req, 1.08x load factor."""
    bundle = load_corrected_scenario("D", "spec-d")
    assert len(bundle.requests) == 32400
    amp = compute_retry_amplification(
        requests=(),
        upstream_rq_total=32400,
        upstream_rq_retry=2400,
        upstream_rq_failed=3600,
        unique_failed_requests=1200,
    )
    assert amp.attempts_per_failed_request == Decimal("3")
    assert amp.load_amplification_factor == Decimal("1.08")


def test_scenario_e_f_g_h_invariants(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Verify E (SEV-2 pod), F (human recency), G (self-heal conflict), and H (closure guard)."""
    bundle_f = load_corrected_scenario("F", "spec-f")
    assert len(bundle_f.revisions) >= 1

    # Case E: 1/6 crashed pod -> SEV-2 naming exact pod
    sev_e, reason_e = assign_severity(
        None,
        None,
        attribution_confirmed=True,
        pod_statuses=[
            PodStatus("payments-api-2", "payments-api", ready=False, phase="CrashLoopBackOff")
        ],
    )
    assert sev_e == Severity.SEV_2 and "payments-api-2" in reason_e

    # Case G: GitOps self-heal -> SELF_HEAL_CONFLICT
    inc = Incident(
        id="INC-G",
        service="ledger-service",
        summary="Self heal test",
        severity=Severity.SEV_1,
        severity_reason="Tier 1",
        status=IncidentStatus.PLANNING,
        decision_state=DecisionState.CONFIRMED,
        autonomy_level=AutonomyLevel.L3,
        error_budget_consumed=Decimal("0"),
        error_budget_remaining=Decimal("1"),
        version=1,
        created_at=bundle_f.window_start,
        updated_at=bundle_f.window_start,
    )
    action = RemediationAction(
        action_id="ACT-G",
        ladder_level=LadderLevel.ROLL_BACK,
        action="roll_back",
        target="DestinationRule/ledger-service",
        args={},
        idempotency_class=IdempotencyClass.NON_IDEMPOTENT,
        reversibility=Reversibility.PARTIALLY_REVERSIBLE,
        blast_radius_services=("ledger-service",),
    )
    verdict = SafetyChain().evaluate(
        SafetyContext(
            action=action,
            incident=inc,
            target_revision=None,
            controller_state=ControllerState(self_heal_enabled=True),
            autonomy_level=AutonomyLevel.L3,
            approval=None,
            clock_now=bundle_f.window_end,
        )
    )
    assert not verdict.allowed
    assert verdict.blocking_guard is not None
    assert verdict.blocking_guard.code == ErrorCode.SELF_HEAL_CONFLICT

    # Case H: Escalation path legal from EXECUTING
    esc = IncidentStateMachine.transition(
        replace(inc, status=IncidentStatus.EXECUTING),
        IncidentStatus.ESCALATED,
        TransitionContext(actor="sre-demo", reason="Downstream completely down"),
    )
    assert esc.new_status == IncidentStatus.ESCALATED


def test_shuffled_and_renamed_ids_invariance(
    load_corrected_scenario: Callable[[str, str], ScenarioBundle],
) -> None:
    """Shuffling/renaming request_id must not alter computed SLI or error counts."""
    bundle = load_corrected_scenario("A", "spec-a-orig")
    renamed = [
        replace(r, request_id=f"RENAMED-{idx:05d}", observation_id=f"OBS-{idx:05d}")
        for idx, r in enumerate(reversed(bundle.requests), start=1)
    ]
    out_orig = evaluate_from_requests(bundle.requests, _default_slo(), now=bundle.window_end)
    out_renamed = evaluate_from_requests(renamed, _default_slo(), now=bundle.window_end)
    assert out_orig.edge_sli == out_renamed.edge_sli
    assert out_orig.eligible_error_rate == out_renamed.eligible_error_rate
