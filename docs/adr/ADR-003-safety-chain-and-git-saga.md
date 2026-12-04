# ADR-003: Composable SafetyChain & Compensable Git-PR Remediation Saga

- **Status:** Accepted
- **Date:** 2026-12-04
- **Context:** Autonomous remediation must never silently overwrite recent human hotfixes, declared emergencies, or GitOps self-healing controllers (`R4`, `R11`, Cases F & G).
- **Decision:**
  - `app/core/policies/safety_chain.py` evaluates 8 ordered `SafetyGuard` links (`HumanRecencyGuard`, `EmergencyGuard`, `SelfHealOwnershipGuard`, `SyncWindowGuard`, `IdempotencyGuard`, `BlastRadiusGuard`, `AutonomyLevelGuard`, `ApprovalGuard`) and stops at the first refusal, recording `action_refused` in `domain_events`.
  - `app/adapters/remediation/git_saga.py` (`LocalGitSandbox` + `GitSagaRemediationAdapter`) executes reverts against a real bare Git repository via field-level YAML updates that preserve concurrent human edits to unrelated keys, requiring reapproval if `main` advances.
  - Failed CI or sync steps trigger reverse-order compensations (`close_pr` / `compensating_pr`) via `plan_reverse_compensations`.
- **Consequences:** Unsafe direct writes are refused with typed `409` errors (`RECENT_HUMAN_CHANGE`, `SELF_HEAL_CONFLICT`, `APPROVAL_REQUIRED`), while GitOps-managed changes converge cleanly via PRs.
