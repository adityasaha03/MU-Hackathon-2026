> **Purpose:** Implement `Reasoning` port adapters (Gemini API, deterministic rules engine, `llm-faults.json` fault injector) and the `R2/R10/R15` bounded agent loop (`Observe -> Plan -> Act -> Reflect`) wired to `B05` guardrails.
> **Who may edit:** Claiming agent (`feat/B08-reasoning-adapters-bounded-agent`).
> **When to read:** After `S01` and `B05` merge (Lane B).

# B08: Reasoning Adapters (Gemini, Rules, Faults) & Bounded Agent

Priority: P0 | Estimate: 90m | Needs: S01, B05 | Contract: S02 | Requirements: REQ-005, REQ-018, REQ-023, REQ-024, REQ-026

## Goal
Implement the `Reasoning` port with 3 swappable adapters (`gemini`, `rules`, `fault`) and build the bounded `Observe -> Plan -> Act -> Reflect` agent loop that enforces `B05`'s 5 external guardrails (blocking Case Q prompt injection and Case R infinite loops) and records full step-by-step trajectories.

## Read first
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-005`, `REQ-018`, `REQ-023`, `REQ-024`)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§3, 8
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§5 (R2), 7, 17, 18 (R10), 20 (R15, R16), 21 (Cases I–L, P, Q, R)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §5 (R2, R10, R15, R16)

## Owns
- `app/adapters/reasoning/rules_adapter.py` (deterministic R2/R10 attribution & `5xx/429` response-flag classifier + abstention `NEEDS_REVIEW`)
- `app/adapters/reasoning/gemini_adapter.py` (Gemini API client using `GEMINI_API_KEY` + E05-A `sanitize_for_purpose` before egress)
- `app/adapters/reasoning/fault_adapter.py` (loads `fixtures/agentic/llm-faults.json` to simulate timeouts, malformed JSON, hallucinated evidence IDs, and prompt-injection triggers)
- `app/core/stages/agent_loop.py` (bounded `Observe -> Plan -> Act -> Reflect` loop, `L0–L3` autonomy, kill switch `L0` within 1 step, trajectory recording)
- `tests/unit/test_attribution_and_agent_loop.py`
- `tests/contract/test_reasoning_ports.py`

## Interface
- Implements `Reasoning` port from `app/core/ports/`.
- `AgentLoop.run_step(...)` emits structured `TrajectoryStep` records (`input_digest`, `reasoning_summary`, `tool`, `args`, `result`, `guard_decisions`, `duration_ms`, `tokens_used`) and delegates every guard check to `B05`.

## Tasks
- [x] Implement `app/adapters/reasoning/rules_adapter.py` classifying `5xx/429` by `response_flags x reporter`, ranking candidate changes by mechanism/path/discriminators, requiring `>=1` metric + log + trace + ruled-out alternative, and abstaining with `NEEDS_REVIEW` + named missing evidence when insufficient (Case P).
- [x] Implement `app/adapters/reasoning/gemini_adapter.py` calling Gemini with strict JSON schema output and calling `B05` `sanitize_for_purpose` prior to sending telemetry/snippets.
- [x] Implement `app/adapters/reasoning/fault_adapter.py` driven by `fixtures/agentic/llm-faults.json` for deterministic fault/chaos testing.
- [x] Implement `app/core/stages/agent_loop.py` integrating `B05` Input/Tool/Output/Policy/Budget guardrails, `L0–L3` autonomy checkpoints, and immediate `L0` kill-switch halt within 1 step.
- [x] Write `tests/unit/test_attribution_and_agent_loop.py` & `tests/contract/test_reasoning_ports.py` covering Cases I–L, P, Q (prompt injection ignored), R (budget/loop halt & escalate), and fault adapter fallback.

## Done when
- `uv run pytest tests/architecture tests/unit/test_attribution_and_agent_loop.py tests/contract/test_reasoning_ports.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`

## Tests
- Case Q prompt injection in log/PR body is flagged by Input guardrail and never executed.
- Case R repeated tool-call loop hits Budget guardrail, stops cleanly, and escalates with recorded trajectory.
- Hallucinated evidence ID from `fault_adapter` is rejected by Output guardrail.
- Insufficient evidence (Case P) yields `NEEDS_REVIEW` with named missing evidence.

## Handled elsewhere
- 5 external guardrails & `sanitize_for_purpose`: `B05`
- Calibration metrics & correction reuse: `B11`
- Live `/agent/control` & `/replay` wiring: `B14`
- P1 bounded AI parameter-tuning synthesis for non-dev errors gated by `E01` Digital Twin (`Q-011`): `B15` (off by default during P0 `A–R`; `B08` stays strictly P0-scoped and must not fabricate config diffs for Scenario L)
