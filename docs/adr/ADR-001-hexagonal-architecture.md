# ADR-001: Hexagonal Architecture & Config-Only Port Wiring

- **Status:** Accepted
- **Date:** 2026-12-04
- **Context:** CHA-BAGAN OPS AI must support deterministic fixture replay, live OTel/Prom/Loki/Tempo telemetry, Gemini/rules/fault reasoning, and simulated/bare-Git remediation without coupling domain logic to HTTP, SQL, or external SDKs (`REQ-026`, §19).
- **Decision:** Enforce strict Ports & Adapters boundaries:
  - `app/core/` contains pure domain models, enums, policies, 8 stages, and 10 `Protocol` ports (`MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEventPort`, `RemediationPort`, `ReasoningPort`, `NotificationPort`, `AuditStore`, `Clock`, `IncidentCommand`).
  - `tests/architecture/test_hexagonal_boundaries.py` parses AST imports across `app/core/` and fails CI if any framework, DB, HTTP, LLM, or adapter module is imported.
  - `app/bootstrap/container.py` (`build_container`) wires all 10 ports purely from `config/adapters.yaml` + environment variables.
- **Consequences:** Adapters swap cleanly via config (`rules -> fault -> gemini`, `fixture -> live`, `sim -> git`) with zero `app/core/` edits.
