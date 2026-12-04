"""Stage 2 (observe): honest edge SLI/SLO, exclusions, 30d budget, and R8 72h evaluator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.core.domain.models import (
    MetricSeries,
    RequestObservation,
    ServiceNode,
    SLOConfig,
    SLOResult,
)
from app.core.policies.burn_ladder import (
    BurnLadderOutcome,
    WindowSlice,
    evaluate_burn_ladder,
)
from app.core.policies.exclusions import (
    DEFAULT_EXCLUSION_SPECS,
    ExclusionOutcome,
    apply_exclusions,
    build_specs_from_config,
)


@dataclass(frozen=True, slots=True)
class CounterPoint:
    """Single 1-minute cumulative counter sample for R8 72h evaluation."""

    timestamp: datetime
    total_counter: int
    failed_counter: int
    p99_latency_ms: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Counter72hResult:
    """Reset-aware 72h counter evaluation with scrape-gap detection."""

    slices: tuple[WindowSlice, ...]
    resets_detected: int
    scrape_gaps: tuple[datetime, ...]
    no_data_gap_alert: bool
    coverage: Decimal


@dataclass(frozen=True, slots=True)
class ObserveStageOutput:
    """Complete Stage 2 Observe output for edge or off-path services."""

    service: str
    on_edge_path: bool
    edge_sli: Decimal | None
    raw_error_rate: Decimal | None
    eligible_error_rate: Decimal | None
    sli_unknown: bool
    low_traffic_triggered: bool
    slo_result: SLOResult | None
    exclusions: ExclusionOutcome | None
    burn_ladder: BurnLadderOutcome | None
    latency_p99_by_route: dict[str, Decimal]
    latency_sli: Decimal | None
    per_merchant_sli: dict[str, Decimal]
    no_data_gap_alert: bool
    resets_detected: int = 0


def _p99(values: Sequence[float]) -> Decimal:
    if not values:
        return Decimal("0")
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(0.99 * (len(ordered) - 1)))))
    return Decimal(str(round(ordered[idx], 3)))


def _dedup_customer_requests(
    eligible: Sequence[RequestObservation],
) -> tuple[int, int]:
    """Deduplicate by request_id before counting edge success/eligible (R1)."""
    if not eligible:
        return 0, 0
    by_req: dict[str, list[RequestObservation]] = {}
    for obs in eligible:
        by_req.setdefault(obs.request_id, []).append(obs)
    total = len(by_req)
    success = sum(
        1
        for group in by_req.values()
        if any(o.status_code < 500 and o.outcome == "success" for o in group)
    )
    return success, total


def evaluate_72h_counters(
    points: Sequence[CounterPoint],
    *,
    expected_interval_seconds: int = 60,
    expected_total_intervals: int = 4320,
) -> Counter72hResult:
    """Compute reset-aware deltas and detect scrape gaps across 1-minute counters (R8)."""
    if len(points) < 2:
        return Counter72hResult(
            slices=(),
            resets_detected=0,
            scrape_gaps=(),
            no_data_gap_alert=len(points) == 0,
            coverage=Decimal("0"),
        )

    ordered = sorted(points, key=lambda p: p.timestamp)
    slices: list[WindowSlice] = []
    resets = 0
    gaps: list[datetime] = []

    for prev, curr in zip(ordered, ordered[1:], strict=False):
        delta_sec = int((curr.timestamp - prev.timestamp).total_seconds())
        if delta_sec > expected_interval_seconds:
            gaps.append(prev.timestamp + timedelta(seconds=expected_interval_seconds))
            continue

        if curr.total_counter < prev.total_counter or curr.failed_counter < prev.failed_counter:
            resets += 1
            d_total = max(0, curr.total_counter)
            d_fail = max(0, curr.failed_counter)
        else:
            d_total = curr.total_counter - prev.total_counter
            d_fail = curr.failed_counter - prev.failed_counter

        slices.append(
            WindowSlice(
                start=prev.timestamp,
                end=curr.timestamp,
                eligible=d_total,
                failed=min(d_total, d_fail),
                p99_latency_ms=curr.p99_latency_ms,
            )
        )

    coverage = min(
        Decimal("1"),
        Decimal(len(slices)) / Decimal(max(1, expected_total_intervals)),
    )
    return Counter72hResult(
        slices=tuple(slices),
        resets_detected=resets,
        scrape_gaps=tuple(gaps),
        no_data_gap_alert=bool(gaps),
        coverage=coverage,
    )


def evaluate_from_requests(
    requests: Sequence[RequestObservation],
    slo_config: SLOConfig,
    *,
    on_edge_path: bool = True,
    now: datetime,
    assume_clean_prior_rps: int = 0,
    rolling_window_requests: int = 259_200_000,
) -> ObserveStageOutput:
    """Compute honest SLI, exclusions, counterfactuals, 4-tier ladder, and R8 SLIs."""
    svc = slo_config.service
    if not on_edge_path:
        return ObserveStageOutput(
            service=svc,
            on_edge_path=False,
            edge_sli=None,
            raw_error_rate=None,
            eligible_error_rate=None,
            sli_unknown=False,
            low_traffic_triggered=False,
            slo_result=None,
            exclusions=None,
            burn_ladder=None,
            latency_p99_by_route={},
            latency_sli=None,
            per_merchant_sli={},
            no_data_gap_alert=False,
        )

    specs = (
        build_specs_from_config(slo_config.exclusions)
        if slo_config.exclusions
        else DEFAULT_EXCLUSION_SPECS
    )
    excl = apply_exclusions(requests, specs)
    success, eligible_count = _dedup_customer_requests(excl.eligible)

    if eligible_count == 0:
        return ObserveStageOutput(
            service=svc,
            on_edge_path=True,
            edge_sli=None,
            raw_error_rate=None,
            eligible_error_rate=None,
            sli_unknown=True,
            low_traffic_triggered=True,
            slo_result=None,
            exclusions=excl,
            burn_ladder=None,
            latency_p99_by_route={},
            latency_sli=None,
            per_merchant_sli={},
            no_data_gap_alert=True,
        )

    raw_failed = sum(1 for r in requests if r.status_code >= 500 or r.outcome != "success")
    raw_error_rate = Decimal(raw_failed) / Decimal(len(requests))
    failed_eligible = eligible_count - success
    edge_sli = Decimal(success) / Decimal(eligible_count)
    eligible_error_rate = Decimal(failed_eligible) / Decimal(eligible_count)
    low_traffic = eligible_count < slo_config.low_traffic_min_requests

    # Bucket eligible observations into 1-minute slices for paired burn-rate evaluation
    by_min: dict[datetime, list[RequestObservation]] = {}
    for obs in excl.eligible:
        bucket = obs.timestamp.replace(second=0, microsecond=0)
        by_min.setdefault(bucket, []).append(obs)
    slices = [
        WindowSlice(
            start=b,
            end=b + timedelta(minutes=1),
            eligible=_dedup_customer_requests(items)[1],
            failed=(
                _dedup_customer_requests(items)[1] - _dedup_customer_requests(items)[0]
            ),
        )
        for b, items in sorted(by_min.items())
    ]

    ladder = evaluate_burn_ladder(
        slices,
        slo_config,
        now,
        assume_clean_prior_rps=assume_clean_prior_rps,
    )

    allowed_fraction = Decimal("1") - slo_config.objective
    budget_allowance = Decimal(rolling_window_requests) * allowed_fraction
    budget_consumed_frac = (
        Decimal(failed_eligible) / budget_allowance
        if budget_allowance > 0
        else Decimal("0")
    )
    budget_remaining_frac = max(Decimal("0"), Decimal("1") - budget_consumed_frac)

    # Route p99 latency & latency SLI
    lat_by_route: dict[str, list[float]] = {}
    merchants: dict[str, list[RequestObservation]] = {}
    within_latency = 0
    for obs in excl.eligible:
        lat_by_route.setdefault(obs.route, []).append(obs.latency_ms)
        if obs.latency_ms <= slo_config.latency_target_ms:
            within_latency += 1
        if obs.merchant_id:
            merchants.setdefault(obs.merchant_id, []).append(obs)

    latency_p99_by_route = {r: _p99(vals) for r, vals in lat_by_route.items()}
    latency_sli = Decimal(within_latency) / Decimal(len(excl.eligible))
    per_merchant_sli: dict[str, Decimal] = {}
    for mid, m_obs in merchants.items():
        m_succ, m_tot = _dedup_customer_requests(m_obs)
        if m_tot > 0:
            per_merchant_sli[mid] = Decimal(m_succ) / Decimal(m_tot)

    coverage = ladder.coverage_by_tier.get(1, Decimal("0"))
    slo_result = SLOResult(
        service=svc,
        numerator_success=success,
        denominator_eligible=eligible_count,
        raw_total=len(requests),
        sli_value=edge_sli,
        error_budget_remaining=budget_remaining_frac,
        error_budget_consumed=budget_consumed_frac,
        excluded_counts=excl.removed_counts_by_rule,
        counterfactual_sli=excl.counterfactual_sli,
        tier_evaluations=ladder.tier_evaluations,
        coverage=coverage,
        low_traffic_triggered=low_traffic,
        evaluated_at=now,
        config_version=slo_config.version,
    )

    return ObserveStageOutput(
        service=svc,
        on_edge_path=True,
        edge_sli=edge_sli,
        raw_error_rate=raw_error_rate,
        eligible_error_rate=eligible_error_rate,
        sli_unknown=False,
        low_traffic_triggered=low_traffic,
        slo_result=slo_result,
        exclusions=excl,
        burn_ladder=ladder,
        latency_p99_by_route=latency_p99_by_route,
        latency_sli=latency_sli,
        per_merchant_sli=per_merchant_sli,
        no_data_gap_alert=False,
    )


def evaluate_from_metrics(
    metrics: Sequence[MetricSeries],
    slo_config: SLOConfig,
    *,
    on_edge_path: bool = True,
    now: datetime,
) -> ObserveStageOutput:
    """Compute SLI and 4-tier burn ladder from MetricSeries counters (R1, R8)."""
    svc = slo_config.service
    if not on_edge_path:
        return evaluate_from_requests((), slo_config, on_edge_path=False, now=now)

    total_eligible = 0
    total_failed = 0
    by_ts: dict[datetime, list[int]] = {}
    for series in metrics:
        if series.service != svc:
            continue
        is_error = int(series.labels.get("http.response.status_code", "200")) >= 500
        for sample in series.samples:
            val = int(round(sample.value))
            bucket = sample.timestamp.replace(second=0, microsecond=0)
            entry = by_ts.setdefault(bucket, [0, 0])
            entry[0] += val
            total_eligible += val
            if is_error:
                entry[1] += val
                total_failed += val

    if total_eligible == 0:
        return evaluate_from_requests((), slo_config, on_edge_path=True, now=now)

    slices = [
        WindowSlice(
            start=ts,
            end=ts + timedelta(minutes=1),
            eligible=counts[0],
            failed=counts[1],
        )
        for ts, counts in sorted(by_ts.items())
    ]
    ladder = evaluate_burn_ladder(slices, slo_config, now)
    success = total_eligible - total_failed
    edge_sli = Decimal(success) / Decimal(total_eligible)
    err_rate = Decimal(total_failed) / Decimal(total_eligible)
    low_traffic = total_eligible < slo_config.low_traffic_min_requests

    slo_result = SLOResult(
        service=svc,
        numerator_success=success,
        denominator_eligible=total_eligible,
        raw_total=total_eligible,
        sli_value=edge_sli,
        error_budget_remaining=Decimal("1"),
        error_budget_consumed=Decimal("0"),
        excluded_counts={},
        counterfactual_sli={},
        tier_evaluations=ladder.tier_evaluations,
        coverage=ladder.coverage_by_tier.get(1, Decimal("0")),
        low_traffic_triggered=low_traffic,
        evaluated_at=now,
        config_version=slo_config.version,
    )
    return ObserveStageOutput(
        service=svc,
        on_edge_path=True,
        edge_sli=edge_sli,
        raw_error_rate=err_rate,
        eligible_error_rate=err_rate,
        sli_unknown=False,
        low_traffic_triggered=low_traffic,
        slo_result=slo_result,
        exclusions=None,
        burn_ladder=ladder,
        latency_p99_by_route={},
        latency_sli=None,
        per_merchant_sli={},
        no_data_gap_alert=False,
    )


def evaluate_observe_stage(
    requests: Sequence[RequestObservation],
    metrics: Sequence[MetricSeries],
    slo_config: SLOConfig,
    topology: Mapping[str, ServiceNode],
    clock_now: datetime,
    *,
    assume_clean_prior_rps: int = 0,
) -> ObserveStageOutput:
    """Unified Stage 2 Observe entrypoint choosing request or metric evaluation."""
    node = topology.get(slo_config.service)
    on_edge = node.on_edge_path if node is not None else True
    if requests:
        return evaluate_from_requests(
            requests,
            slo_config,
            on_edge_path=on_edge,
            now=clock_now,
            assume_clean_prior_rps=assume_clean_prior_rps,
        )
    return evaluate_from_metrics(metrics, slo_config, on_edge_path=on_edge, now=clock_now)
