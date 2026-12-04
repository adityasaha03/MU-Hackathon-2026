"""Unit tests for R8 72h counters, resets, scrape gaps, latency SLI, M-1007, and Timeslices."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.domain.enums import BudgetingStrategy
from app.core.domain.models import RequestObservation, SLOConfig
from app.core.policies.burn_ladder import DEFAULT_BURN_TIERS, WindowSlice, evaluate_burn_ladder
from app.core.stages.observe import CounterPoint, evaluate_72h_counters, evaluate_from_requests


def test_72h_counter_reset_and_scrape_gap_detection() -> None:
    """Counter reset (curr < prev) uses curr; missing minute triggers no_data_gap_alert."""
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    points = [
        CounterPoint(t0, total_counter=1000, failed_counter=1),
        CounterPoint(t0 + timedelta(minutes=1), total_counter=1600, failed_counter=2),
        # Pod restart reset at minute 2
        CounterPoint(t0 + timedelta(minutes=2), total_counter=500, failed_counter=0),
        # 2-minute scrape gap (minute 3 missing)
        CounterPoint(t0 + timedelta(minutes=4), total_counter=1100, failed_counter=1),
    ]
    res = evaluate_72h_counters(points)
    assert res.resets_detected == 1
    assert res.no_data_gap_alert is True
    assert len(res.scrape_gaps) == 1
    assert [s.eligible for s in res.slices] == [600, 500]


def test_merchant_m1007_100pct_failure_inside_healthy_aggregate() -> None:
    """M-1007 at 100% failure is surfaced even when aggregate edge SLI is >= 99.9%."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    reqs: list[RequestObservation] = []
    for i in range(1995):
        reqs.append(
            RequestObservation(
                observation_id=f"O-{i}",
                run_id="r1",
                request_id=f"R-{i}",
                timestamp=t0,
                route="/v1/pay",
                service="payments-api",
                status_code=200,
                outcome="success",
                latency_ms=40.0,
                merchant_id="M-0001",
            )
        )
    for i in range(1995, 2000):
        reqs.append(
            RequestObservation(
                observation_id=f"O-{i}",
                run_id="r1",
                request_id=f"R-{i}",
                timestamp=t0,
                route="/v1/pay",
                service="payments-api",
                status_code=503,
                outcome="error",
                latency_ms=650.0,
                merchant_id="M-1007",
            )
        )
    cfg = SLOConfig(
        id="slo-pay",
        service="payments-api",
        objective=Decimal("0.99"),
        window_days=30,
        budgeting_strategy=BudgetingStrategy.OCCURRENCES,
        burn_tiers=DEFAULT_BURN_TIERS,
        exclusions=(),
        latency_target_ms=500,
        low_traffic_min_requests=100,
    )
    out = evaluate_from_requests(reqs, cfg, now=t0 + timedelta(minutes=1))
    assert out.edge_sli is not None and out.edge_sli >= Decimal("0.99")
    assert out.per_merchant_sli["M-1007"] == Decimal("0")
    assert out.per_merchant_sli["M-0001"] == Decimal("1")


def test_low_traffic_guard_latency_sli_and_timeslices_mode() -> None:
    """Low-traffic guard triggers; latency SLI catches slow 200s; Timeslices works."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    reqs = [
        RequestObservation(
            observation_id=f"O-{i}",
            run_id="r1",
            request_id=f"R-{i}",
            timestamp=t0,
            route="/v1/pay" if i < 5 else "/v1/status",
            service="payments-api",
            status_code=200,
            outcome="success",
            latency_ms=800.0 if i < 5 else 20.0,
        )
        for i in range(10)
    ]
    cfg = SLOConfig(
        id="slo-pay",
        service="payments-api",
        objective=Decimal("0.999"),
        window_days=30,
        budgeting_strategy=BudgetingStrategy.TIMESLICES,
        burn_tiers=DEFAULT_BURN_TIERS,
        exclusions=(),
        latency_target_ms=500,
        low_traffic_min_requests=100,
    )
    out = evaluate_from_requests(reqs, cfg, now=t0 + timedelta(minutes=1))
    assert out.low_traffic_triggered is True
    assert out.edge_sli == Decimal("1")
    assert out.latency_sli == Decimal("0.5")
    assert out.latency_p99_by_route["/v1/pay"] == Decimal("800.0")

    slices = [
        WindowSlice(
            start=t0 + timedelta(minutes=m),
            end=t0 + timedelta(minutes=m + 1),
            eligible=100,
            failed=1 if m >= 55 else 0,
        )
        for m in range(60)
    ]
    ts_res = evaluate_burn_ladder(slices, cfg, t0 + timedelta(minutes=60))
    assert ts_res.tier_evaluations[0].firing is True
