"""Strategy + Specification SLI exclusion rules with counterfactuals (R1, §19)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.core.domain.models import ExclusionRule, RequestObservation


class ExclusionSpec(Protocol):
    """Specification interface for a configurable SLI exclusion rule."""

    @property
    def rule_id(self) -> str: ...

    @property
    def description(self) -> str: ...

    def matches(self, obs: RequestObservation) -> bool: ...


@dataclass(frozen=True, slots=True)
class ConfiguredExclusionSpec:
    """Evaluates a config-driven ExclusionRule against a RequestObservation."""

    rule_id: str
    description: str
    field: str
    operator: str
    value: str | bool

    def matches(self, obs: RequestObservation) -> bool:
        """Return True if the observation satisfies this exclusion specification."""
        if self.field == "rollout" and self.value == "canary":
            return obs.is_canary
        if self.field == "is_canary":
            return obs.is_canary is bool(self.value)
        if self.field == "mesh_rejected":
            return obs.mesh_rejected is bool(self.value)
        if self.field == "response_flags" and self.operator == "contains":
            return str(self.value) in obs.response_flags or (
                str(self.value) == "RL" and obs.mesh_rejected
            )
        if self.field == "is_retry_attempt":
            is_retry = obs.is_retry_attempt or obs.attempt_number > 1
            return is_retry is bool(self.value)
        return False


@dataclass(frozen=True, slots=True)
class ExclusionOutcome:
    """Honest exclusion breakdown, overlap matrix, counterfactuals, and canary/shed health."""

    eligible: tuple[RequestObservation, ...]
    raw_total: int
    removed_ids_by_rule: dict[str, tuple[str, ...]]
    removed_counts_by_rule: dict[str, int]
    overlap_matrix: dict[str, int]
    counterfactual_sli: dict[str, Decimal]
    canary_error_rate: Decimal | None
    shed_rate: Decimal
    explanations: tuple[str, ...]


def _is_success(obs: RequestObservation) -> bool:
    return obs.status_code < 500 and obs.outcome == "success"


def _compute_sli(observations: Sequence[RequestObservation]) -> Decimal | None:
    if not observations:
        return None
    success = sum(1 for o in observations if _is_success(o))
    return Decimal(success) / Decimal(len(observations))


def build_specs_from_config(rules: Sequence[ExclusionRule]) -> list[ConfiguredExclusionSpec]:
    """Convert enabled ExclusionRule configs into ExclusionSpec objects."""
    return [
        ConfiguredExclusionSpec(
            rule_id=r.id,
            description=r.description,
            field=r.field,
            operator=r.operator,
            value=r.value,
        )
        for r in rules
        if r.enabled
    ]


DEFAULT_EXCLUSION_SPECS: tuple[ConfiguredExclusionSpec, ...] = (
    ConfiguredExclusionSpec(
        rule_id="exclude_canary_rollout",
        description="rollout = canary",
        field="is_canary",
        operator="eq",
        value=True,
    ),
    ConfiguredExclusionSpec(
        rule_id="exclude_local_rate_limiter",
        description="mesh local rate-limiter rejection",
        field="mesh_rejected",
        operator="eq",
        value=True,
    ),
    ConfiguredExclusionSpec(
        rule_id="exclude_retried_attempts",
        description="internal retried failed attempt",
        field="is_retry_attempt",
        operator="eq",
        value=True,
    ),
)


def apply_exclusions(
    observations: Sequence[RequestObservation],
    specs: Sequence[ExclusionSpec] = DEFAULT_EXCLUSION_SPECS,
) -> ExclusionOutcome:
    """Apply exclusion rules, compute pairwise overlaps, counterfactual SLIs, and canary/shed."""
    matched_by_rule: dict[str, set[int]] = {s.rule_id: set() for s in specs}
    removed_ids_by_rule: dict[str, list[str]] = {s.rule_id: [] for s in specs}
    any_excluded: set[int] = set()

    for idx, obs in enumerate(observations):
        for spec in specs:
            if spec.matches(obs):
                matched_by_rule[spec.rule_id].add(idx)
                removed_ids_by_rule[spec.rule_id].append(obs.observation_id)
                any_excluded.add(idx)

    eligible = tuple(obs for idx, obs in enumerate(observations) if idx not in any_excluded)

    # Pairwise overlap counts
    overlap_matrix: dict[str, int] = {}
    spec_ids = [s.rule_id for s in specs]
    for i, a in enumerate(spec_ids):
        for b in spec_ids[i + 1 :]:
            overlap = len(matched_by_rule[a] & matched_by_rule[b])
            if overlap > 0:
                overlap_matrix[f"{a}&{b}"] = overlap

    # Counterfactual SLI if each single rule were disabled
    counterfactual_sli: dict[str, Decimal] = {}
    for spec in specs:
        other_excluded = set()
        for other_id, idxs in matched_by_rule.items():
            if other_id != spec.rule_id:
                other_excluded |= idxs
        cf_obs = [obs for idx, obs in enumerate(observations) if idx not in other_excluded]
        cf_val = _compute_sli(cf_obs)
        if cf_val is not None:
            counterfactual_sli[spec.rule_id] = cf_val

    # Separate canary health and mesh shed rate (Errata #9)
    canary_obs = [o for o in observations if o.is_canary]
    canary_error_rate: Decimal | None = None
    if canary_obs:
        canary_failed = sum(1 for o in canary_obs if not _is_success(o))
        canary_error_rate = Decimal(canary_failed) / Decimal(len(canary_obs))

    raw_total = len(observations)
    shed_count = sum(1 for o in observations if o.mesh_rejected or "RL" in o.response_flags)
    shed_rate = Decimal(shed_count) / Decimal(raw_total) if raw_total > 0 else Decimal("0")

    explanations = tuple(
        f"removed {len(removed_ids_by_rule[s.rule_id]):,} requests: {s.description}"
        for s in specs
        if removed_ids_by_rule[s.rule_id]
    )

    return ExclusionOutcome(
        eligible=eligible,
        raw_total=raw_total,
        removed_ids_by_rule={k: tuple(v) for k, v in removed_ids_by_rule.items()},
        removed_counts_by_rule={k: len(v) for k, v in removed_ids_by_rule.items()},
        overlap_matrix=overlap_matrix,
        counterfactual_sli=counterfactual_sli,
        canary_error_rate=canary_error_rate,
        shed_rate=shed_rate,
        explanations=explanations,
    )
