"""Unit tests for 4-tier paired burn-rate ladder, recomputation, and OpenSLO/Prom export."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import yaml
from app.core.domain.enums import BudgetingStrategy
from app.core.domain.models import SLOConfig
from app.core.policies.burn_ladder import (
    DEFAULT_BURN_TIERS,
    WindowSlice,
    evaluate_burn_ladder,
    export_openslo_yaml,
    export_prometheus_rules_yaml,
)


def _cfg(objective: str = "0.999") -> SLOConfig:
    return SLOConfig(
        id="slo-pay",
        service="payments-api",
        objective=Decimal(objective),
        window_days=30,
        budgeting_strategy=BudgetingStrategy.OCCURRENCES,
        burn_tiers=DEFAULT_BURN_TIERS,
        exclusions=(),
    )


def test_paired_windows_and_errata_5_11_8x_and_config_recomputation() -> None:
    """5m fixture (4260/30000) yields 142x short, ~11.8x 1h; 99.9% -> 99% drops 142x -> 14.2x."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    slices = [
        WindowSlice(
            start=t0 + timedelta(minutes=m),
            end=t0 + timedelta(minutes=m + 1),
            eligible=6000,
            failed=852,
        )
        for m in range(5)
    ]
    now = t0 + timedelta(minutes=5)
    out_999 = evaluate_burn_ladder(slices, _cfg("0.999"), now, assume_clean_prior_rps=100)
    t1 = out_999.tier_evaluations[0]
    assert t1.short_burn_rate == Decimal("142")
    assert round(t1.long_burn_rate, 1) == Decimal("11.8")
    # Paired window requires BOTH >= 14.4x -> 11.8x < 14.4x so Tier 1 does not fire under 55m clean
    assert t1.firing is False
    assert any("55m clean prior" in lbl for lbl in out_999.assumption_labels)

    # Recompute with 99% objective without re-ingesting
    out_99 = evaluate_burn_ladder(slices, _cfg("0.99"), now, assume_clean_prior_rps=100)
    assert out_99.tier_evaluations[0].short_burn_rate == Decimal("14.2")


def test_openslo_and_prometheus_rules_export_valid_yaml() -> None:
    """Exported OpenSLO and Prometheus alerting rules parse cleanly and reflect config."""
    cfg = _cfg("0.99")
    openslo = yaml.safe_load(export_openslo_yaml(cfg))
    assert openslo["kind"] == "SLO"
    assert openslo["spec"]["objectives"][0]["target"] == 0.99

    prom = yaml.safe_load(export_prometheus_rules_yaml(cfg))
    assert len(prom["groups"][0]["rules"]) == 4
    assert "/ 0.01 >=" in prom["groups"][0]["rules"][0]["expr"]
