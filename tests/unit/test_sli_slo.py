"""Unit tests for R1 honest SLI/SLO, exclusions, counterfactuals, and Cases A-D."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.domain.enums import BudgetingStrategy
from app.core.domain.models import (
    MetricSample,
    MetricSeries,
    RequestObservation,
    ServiceNode,
    SLOConfig,
)
from app.core.policies.burn_ladder import DEFAULT_BURN_TIERS
from app.core.stages.observe import (
    evaluate_from_metrics,
    evaluate_from_requests,
    evaluate_observe_stage,
)


def _slo_config(objective: str = "0.999") -> SLOConfig:
    return SLOConfig(
        id="slo-payments",
        service="payments-api",
        objective=Decimal(objective),
        window_days=30,
        budgeting_strategy=BudgetingStrategy.OCCURRENCES,
        burn_tiers=DEFAULT_BURN_TIERS,
        exclusions=(),
        latency_target_ms=500,
        low_traffic_min_requests=100,
    )


def _obs(
    idx: int,
    *,
    ts: datetime,
    status: int = 200,
    canary: bool = False,
    mesh_rejected: bool = False,
    retry: bool = False,
    req_id: str | None = None,
) -> RequestObservation:
    return RequestObservation(
        observation_id=f"OBS-{idx:05d}",
        run_id="run-1",
        request_id=req_id or f"REQ-{idx:05d}",
        timestamp=ts,
        route="/v1/pay",
        service="payments-api",
        status_code=status,
        outcome="success" if status < 500 else "error",
        attempt_number=2 if retry else 1,
        is_canary=canary,
        mesh_rejected=mesh_rejected,
        is_retry_attempt=retry,
        latency_ms=45.0,
    )


def test_case_a_sli_and_30d_budget_consumption() -> None:
    """Case A: 4260/30000 = 14.2% error, ~1.64% of 30d budget (259,200 allowed)."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    reqs = [
        _obs(i, ts=t0 + timedelta(seconds=i % 300), status=503 if i < 4260 else 200)
        for i in range(30000)
    ]
    out = evaluate_from_requests(reqs, _slo_config("0.999"), now=t0 + timedelta(minutes=5))
    assert out.slo_result is not None
    assert out.eligible_error_rate == Decimal("0.142")
    assert out.slo_result.numerator_success == 25740
    assert out.slo_result.denominator_eligible == 30000
    assert round(out.slo_result.error_budget_consumed, 4) == Decimal("0.0164")


def test_case_b_canary_excluded_and_counterfactuals_computed() -> None:
    """Case B (Errata #1): 4242 canary + 18/25758 stable -> 0.07% eligible, raw 14.2%."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    reqs: list[RequestObservation] = []
    # 4242 failing canary requests
    for i in range(4242):
        reqs.append(_obs(i, ts=t0 + timedelta(seconds=i % 300), status=503, canary=True))
    # 18 failing stable + 25740 succeeding stable = 25758
    for i in range(4242, 30000):
        reqs.append(_obs(i, ts=t0 + timedelta(seconds=i % 300), status=503 if i < 4260 else 200))

    out = evaluate_from_requests(reqs, _slo_config("0.999"), now=t0 + timedelta(minutes=5))
    assert out.exclusions is not None
    assert out.slo_result is not None
    assert out.raw_error_rate == Decimal("0.142")
    assert out.exclusions.removed_counts_by_rule["exclude_canary_rollout"] == 4242
    assert out.exclusions.canary_error_rate == Decimal("1")
    assert out.eligible_error_rate is not None
    assert round(out.eligible_error_rate, 6) == Decimal("0.000699")
    # Counterfactual without canary exclusion drops SLI to 0.858
    assert out.exclusions.counterfactual_sli["exclude_canary_rollout"] == Decimal("0.858")


def test_case_c_mesh_rate_limiter_excluded_and_shed_rate_reported() -> None:
    """Case C: 9000 mesh_rejected (30% shed) excluded cleanly from eligible denominator."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    reqs = [
        _obs(
            i,
            ts=t0 + timedelta(seconds=i % 300),
            status=429 if i < 9000 else 200,
            mesh_rejected=(i < 9000),
        )
        for i in range(30000)
    ]
    out = evaluate_from_requests(reqs, _slo_config("0.999"), now=t0 + timedelta(minutes=5))
    assert out.exclusions is not None
    assert out.exclusions.shed_rate == Decimal("0.3")
    assert out.slo_result is not None
    assert out.slo_result.denominator_eligible == 21000
    assert out.edge_sli == Decimal("1")


def test_zero_denominator_and_off_path_and_metrics_path() -> None:
    """Zero denominator -> sli_unknown=True; off-path -> edge_sli=None; metrics path works."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    empty = evaluate_from_requests((), _slo_config(), now=t0)
    assert empty.sli_unknown is True
    assert empty.edge_sli is None

    topo = {
        "settlement-service": ServiceNode(
            id="settlement-service",
            name="Settlement",
            owning_team="TEAM-LEDGER",
            on_edge_path=False,
        )
    }
    off_path = evaluate_observe_stage(
        (),
        (),
        SLOConfig(
            id="slo-settle",
            service="settlement-service",
            objective=Decimal("0.999"),
            window_days=30,
            budgeting_strategy=BudgetingStrategy.OCCURRENCES,
            burn_tiers=DEFAULT_BURN_TIERS,
            exclusions=(),
        ),
        topo,
        t0,
    )
    assert off_path.on_edge_path is False
    assert off_path.edge_sli is None

    series = [
        MetricSeries(
            metric_name="http_requests_total",
            service="payments-api",
            labels={"http.response.status_code": "200"},
            raw_labels={"status_code": "200"},
            samples=(MetricSample(timestamp=t0, value=999.0),),
        ),
        MetricSeries(
            metric_name="http_requests_total",
            service="payments-api",
            labels={"http.response.status_code": "503"},
            raw_labels={"status_code": "503"},
            samples=(MetricSample(timestamp=t0, value=1.0),),
        ),
    ]
    from_metrics = evaluate_from_metrics(series, _slo_config(), now=t0 + timedelta(minutes=1))
    assert from_metrics.edge_sli == Decimal("0.999")
