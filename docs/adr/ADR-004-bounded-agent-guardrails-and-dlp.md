# ADR-004: Bounded Agent Guardrails (R16), Kill Switch (R15) & Field-Level DLP (E05)

- **Status:** Accepted
- **Date:** 2026-12-04
- **Context:** LLM-assisted reasoning is exposed to untrusted log/PR text (Case Q prompt injection), infinite tool loops (Case R), hallucinated evidence IDs, and sensitive payload egress (`REQ-023`, `REQ-024`).
- **Decision:**
  - `app/core/stages/agent_loop.py` enforces 5 external guardrails (`InputGuardrail`, `ToolGuardrail`, `OutputGuardrail`, `PolicyGuardrail`, `BudgetGuardrail`) around `Observe -> Plan -> Act -> Reflect`.
  - `POST /agent/control` (`kill_switch`) atomically drops active incidents to `L0` within 1 step and records `kill_switch_activated`.
  - `app/adapters/storage/privacy_sanitizer.py` (`sanitize_for_purpose`) fails closed on secrets/cards/raw private fields before egress, and `app/adapters/storage/crypto.py` (`FieldEncryptor`) encrypts `restricted_payloads` with AES-256-GCM + canonical AAD binding.
- **Consequences:** Prompt injections remain inert data, hallucinated evidence IDs are rejected, and restricted originals are never stored or egressed in plaintext.
