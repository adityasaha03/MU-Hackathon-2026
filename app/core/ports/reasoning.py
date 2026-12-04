"""ReasoningPort for bounded AI / deterministic rules / fault replay (R2, R15, REQ-026)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from app.core.domain.models import Attribution, TrajectoryStep


@dataclass(frozen=True, slots=True)
class ReasoningProposal:
    """Validated reasoning output constrained by R16 guardrails."""

    attribution: Attribution | None
    needs_review: bool
    missing_evidence: tuple[str, ...]
    narrative: str
    trajectory_steps: tuple[TrajectoryStep, ...]
    degraded: bool = False


class ReasoningPort(Protocol):
    """Driven port for root-cause attribution and bounded agent reasoning."""

    async def step(
        self,
        context: dict[str, Any],
        allowed_tools: tuple[str, ...],
        remaining_budget: dict[str, int],
    ) -> ReasoningProposal: ...
