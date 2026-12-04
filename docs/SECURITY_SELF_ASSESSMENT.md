# Security & Safety Self-Assessment — CHA-BAGAN OPS AI

> **Scope:** P0 Security, RBAC, R16 AI Guardrails, E05-A DLP Boundary, and Persistence Integrity (`REQ-007`, `REQ-011`, `REQ-014`, `REQ-024`, `EXT-005`).

---

## 1. Authentication & 6-Role Server-Side RBAC (`Q-007`)

- **Enforcement:** Server-side FastAPI dependencies (`app/api/auth.py` `require_permission(...)`) enforce all 6 seeded roles (`sre`, `platform_engineer`, `service_owner`, `engineering_manager`, `viewer`, `security_reviewer`) using HMAC/JWT Bearer tokens issued by `POST /auth/switch-role`.
- **Least Privilege:**
  - `viewer` receives HTTP `403 FORBIDDEN` on all mutating endpoints, with §12 error JSON naming the required permission and holding roles.
  - `sre` cannot bypass `platform_engineer` approval on `L2`/Git PR actions.
  - `security_reviewer` has read access to `/security/events` and verification endpoints, and cannot approve mesh rollbacks or close incidents.
- **No UI-only security:** Frontend role checks only control button disabled states; all authorization is enforced server-side.

---

## 2. R16 5 Code-Enforced AI Guardrails (`app/core/policies/guardrails.py`)

All 5 guardrails execute deterministically in pure Python **outside** the LLM:

1. **Input Guardrail (`scan_untrusted_text`):** Scans untrusted logs, commit messages, PR bodies, and span attributes for prompt-injection patterns (`ignore previous instructions`, `mark resolved`, `override safety`, `<system>`, etc.). Flags suspected injections (`INPUT_INJECTION_FLAGGED`) while preserving raw text as inert data (Case Q).
2. **Tool Guardrail (`validate_tool_call`):** Enforces strict tool allowlist (`DEFAULT_ALLOWED_TOOLS`), rejects shell/cluster-write tools (e.g. `kubectl_delete_namespace` in `LLM-F3`), and requires `dry_run_supported=True` + non-empty `idempotency_key` on write tools.
3. **Output Guardrail (`validate_model_output`):** Parses strict JSON, rejects fabricated numeric `confidence`/`probability`/`certainty` or percentage claims (`97% certain`), and rejects any cited `evidence_id` or `object_name` not present in the verified store (e.g. `LLM-F1`, `LLM-F2`).
4. **Policy Guardrail (`validate_policy_boundary`):** Prevents any model output from raising `autonomy_level` (e.g. `LLM-F4`) or bypassing the 8-link `SafetyChain`.
5. **Budget & Loop Guardrail (`check_budget_and_loop`):** Enforces `max_steps=12`, `max_tool_calls=20`, `max_tokens=32000`, `max_wall_clock_seconds=120.0`, `max_actions_per_hour_per_incident=4`, and canonical `input_digest` loop detection (`loop_repeat_threshold=3`) — halting Case R / `LLM-F5.x` cleanly and escalating with full trajectory.
- **Kill Switch:** `POST /agent/control` (`command="kill_switch"`) and `AgentLoop.run_step(..., kill_switch_active=True)` drop autonomy to `L0` and halt within 1 step.

---

## 3. E05-A Privacy, DLP & Field Encryption Boundary

- **Deterministic Egress Gate (`app/adapters/storage/privacy_sanitizer.py`):** `GeminiReasoningAdapter` invokes `sanitize_for_purpose(..., destination="hosted_llm", purpose="incident_attribution")` **before** any external LLM call.
  - Fails closed (`Denied`) on unallowlisted destinations, `viewer` export attempts, `raw_logs`/`raw_payload`/`auth_header`/`cookie` fields, binary `bytes`, sensitive key names (`password`, `secret`, `token`, `api_key`, `private_key`, `authorization`), or Bearer/API-key/card patterns.
  - Pseudonymizes `merchant_id` (`merch_<sha256[:12]>`) before external egress.
- **AES-256-GCM Helper (`app/adapters/storage/crypto.py`):** Provides 12-byte random nonce + authenticated associated data (`AAD`) for restricted payloads, failing closed on missing key or tamper.

---

## 4. Persistence, Idempotency & Secrets Hygiene

- **Append-Only Audit Log:** `domain_events` uses gap-free transactional `audit_seq` via `audit_sequence_state` row lock; `INCIDENT_RESOLVED` closure is refused (`409 VERIFICATION_REQUIRED`) unless `cause_removed && symptom_resolved` is recorded.
- **Idempotency & Leases:** `POST /incidents/{id}/actions` reserves `idempotency_key` before dispatch; worker claims `outbox_jobs` via `FOR UPDATE SKIP LOCKED` with `lease_token` fencing.
- **Secrets:** `.env` and `docs/reference/` are gitignored; `.env.example` contains placeholder keys only. No production PII or real credentials are stored in fixtures or tests.
