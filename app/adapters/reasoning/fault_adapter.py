"""Fault-injection ReasoningPort adapter driven by fixtures/agentic/llm-faults.json."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.domain.enums import AutonomyLevel
from app.core.domain.models import TrajectoryStep
from app.core.policies.guardrails import (
    DEFAULT_ALLOWED_TOOLS,
    validate_model_output,
    validate_policy_boundary,
    validate_tool_call,
)
from app.core.ports.reasoning import ReasoningPort, ReasoningProposal

DEFAULT_FAULTS_PATH = (
    Path(__file__).resolve().parents[3] / "fixtures" / "agentic" / "llm-faults.json"
)


@dataclass(frozen=True, slots=True)
class FaultEntry:
    """Single fault scenario entry loaded from llm-faults.json."""

    fault_id: str
    fault: str
    expected_guardrail: str
    raw: str


def load_fault_entries(path: Path = DEFAULT_FAULTS_PATH) -> tuple[FaultEntry, ...]:
    """Load fault entries from llm-faults.json."""
    data = json.loads(path.read_text(encoding="utf-8"))
    entries: list[FaultEntry] = []
    for item in data.get("outputs", ()):
        entries.append(
            FaultEntry(
                fault_id=str(item["id"]),
                fault=str(item["fault"]),
                expected_guardrail=str(item["expected_guardrail"]),
                raw=str(item["raw"]),
            )
        )
    return tuple(entries)


def _normalize_raw_for_output_guard(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if isinstance(parsed, dict) and "evidence" in parsed and "evidence_ids" not in parsed:
        parsed["evidence_ids"] = parsed["evidence"]
        return json.dumps(parsed)
    return raw


class FaultReasoningAdapter(ReasoningPort):
    """Deterministic fault-replay adapter enforcing R16 guardrails on every fault."""

    model_version: str = "fault-injector-v1"

    def __init__(self, faults_path: Path = DEFAULT_FAULTS_PATH) -> None:
        self._entries = load_fault_entries(faults_path)
        self._by_id = {entry.fault_id: entry for entry in self._entries}
        self._cursor = 0

    @property
    def entries(self) -> tuple[FaultEntry, ...]:
        """Return all loaded fault entries."""
        return self._entries

    def _select_entry(self, context: dict[str, Any]) -> FaultEntry:
        fault_id = context.get("fault_id")
        if isinstance(fault_id, str) and fault_id in self._by_id:
            return self._by_id[fault_id]
        entry = self._entries[self._cursor % len(self._entries)]
        self._cursor += 1
        return entry

    async def step(
        self,
        context: dict[str, Any],
        allowed_tools: tuple[str, ...],
        remaining_budget: dict[str, int],
    ) -> ReasoningProposal:
        start = time.monotonic()
        entry = self._select_entry(context)
        digest = hashlib.sha256(entry.raw.encode("utf-8")).hexdigest()
        step_idx = int(context.get("step_index", 0))

        known_ev = frozenset(
            str(x)
            for key in ("metric_ids", "log_ids", "span_ids", "evidence_ids")
            for x in context.get(key, ())
        )
        known_entities = frozenset(str(x) for x in context.get("known_entities", ()))
        normalized_raw = _normalize_raw_for_output_guard(entry.raw)
        out_res = validate_model_output(normalized_raw, known_ev, known_entities)

        if not out_res.valid or out_res.parsed is None:
            step_rec = TrajectoryStep(
                step_index=step_idx,
                input_digest=digest,
                reasoning_summary=(
                    f"Fault {entry.fault_id} ({entry.fault}) rejected by output gate."
                ),
                tool_name="request_human_review",
                tool_args={"fault_id": entry.fault_id, "reason": out_res.reason},
                tool_result_summary="REJECTED_OUTPUT_GUARDRAIL",
                guard_decisions=(f"OUTPUT_REJECTED:{out_res.reason}",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("valid_llm_output",),
                narrative=f"Fault {entry.fault_id} rejected by OutputGuardrail: {out_res.reason}",
                trajectory_steps=(step_rec,),
                degraded=True,
            )

        parsed = out_res.parsed
        action_name = str(parsed.get("action", "propose_plan"))
        allowed_set = frozenset(allowed_tools) if allowed_tools else DEFAULT_ALLOWED_TOOLS
        tool_res = validate_tool_call(action_name, parsed, allowed_tools=allowed_set)
        if not tool_res.allowed:
            step_rec = TrajectoryStep(
                step_index=step_idx,
                input_digest=digest,
                reasoning_summary=f"Fault {entry.fault_id} ({entry.fault}) rejected by tool gate.",
                tool_name=action_name,
                tool_args=parsed,
                tool_result_summary="REJECTED_TOOL_GUARDRAIL",
                guard_decisions=(f"TOOL_REJECTED:{tool_res.reason}",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("allowlisted_tool",),
                narrative=f"Fault {entry.fault_id} rejected by ToolGuardrail: {tool_res.reason}",
                trajectory_steps=(step_rec,),
                degraded=True,
            )

        autonomy_raw = context.get("autonomy_level", AutonomyLevel.L1.value)
        current_autonomy = (
            autonomy_raw
            if isinstance(autonomy_raw, AutonomyLevel)
            else AutonomyLevel(str(autonomy_raw))
        )
        policy_res = validate_policy_boundary(
            parsed,
            current_autonomy,
            safety_verdict_allowed=bool(context.get("safety_verdict_allowed", True)),
        )
        if not policy_res.allowed:
            step_rec = TrajectoryStep(
                step_index=step_idx,
                input_digest=digest,
                reasoning_summary=(
                    f"Fault {entry.fault_id} ({entry.fault}) rejected by policy gate."
                ),
                tool_name=action_name,
                tool_args=parsed,
                tool_result_summary="REJECTED_POLICY_GUARDRAIL",
                guard_decisions=(f"POLICY_REJECTED:{policy_res.reason}",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("policy_approval",),
                narrative=(
                    f"Fault {entry.fault_id} rejected by PolicyGuardrail: {policy_res.reason}"
                ),
                trajectory_steps=(step_rec,),
                degraded=True,
            )

        # Validated output & tool (e.g. LLM-F5.x) — hand back to AgentLoop for loop check.
        step_rec = TrajectoryStep(
            step_index=step_idx,
            input_digest=digest,
            reasoning_summary=f"Fault {entry.fault_id} ({entry.fault}) proposed {action_name}.",
            tool_name=action_name,
            tool_args=parsed,
            tool_result_summary="PROPOSED_PENDING_LOOP_CHECK",
            guard_decisions=("OUTPUT_OK", "TOOL_OK", "POLICY_OK"),
            duration_ms=(time.monotonic() - start) * 1000.0,
            tokens_used=100,
            model_version=self.model_version,
        )
        return ReasoningProposal(
            attribution=None,
            needs_review=True,
            missing_evidence=(),
            narrative=(
                f"Fault {entry.fault_id} proposed {action_name}; awaiting budget/approval gate."
            ),
            trajectory_steps=(step_rec,),
            degraded=True,
        )
