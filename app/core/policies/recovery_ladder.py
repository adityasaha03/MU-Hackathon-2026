"""Ordered R4 recovery ladder policy (least-to-most invasive, zero external imports)."""

from __future__ import annotations

from app.core.domain.enums import IdempotencyClass, LadderLevel, Reversibility

LADDER_ORDER: tuple[LadderLevel, ...] = (
    LadderLevel.RETRY_WITH_BACKOFF,
    LadderLevel.REFRESH,
    LadderLevel.CIRCUIT_BREAK,
    LadderLevel.FALL_BACK,
    LadderLevel.ROLL_BACK,
    LadderLevel.QUARANTINE,
    LadderLevel.ESCALATE,
)

LADDER_RANK: dict[LadderLevel, int] = {level: idx for idx, level in enumerate(LADDER_ORDER)}

DEFAULT_CLASSIFICATION: dict[LadderLevel, tuple[IdempotencyClass, Reversibility]] = {
    LadderLevel.RETRY_WITH_BACKOFF: (IdempotencyClass.IDEMPOTENT, Reversibility.REVERSIBLE),
    LadderLevel.REFRESH: (IdempotencyClass.IDEMPOTENT, Reversibility.REVERSIBLE),
    LadderLevel.CIRCUIT_BREAK: (IdempotencyClass.IDEMPOTENT, Reversibility.REVERSIBLE),
    LadderLevel.FALL_BACK: (IdempotencyClass.IDEMPOTENT, Reversibility.REVERSIBLE),
    LadderLevel.ROLL_BACK: (IdempotencyClass.NON_IDEMPOTENT, Reversibility.PARTIALLY_REVERSIBLE),
    LadderLevel.QUARANTINE: (IdempotencyClass.NON_IDEMPOTENT, Reversibility.PARTIALLY_REVERSIBLE),
    LadderLevel.ESCALATE: (IdempotencyClass.IDEMPOTENT, Reversibility.REVERSIBLE),
}


def sort_ladder_levels(levels: list[LadderLevel] | tuple[LadderLevel, ...]) -> list[LadderLevel]:
    """Return ladder levels ordered strictly least-to-most invasive."""
    return sorted(levels, key=lambda lvl: LADDER_RANK[lvl])


def classify_ladder_level(level: LadderLevel) -> tuple[IdempotencyClass, Reversibility]:
    """Return default (idempotency_class, reversibility) for a ladder level."""
    return DEFAULT_CLASSIFICATION[level]
