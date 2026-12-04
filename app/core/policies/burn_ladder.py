"""4-tier paired-window burn-rate ladder & OpenSLO/Prometheus YAML export (R1, R8)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.core.domain.enums import BudgetingStrategy, Severity
from app.core.domain.models import BurnTierConfig, SLOConfig, TierEvaluation

DEFAULT_BURN_TIERS: tuple[BurnTierConfig, ...] = (
    BurnTierConfig(
        tier=1,
        name="critical_page",
        long_window_minutes=60,
        short_window_minutes=5,
        burn_rate_threshold=Decimal("14.4"),
        severity_hint=Severity.SEV_1,
    ),
    BurnTierConfig(
        tier=2,
        name="high_page",
        long_window_minutes=360,
        short_window_minutes=30,
        burn_rate_threshold=Decimal("6"),
        severity_hint=Severity.SEV_1,
    ),
    BurnTierConfig(
        tier=3,
        name="slow_burn_ticket",
        long_window_minutes=1440,
        short_window_minutes=120,
        burn_rate_threshold=Decimal("3"),
        severity_hint=Severity.SEV_2,
    ),
    BurnTierConfig(
        tier=4,
        name="exhaustion_warning",
        long_window_minutes=4320,
        short_window_minutes=360,
        burn_rate_threshold=Decimal("1"),
        severity_hint=Severity.SEV_3,
    ),
)


@dataclass(frozen=True, slots=True)
class WindowSlice:
    """Single time-bucketed slice of eligible and failed counts."""

    start: datetime
    end: datetime
    eligible: int
    failed: int
    p99_latency_ms: Decimal | None = None


@dataclass(frozen=True, slots=True)
class BurnLadderOutcome:
    """Result of evaluating all 4 paired-window burn-rate tiers."""

    tier_evaluations: tuple[TierEvaluation, ...]
    coverage_by_tier: dict[int, Decimal]
    assumption_labels: tuple[str, ...]
    any_firing: bool


def compute_burn_rate(
    failed: int,
    eligible: int,
    objective: Decimal,
) -> Decimal | None:
    """Compute exact burn rate = (failed / eligible) / (1 - objective); None if 0 denominator."""
    if eligible <= 0:
        return None
    allowed_fraction = Decimal("1") - objective
    if allowed_fraction <= Decimal("0"):
        return None
    error_fraction = Decimal(failed) / Decimal(eligible)
    return error_fraction / allowed_fraction


def _window_burn(
    slices: Sequence[WindowSlice],
    window_start: datetime,
    window_end: datetime,
    objective: Decimal,
    strategy: BudgetingStrategy,
    *,
    assume_clean_prior_requests: int = 0,
) -> tuple[Decimal, Decimal]:
    """Return (burn_rate, coverage_ratio) over [window_start, window_end]."""
    in_window = [s for s in slices if s.end > window_start and s.start < window_end]
    total_minutes = max(Decimal("1"), Decimal((window_end - window_start).total_seconds() / 60))
    observed_minutes = sum(
        (Decimal((s.end - s.start).total_seconds() / 60) for s in in_window),
        start=Decimal("0"),
    )
    coverage = min(Decimal("1"), observed_minutes / total_minutes)

    if not in_window:
        return Decimal("0"), Decimal("0")

    if strategy == BudgetingStrategy.TIMESLICES:
        allowed_fraction = Decimal("1") - objective
        bad_slices = sum(
            1
            for s in in_window
            if s.eligible > 0 and (Decimal(s.failed) / Decimal(s.eligible)) > allowed_fraction
        )
        slice_error = Decimal(bad_slices) / Decimal(len(in_window))
        burn = slice_error / allowed_fraction if allowed_fraction > 0 else Decimal("0")
        return burn, coverage

    elig = sum(s.eligible for s in in_window) + assume_clean_prior_requests
    fail = sum(s.failed for s in in_window)
    burn_opt = compute_burn_rate(fail, elig, objective)
    return (burn_opt if burn_opt is not None else Decimal("0")), coverage


def evaluate_burn_ladder(
    slices: Sequence[WindowSlice],
    slo_config: SLOConfig,
    now: datetime,
    *,
    assume_clean_prior_rps: int = 0,
) -> BurnLadderOutcome:
    """Evaluate all 4 paired-window tiers requiring both long & short windows to fire."""
    tiers = slo_config.burn_tiers or DEFAULT_BURN_TIERS
    evaluations: list[TierEvaluation] = []
    coverage_by_tier: dict[int, Decimal] = {}
    assumptions: list[str] = []

    for tier in tiers:
        long_start = now - timedelta(minutes=tier.long_window_minutes)
        short_start = now - timedelta(minutes=tier.short_window_minutes)

        # Optional Errata #5 5-minute fixture 1h assumption (55 clean prior minutes)
        prior_reqs = 0
        if assume_clean_prior_rps > 0 and tier.long_window_minutes == 60:
            observed_mins = sum(
                (s.end - s.start).total_seconds() / 60.0
                for s in slices
                if s.end > long_start and s.start < now
            )
            missing_mins = max(0.0, 60.0 - observed_mins)
            if missing_mins > 0:
                prior_reqs = round(missing_mins * 60.0 * assume_clean_prior_rps)
                assumptions.append(
                    f"Tier {tier.tier} (1h): assumed {missing_mins:.0f}m clean prior "
                    f"at {assume_clean_prior_rps} req/s (+{prior_reqs:,} requests)"
                )

        long_burn, long_cov = _window_burn(
            slices,
            long_start,
            now,
            slo_config.objective,
            slo_config.budgeting_strategy,
            assume_clean_prior_requests=prior_reqs,
        )
        short_burn, _ = _window_burn(
            slices,
            short_start,
            now,
            slo_config.objective,
            slo_config.budgeting_strategy,
        )
        firing = long_burn >= tier.burn_rate_threshold and short_burn >= tier.burn_rate_threshold
        evaluations.append(
            TierEvaluation(
                tier=tier.tier,
                name=tier.name,
                long_burn_rate=long_burn,
                short_burn_rate=short_burn,
                threshold=tier.burn_rate_threshold,
                firing=firing,
            )
        )
        coverage_by_tier[tier.tier] = long_cov

    return BurnLadderOutcome(
        tier_evaluations=tuple(evaluations),
        coverage_by_tier=coverage_by_tier,
        assumption_labels=tuple(assumptions),
        any_firing=any(e.firing for e in evaluations),
    )


def export_openslo_yaml(slo_config: SLOConfig) -> str:
    """Export SLOConfig as a validated OpenSLO v1 YAML document."""
    pct = (slo_config.objective * Decimal("100")).normalize()
    method = (
        "Occurrences"
        if slo_config.budgeting_strategy == BudgetingStrategy.OCCURRENCES
        else "Timeslices"
    )
    return (
        "apiVersion: openslo/v1\n"
        "kind: SLO\n"
        "metadata:\n"
        f"  name: {slo_config.service}-availability\n"
        "spec:\n"
        f"  service: {slo_config.service}\n"
        f"  budgetingMethod: {method}\n"
        "  objectives:\n"
        "    - displayName: Edge Availability\n"
        f"      target: {slo_config.objective}\n"
        f"      targetPercent: {pct}\n"
        "  timeWindow:\n"
        f"    - duration: {slo_config.window_days}d\n"
        "      isRolling: true\n"
    )


def export_prometheus_rules_yaml(slo_config: SLOConfig) -> str:
    """Export 4-tier multi-window burn-rate Prometheus alerting rules YAML."""
    tiers = slo_config.burn_tiers or DEFAULT_BURN_TIERS
    allowed = Decimal("1") - slo_config.objective
    lines = [
        "groups:",
        f"  - name: {slo_config.service}_slo_burn_rates",
        "    rules:",
    ]
    for t in tiers:
        lines.extend(
            [
                f"      - alert: {slo_config.service}_slo_tier_{t.tier}_{t.name}",
                (
                    f"        expr: (sli:error_ratio:rate{t.long_window_minutes}m"
                    f'{{service="{slo_config.service}"}} / {allowed} >= {t.burn_rate_threshold}) '
                    f"and (sli:error_ratio:rate{t.short_window_minutes}m"
                    f'{{service="{slo_config.service}"}} / {allowed} >= {t.burn_rate_threshold})'
                ),
                "        labels:",
                f"          severity: {t.severity_hint.value}",
                f"          service: {slo_config.service}",
            ]
        )
    return "\n".join(lines) + "\n"
