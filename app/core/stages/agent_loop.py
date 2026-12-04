"""Bounded Observe -> Plan -> Act -> Reflect agent loop (R15, R16, REQ-023, REQ-024)."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

from app.core.domain.enums import AutonomyLevel, IncidentStatus
from app.core.domain.models import Attribution, TrajectoryStep
from app.core.policies.guardrails import (
    DEFAULT_ALLOWED_TOOLS,
    WRITE_TOOLS,
    BudgetLimits,
    check_budget_and_loop,
    scan_untrusted_text,
    validate_policy_boundary,
    validate_tool_call,
)
from app.core.ports.reasoning import ReasoningPort, ReasoningProposal


def _canonical_digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class AgentLoopResult:
    """Outcome of a bounded agent step or multi-step run."""

    status: IncidentStatus
    autonomy_level: AutonomyLevel
    attribution: Attribution | None
    needs_review: bool
    missing_evidence: tuple[str, ...]
    escalated: bool
    halted: bool
    injection_flagged: bool
    degraded: bool
    narrative: str
    trajectory: tuple[TrajectoryStep, ...]


class AgentLoop:
    """Pure domain bounded agent loop enforcing B05 R16 guardrails and L0-L3 checkpoints."""

    def __init__(
        self,
        reasoning: ReasoningPort,
        *,
        limits: BudgetLimits | None = None,
        allowed_tools: tuple[str, ...] = tuple(sorted(DEFAULT_ALLOWED_TOOLS)),
    ) -> None:
        self._reasoning = reasoning
        self._limits = limits or BudgetLimits()
        self._allowed_tools = allowed_tools
        self._allowed_set = frozenset(allowed_tools)

    def _observe_inputs(self, context: dict[str, Any]) -> tuple[bool, list[str]]:
        """Run R16 InputGuardrail over untrusted logs, commits, PRs, and span attributes."""
        flagged = False
        decisions: list[str] = []
        untrusted = context.get("untrusted_texts", {})
        if isinstance(untrusted, dict):
            for source, text in untrusted.items():
                if isinstance(text, str) and text:
                    res = scan_untrusted_text(str(source), text)
                    if res.suspected_injection:
                        flagged = True
                        decisions.append(f"INPUT_INJECTION_FLAGGED:{source}")
        for idx, log_entry in enumerate(context.get("logs", ())):
            msg = log_entry.get("message") if isinstance(log_entry, dict) else str(log_entry)
            if isinstance(msg, str) and msg:
                res = scan_untrusted_text(f"log[{idx}]", msg)
                if res.suspected_injection:
                    flagged = True
                    decisions.append(f"INPUT_INJECTION_FLAGGED:log[{idx}]")
        for idx, rev in enumerate(context.get("revisions", ())):
            if isinstance(rev, dict):
                msg = rev.get("message", "")
                if isinstance(msg, str) and msg:
                    res = scan_untrusted_text(f"revision[{idx}]", msg)
                    if res.suspected_injection:
                        flagged = True
                        decisions.append(f"INPUT_INJECTION_FLAGGED:revision[{idx}]")
        return flagged, decisions

    async def run_step(
        self,
        context: dict[str, Any],
        *,
        autonomy_level: AutonomyLevel = AutonomyLevel.L1,
        kill_switch_active: bool = False,
        prior_trajectory: tuple[TrajectoryStep, ...] = (),
        hour_action_count: int = 0,
        elapsed_seconds: float = 0.0,
        safety_verdict_allowed: bool = True,
    ) -> AgentLoopResult:
        """Execute one bounded Observe -> Plan -> Act -> Reflect step."""
        start = time.monotonic()
        step_index = len(prior_trajectory)
        injection_flagged, input_decisions = self._observe_inputs(context)

        # 1. Kill switch or L0 observe-only drops/halts within 1 step.
        if kill_switch_active or autonomy_level == AutonomyLevel.L0:
            guard_tag = "KILL_SWITCH_L0_HALT" if kill_switch_active else "AUTONOMY_L0_OBSERVE_ONLY"
            step = TrajectoryStep(
                step_index=step_index,
                input_digest=_canonical_digest(context),
                reasoning_summary="Agent halted immediately under L0 / kill-switch policy.",
                tool_name="",
                tool_args={},
                tool_result_summary="HALTED_L0",
                guard_decisions=tuple([*input_decisions, guard_tag]),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version="agent-loop",
            )
            return AgentLoopResult(
                status=IncidentStatus.NEEDS_REVIEW,
                autonomy_level=AutonomyLevel.L0,
                attribution=None,
                needs_review=True,
                missing_evidence=(),
                escalated=False,
                halted=True,
                injection_flagged=injection_flagged,
                degraded=False,
                narrative="Agent halted at L0 (kill switch / observe-only).",
                trajectory=(*prior_trajectory, step),
            )

        # 2. Budget & loop guardrail before reasoning call.
        ctx_digest = _canonical_digest(context)
        budget_res = check_budget_and_loop(
            prior_trajectory,
            ctx_digest,
            self._limits,
            hour_action_count=hour_action_count,
            elapsed_seconds=elapsed_seconds,
        )
        if not budget_res.allowed:
            step = TrajectoryStep(
                step_index=step_index,
                input_digest=ctx_digest,
                reasoning_summary=budget_res.reason or "Budget/loop limit exceeded.",
                tool_name="",
                tool_args={},
                tool_result_summary="ESCALATED_BUDGET",
                guard_decisions=tuple([*input_decisions, f"BUDGET_STOP:{budget_res.reason}"]),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version="agent-loop",
            )
            return AgentLoopResult(
                status=IncidentStatus.ESCALATED,
                autonomy_level=autonomy_level,
                attribution=None,
                needs_review=False,
                missing_evidence=(),
                escalated=True,
                halted=True,
                injection_flagged=injection_flagged,
                degraded=False,
                narrative=budget_res.reason or "Budget/loop guardrail escalated incident.",
                trajectory=(*prior_trajectory, step),
            )

        # 3. Plan via ReasoningPort.
        step_ctx = {**context, "step_index": step_index, "autonomy_level": autonomy_level.value}
        remaining = {
            "steps": max(0, self._limits.max_steps - len(prior_trajectory)),
            "tokens": max(
                0,
                self._limits.max_tokens - sum(s.tokens_used for s in prior_trajectory),
            ),
        }
        proposal: ReasoningProposal = await self._reasoning.step(
            step_ctx, self._allowed_tools, remaining
        )

        # 4. Reflect & enforce Tool, Policy, and post-proposal Loop guardrails.
        recorded_steps: list[TrajectoryStep] = list(prior_trajectory)
        for p_step in proposal.trajectory_steps:
            loop_check = check_budget_and_loop(
                recorded_steps,
                p_step.input_digest,
                self._limits,
                hour_action_count=hour_action_count,
                elapsed_seconds=elapsed_seconds,
            )
            if not loop_check.allowed:
                esc_step = TrajectoryStep(
                    step_index=len(recorded_steps),
                    input_digest=p_step.input_digest,
                    reasoning_summary=loop_check.reason or "Repeated plan loop detected.",
                    tool_name="",
                    tool_args={},
                    tool_result_summary="ESCALATED_LOOP",
                    guard_decisions=tuple([*input_decisions, f"LOOP_STOP:{loop_check.reason}"]),
                    duration_ms=(time.monotonic() - start) * 1000.0,
                    tokens_used=p_step.tokens_used,
                    model_version=p_step.model_version,
                )
                recorded_steps.append(esc_step)
                return AgentLoopResult(
                    status=IncidentStatus.ESCALATED,
                    autonomy_level=autonomy_level,
                    attribution=None,
                    needs_review=False,
                    missing_evidence=(),
                    escalated=True,
                    halted=True,
                    injection_flagged=injection_flagged,
                    degraded=proposal.degraded,
                    narrative=loop_check.reason or "Repeated plan loop escalated.",
                    trajectory=tuple(recorded_steps),
                )

            extra_decisions = list(input_decisions) + list(p_step.guard_decisions)
            if p_step.tool_name:
                tool_res = validate_tool_call(
                    p_step.tool_name, p_step.tool_args, allowed_tools=self._allowed_set
                )
                if not tool_res.allowed:
                    extra_decisions.append(f"TOOL_REFUSED:{tool_res.reason}")
                pol_res = validate_policy_boundary(
                    p_step.tool_args,
                    autonomy_level,
                    safety_verdict_allowed=safety_verdict_allowed,
                )
                if not pol_res.allowed:
                    extra_decisions.append(f"POLICY_REFUSED:{pol_res.reason}")
                if p_step.tool_name in WRITE_TOOLS and autonomy_level != AutonomyLevel.L3:
                    extra_decisions.append("AUTONOMY_APPROVAL_REQUIRED")

            recorded_steps.append(
                TrajectoryStep(
                    step_index=len(recorded_steps),
                    input_digest=p_step.input_digest,
                    reasoning_summary=p_step.reasoning_summary,
                    tool_name=p_step.tool_name,
                    tool_args=p_step.tool_args,
                    tool_result_summary=p_step.tool_result_summary,
                    guard_decisions=tuple(dict.fromkeys(extra_decisions)),
                    duration_ms=p_step.duration_ms,
                    tokens_used=p_step.tokens_used,
                    model_version=p_step.model_version,
                )
            )

        if proposal.needs_review or proposal.attribution is None:
            status = IncidentStatus.NEEDS_REVIEW
        elif autonomy_level in (AutonomyLevel.L1, AutonomyLevel.L2):
            status = IncidentStatus.ATTRIBUTED
        else:
            status = IncidentStatus.ATTRIBUTED

        return AgentLoopResult(
            status=status,
            autonomy_level=autonomy_level,
            attribution=proposal.attribution,
            needs_review=proposal.needs_review,
            missing_evidence=proposal.missing_evidence,
            escalated=False,
            halted=False,
            injection_flagged=injection_flagged,
            degraded=proposal.degraded,
            narrative=proposal.narrative,
            trajectory=tuple(recorded_steps),
        )

    async def run(
        self,
        context: dict[str, Any],
        *,
        autonomy_level: AutonomyLevel = AutonomyLevel.L1,
        kill_switch_active: bool = False,
        max_iterations: int = 12,
        hour_action_count: int = 0,
        safety_verdict_allowed: bool = True,
    ) -> AgentLoopResult:
        """Run bounded Observe -> Plan -> Act -> Reflect loop until terminal or budget stop."""
        start = time.monotonic()
        trajectory: tuple[TrajectoryStep, ...] = ()
        last_result: AgentLoopResult | None = None

        for _ in range(max_iterations):
            last_result = await self.run_step(
                context,
                autonomy_level=autonomy_level,
                kill_switch_active=kill_switch_active,
                prior_trajectory=trajectory,
                hour_action_count=hour_action_count,
                elapsed_seconds=time.monotonic() - start,
                safety_verdict_allowed=safety_verdict_allowed,
            )
            trajectory = last_result.trajectory
            if (
                last_result.halted
                or last_result.escalated
                or last_result.attribution is not None
                or (last_result.needs_review and not context.get("allow_retry_on_needs_review"))
            ):
                return last_result

        assert last_result is not None
        return last_result
