"""Local bare-Git PR/CI/sync-controller remediation Saga adapter (R11, B09)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from app.adapters.storage.audit_store import PostgresAuditStore
from app.core.domain.enums import HistoryEventType, Role
from app.core.domain.incident_models import RemediationAction
from app.core.events.types import DomainEvent
from app.core.ports.remediation import RemediationOutcome
from app.core.stages.remediate_saga import (
    SagaCompensationPlan,
    SagaStepName,
    SagaStepRecord,
    plan_reverse_compensations,
    predict_sync_regression,
)


def _run_git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def _coerce_yaml_scalar(value: Any) -> Any:
    if isinstance(value, (int, float, bool, dict, list)) or value is None:
        return value
    text_val = str(value)
    if text_val.lower() == "true":
        return True
    if text_val.lower() == "false":
        return False
    try:
        return int(text_val)
    except ValueError:
        pass
    try:
        return float(text_val)
    except ValueError:
        pass
    return text_val


def _set_nested_field(doc: dict[str, Any], field_path: str, value: Any) -> dict[str, Any]:
    """Update ONLY the dotted field_path inside a YAML dict, preserving sibling keys."""
    parts = [p for p in field_path.split(".") if p]
    if not parts:
        raise ValueError("field_path must be non-empty.")
    cursor: dict[str, Any] = doc
    for key in parts[:-1]:
        child = cursor.get(key)
        if not isinstance(child, dict):
            child = {}
            cursor[key] = child
        cursor = child
    cursor[parts[-1]] = _coerce_yaml_scalar(value)
    return doc


@dataclass(slots=True)
class PullRequestRecord:
    """In-sandbox PR state tracking branch, base SHA, CI, approval, and merge/sync."""

    pr_id: str
    branch: str
    file_path: str
    field_path: str
    target_value: Any
    base_commit_sha: str
    head_commit_sha: str
    idempotency_key: str
    status: str = "OPEN"  # OPEN | CI_FAILED | MERGED | CLOSED
    ci_passed: bool = False
    approved: bool = False
    reapproval_required: bool = False
    synced: bool = False
    controller: str = "argocd"
    compensating_pr_id: str | None = None
    steps: list[SagaStepRecord] = field(default_factory=list)


class LocalGitSandbox:
    """Real bare Git repository + PR/CI/sync-controller simulator for R11 Sagas."""

    def __init__(self, root_dir: Path | None = None) -> None:
        if root_dir is None:
            self._owns_dir = True
            self._root = Path(tempfile.mkdtemp(prefix="chabagan-git-sandbox-"))
        else:
            self._owns_dir = False
            self._root = root_dir
            self._root.mkdir(parents=True, exist_ok=True)

        self.bare_repo = self._root / "origin.git"
        self.work_repo = self._root / "work"
        self.prs: dict[str, PullRequestRecord] = {}
        self.by_idempotency_key: dict[str, PullRequestRecord] = {}
        self._init_repos()

    def _init_repos(self) -> None:
        if not self.bare_repo.exists():
            self.bare_repo.mkdir(parents=True, exist_ok=True)
            _run_git(self.bare_repo, "init", "--bare", "-b", "main")
        if not self.work_repo.exists():
            _run_git(self._root, "clone", str(self.bare_repo), str(self.work_repo))
            _run_git(self.work_repo, "config", "user.name", "CHA-BAGAN Bot")
            _run_git(self.work_repo, "config", "user.email", "ops-bot@kolapata.local")
            readme = self.work_repo / "README.md"
            if not readme.exists():
                readme.write_text("# Kolapata Pay Mesh Configs\n", encoding="utf-8")
                _run_git(self.work_repo, "add", "README.md")
                _run_git(self.work_repo, "commit", "-m", "chore: init mesh config repo")
                _run_git(self.work_repo, "branch", "-M", "main")
                _run_git(self.work_repo, "push", "-u", "origin", "main")

    def cleanup(self) -> None:
        if self._owns_dir and self._root.exists():
            shutil.rmtree(self._root, ignore_errors=True)

    def head_sha(self, branch: str = "main") -> str:
        _run_git(self.work_repo, "checkout", branch)
        _run_git(self.work_repo, "pull", "--ff-only", "origin", branch)
        return _run_git(self.work_repo, "rev-parse", "HEAD")

    def commit_manifest(
        self,
        *,
        rel_path: str,
        content_dict: dict[str, Any],
        message: str,
        author: str = "human-sre",
    ) -> str:
        """Commit a YAML manifest directly to `main` (simulates baseline or human edit)."""
        _run_git(self.work_repo, "checkout", "main")
        _run_git(self.work_repo, "pull", "--ff-only", "origin", "main")
        target = self.work_repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(content_dict, sort_keys=False), encoding="utf-8")
        _run_git(self.work_repo, "add", rel_path)
        _run_git(
            self.work_repo,
            "-c",
            f"user.name={author}",
            "-c",
            f"user.email={author}@kolapata.local",
            "commit",
            "-m",
            message,
        )
        _run_git(self.work_repo, "push", "origin", "main")
        return _run_git(self.work_repo, "rev-parse", "HEAD")

    def read_manifest(self, rel_path: str, *, branch: str = "main") -> dict[str, Any]:
        _run_git(self.work_repo, "checkout", branch)
        _run_git(self.work_repo, "pull", "--ff-only", "origin", branch)
        target = self.work_repo / rel_path
        if not target.exists():
            return {}
        loaded = yaml.safe_load(target.read_text(encoding="utf-8"))
        return dict(loaded) if isinstance(loaded, dict) else {}

    def open_revert_pr(
        self,
        *,
        rel_path: str,
        field_path: str,
        target_value: Any,
        idempotency_key: str,
        controller: str = "argocd",
        expected_base_sha: str | None = None,
    ) -> PullRequestRecord:
        """Create a revert PR updating ONLY `field_path` on latest `main`."""
        if idempotency_key in self.by_idempotency_key:
            return self.by_idempotency_key[idempotency_key]

        base_sha = self.head_sha("main")
        reapproval = expected_base_sha is not None and expected_base_sha != base_sha

        pr_id = f"PR-{uuid.uuid4().hex[:8].upper()}"
        branch = f"revert/{pr_id.lower()}"
        _run_git(self.work_repo, "checkout", "-b", branch, "main")

        current_doc = self.read_manifest(rel_path, branch="main")
        _run_git(self.work_repo, "checkout", branch)
        updated_doc = _set_nested_field(current_doc, field_path, target_value)
        target = self.work_repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(updated_doc, sort_keys=False), encoding="utf-8")
        _run_git(self.work_repo, "add", rel_path)
        _run_git(
            self.work_repo,
            "commit",
            "-m",
            f"revert({rel_path}): restore {field_path} ({pr_id})",
        )
        _run_git(self.work_repo, "push", "-u", "origin", branch)
        head_sha = _run_git(self.work_repo, "rev-parse", "HEAD")
        _run_git(self.work_repo, "checkout", "main")

        record = PullRequestRecord(
            pr_id=pr_id,
            branch=branch,
            file_path=rel_path,
            field_path=field_path,
            target_value=target_value,
            base_commit_sha=base_sha,
            head_commit_sha=head_sha,
            idempotency_key=idempotency_key,
            status="OPEN",
            reapproval_required=reapproval,
            controller=controller,
        )
        self.prs[pr_id] = record
        self.by_idempotency_key[idempotency_key] = record
        return record

    def refresh_pr_preserving_concurrent_edits(self, pr_id: str) -> PullRequestRecord:
        """Re-apply targeted field revert onto latest `main`, preserving unrelated human edits."""
        pr = self.prs[pr_id]
        latest_sha = self.head_sha("main")
        if latest_sha != pr.base_commit_sha:
            pr.reapproval_required = True
            pr.approved = False
            latest_doc = self.read_manifest(pr.file_path, branch="main")
            _run_git(self.work_repo, "checkout", pr.branch)
            _run_git(self.work_repo, "reset", "--hard", "main")
            updated_doc = _set_nested_field(latest_doc, pr.field_path, pr.target_value)
            target = self.work_repo / pr.file_path
            target.write_text(yaml.safe_dump(updated_doc, sort_keys=False), encoding="utf-8")
            _run_git(self.work_repo, "add", pr.file_path)
            _run_git(
                self.work_repo,
                "commit",
                "-m",
                f"revert({pr.file_path}): rebase field {pr.field_path} preserving human edits",
            )
            _run_git(self.work_repo, "push", "-f", "origin", pr.branch)
            pr.base_commit_sha = latest_sha
            pr.head_commit_sha = _run_git(self.work_repo, "rev-parse", "HEAD")
            _run_git(self.work_repo, "checkout", "main")
        return pr

    def run_ci(self, pr_id: str, *, should_pass: bool = True) -> bool:
        pr = self.prs[pr_id]
        pr.ci_passed = should_pass
        if not should_pass:
            pr.status = "CI_FAILED"
        return should_pass

    def approve_pr(self, pr_id: str) -> PullRequestRecord:
        pr = self.prs[pr_id]
        pr.approved = True
        pr.reapproval_required = False
        return pr

    def merge_and_sync(self, pr_id: str, *, sync_succeeds: bool = True) -> PullRequestRecord:
        pr = self.prs[pr_id]
        if pr.reapproval_required and not pr.approved:
            raise RuntimeError(f"Reapproval required for {pr_id} after base commit changed.")
        if not pr.ci_passed:
            raise RuntimeError(f"CI has not passed for {pr_id}.")
        self.refresh_pr_preserving_concurrent_edits(pr_id)
        if pr.reapproval_required and not pr.approved:
            raise RuntimeError(f"Reapproval required for {pr_id} after concurrent base edit.")

        _run_git(self.work_repo, "checkout", "main")
        _run_git(self.work_repo, "merge", "--no-ff", pr.branch, "-m", f"Merge {pr.pr_id}")
        _run_git(self.work_repo, "push", "origin", "main")
        pr.status = "MERGED"
        pr.synced = sync_succeeds
        if not sync_succeeds:
            raise RuntimeError(f"{pr.controller} sync controller failed for {pr_id}.")
        return pr

    def close_pr(self, pr_id: str) -> PullRequestRecord:
        pr = self.prs[pr_id]
        pr.status = "CLOSED"
        _run_git(self.work_repo, "checkout", "main")
        return pr

    def open_compensating_pr(self, pr_id: str, *, rollback_value: Any) -> PullRequestRecord:
        pr = self.prs[pr_id]
        comp = self.open_revert_pr(
            rel_path=pr.file_path,
            field_path=pr.field_path,
            target_value=rollback_value,
            idempotency_key=f"{pr.idempotency_key}:compensate",
            controller=pr.controller,
        )
        pr.compensating_pr_id = comp.pr_id
        return comp


class GitSagaRemediationAdapter:
    """RemediationPort implementation executing compensable R11 Git-PR Sagas."""

    def __init__(
        self,
        sandbox: LocalGitSandbox,
        *,
        audit_store: PostgresAuditStore | None = None,
    ) -> None:
        self._sandbox = sandbox
        self._audit_store = audit_store
        self._outcomes: dict[str, RemediationOutcome] = {}

    def _record_audit(
        self,
        *,
        entity_id: str,
        event_type: HistoryEventType,
        actor: str,
        note: str,
        after_value: dict[str, Any],
    ) -> None:
        if self._audit_store is None:
            return
        existing = self._audit_store.read_stream_sync(entity_id)
        next_seq = (existing[-1].sequence + 1) if existing else 1
        ev = DomainEvent(
            event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
            stream_id=entity_id,
            sequence=next_seq,
            entity_id=entity_id,
            event_type=event_type,
            stage="remediate",
            actor=actor,
            role=Role.PLATFORM_ENGINEER,
            timestamp=datetime.now(UTC),
            note=note,
            after_value=after_value,
        )
        self._audit_store.append_event(ev)

    def execute_sync(self, action: RemediationAction) -> RemediationOutcome:
        """Execute R11 Git PR/CI/sync Saga synchronously with reverse compensations."""
        idem_key = action.idempotency_key or action.action_id
        if idem_key in self._outcomes:
            return self._outcomes[idem_key]

        args = action.args
        rel_path = str(args.get("path", f"manifests/{action.target.lower()}.yaml"))
        field_path = str(args.get("field_path", "spec.value"))
        target_value = args.get("previous_value", args.get("value", ""))
        current_value = args.get("current_value")
        controller = str(args.get("controller", "argocd"))
        simulate_ci_fail = bool(args.get("simulate_ci_fail", False))
        simulate_sync_fail = bool(args.get("simulate_sync_fail", False))
        concurrent_human_edit = bool(args.get("concurrent_human_edit", False))
        expected_base_sha = (
            str(args["expected_base_sha"]) if args.get("expected_base_sha") else None
        )
        incident_id = str(args.get("incident_id", action.action_id))
        actor = str(args.get("actor", "platform-demo"))

        steps: list[SagaStepRecord] = []
        base_sha = self._sandbox.head_sha("main")
        steps.append(
            SagaStepRecord(
                step=SagaStepName.SAFETY_CHECKPOINT,
                status="COMPLETED",
                idempotency_key=f"{idem_key}:checkpoint",
                detail=f"Captured base SHA {base_sha[:8]}",
            )
        )

        pr = self._sandbox.open_revert_pr(
            rel_path=rel_path,
            field_path=field_path,
            target_value=target_value,
            idempotency_key=idem_key,
            controller=controller,
            expected_base_sha=expected_base_sha,
        )
        if not pr.reapproval_required:
            self._sandbox.approve_pr(pr.pr_id)

        steps.append(
            SagaStepRecord(
                step=SagaStepName.REVERT_PR,
                status="COMPLETED",
                idempotency_key=f"{idem_key}:pr",
                compensation_action="close_pr",
                detail=f"Opened {pr.pr_id} on branch {pr.branch}",
            )
        )

        ci_ok = self._sandbox.run_ci(pr.pr_id, should_pass=not simulate_ci_fail)
        if not ci_ok:
            steps.append(
                SagaStepRecord(
                    step=SagaStepName.APPROVAL_CI,
                    status="FAILED",
                    idempotency_key=f"{idem_key}:ci",
                    detail="CI check failed for revert PR",
                )
            )
            comp_plan = self._compensate(
                pr=pr,
                steps=steps,
                concurrent_human_edit=concurrent_human_edit,
                rollback_value=current_value,
                incident_id=incident_id,
                actor=actor,
                reason="CI check failed; executed reverse Saga compensation.",
            )
            outcome = RemediationOutcome(
                action_id=action.action_id,
                idempotency_key=idem_key,
                succeeded=False,
                status="COMPENSATED",
                detail=comp_plan.reason,
                external_ref=pr.pr_id,
                output={
                    "pr_id": pr.pr_id,
                    "pr_status": pr.status,
                    "compensations": list(comp_plan.compensations),
                },
            )
            self._outcomes[idem_key] = outcome
            return outcome

        steps.append(
            SagaStepRecord(
                step=SagaStepName.APPROVAL_CI,
                status="COMPLETED",
                idempotency_key=f"{idem_key}:ci",
                detail="CI checks and approval passed",
            )
        )

        try:
            self._sandbox.merge_and_sync(pr.pr_id, sync_succeeds=not simulate_sync_fail)
        except RuntimeError as exc:
            if pr.status == "MERGED":
                steps.append(
                    SagaStepRecord(
                        step=SagaStepName.MERGE_SYNC,
                        status="COMPLETED",
                        idempotency_key=f"{idem_key}:merge",
                        compensation_action="open_compensating_pr",
                        detail=f"Merged {pr.pr_id} before sync failed: {exc}",
                    )
                )
            else:
                steps.append(
                    SagaStepRecord(
                        step=SagaStepName.MERGE_SYNC,
                        status="FAILED",
                        idempotency_key=f"{idem_key}:sync",
                        detail=str(exc),
                    )
                )
            comp_plan = self._compensate(
                pr=pr,
                steps=steps,
                concurrent_human_edit=concurrent_human_edit,
                rollback_value=current_value,
                incident_id=incident_id,
                actor=actor,
                reason=f"Sync failure: {exc}",
            )
            outcome = RemediationOutcome(
                action_id=action.action_id,
                idempotency_key=idem_key,
                succeeded=False,
                status="ESCALATED" if comp_plan.escalate_instead else "COMPENSATED",
                detail=comp_plan.reason,
                external_ref=pr.pr_id,
                output={
                    "pr_id": pr.pr_id,
                    "pr_status": pr.status,
                    "compensations": list(comp_plan.compensations),
                    "compensating_pr_id": pr.compensating_pr_id,
                },
            )
            self._outcomes[idem_key] = outcome
            return outcome

        steps.append(
            SagaStepRecord(
                step=SagaStepName.MERGE_SYNC,
                status="COMPLETED",
                idempotency_key=f"{idem_key}:sync",
                compensation_action="open_compensating_pr",
                detail=f"Merged {pr.pr_id} and synced via {controller}",
            )
        )
        sync_pred = predict_sync_regression(controller, datetime.now(UTC), via_git_pr=True)
        outcome = RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=idem_key,
            succeeded=True,
            status="EXECUTED",
            detail=sync_pred.explanation,
            external_ref=pr.pr_id,
            output={
                "pr_id": pr.pr_id,
                "pr_status": pr.status,
                "head_commit_sha": pr.head_commit_sha,
                "synced": pr.synced,
            },
        )
        self._record_audit(
            entity_id=incident_id,
            event_type=HistoryEventType.ACTION_EXECUTED,
            actor=actor,
            note=f"Merged and synced revert {pr.pr_id}",
            after_value=dict(outcome.output or {}),
        )
        self._outcomes[idem_key] = outcome
        return outcome

    def _compensate(
        self,
        *,
        pr: PullRequestRecord,
        steps: list[SagaStepRecord],
        concurrent_human_edit: bool,
        rollback_value: Any,
        incident_id: str,
        actor: str,
        reason: str,
    ) -> SagaCompensationPlan:
        completed = [s for s in steps if s.status == "COMPLETED"]
        plan = plan_reverse_compensations(
            completed,
            concurrent_human_edit_detected=concurrent_human_edit,
        )
        if not plan.escalate_instead:
            for comp_action in plan.compensations:
                if comp_action == "close_pr" and pr.status != "MERGED":
                    self._sandbox.close_pr(pr.pr_id)
                elif (
                    comp_action in {"compensating_pr", "open_compensating_pr"}
                    and pr.status == "MERGED"
                    and rollback_value is not None
                ):
                    self._sandbox.open_compensating_pr(pr.pr_id, rollback_value=rollback_value)

        self._record_audit(
            entity_id=incident_id,
            event_type=HistoryEventType.ACTION_COMPENSATED,
            actor=actor,
            note=f"{reason} ({plan.reason})",
            after_value={
                "pr_id": pr.pr_id,
                "pr_status": pr.status,
                "compensations": list(plan.compensations),
                "escalate_instead": plan.escalate_instead,
            },
        )
        return plan

    async def dry_run(self, action: RemediationAction) -> RemediationOutcome:
        controller = str(action.args.get("controller", "argocd"))
        pred = predict_sync_regression(controller, datetime.now(UTC), via_git_pr=True)
        return RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=action.idempotency_key or action.action_id,
            succeeded=True,
            status="DRY_RUN_OK",
            detail=pred.explanation,
        )

    async def execute(self, action: RemediationAction) -> RemediationOutcome:
        return await asyncio.to_thread(self.execute_sync, action)

    async def reconcile(self, idempotency_key: str) -> RemediationOutcome:
        if idempotency_key in self._outcomes:
            return self._outcomes[idempotency_key]
        if idempotency_key in self._sandbox.by_idempotency_key:
            pr = self._sandbox.by_idempotency_key[idempotency_key]
            return RemediationOutcome(
                action_id=idempotency_key,
                idempotency_key=idempotency_key,
                succeeded=pr.status == "MERGED" and pr.synced,
                status=pr.status,
                detail=f"Reconciled PR {pr.pr_id} ({pr.status})",
                external_ref=pr.pr_id,
            )
        return RemediationOutcome(
            action_id=idempotency_key,
            idempotency_key=idempotency_key,
            succeeded=False,
            status="UNKNOWN",
            detail="No matching PR or action found in Git sandbox.",
        )

    async def undo(self, action: RemediationAction) -> RemediationOutcome:
        idem_key = action.idempotency_key or action.action_id
        pr = self._sandbox.by_idempotency_key.get(idem_key)
        if pr is None:
            return RemediationOutcome(
                action_id=action.action_id,
                idempotency_key=idem_key,
                succeeded=False,
                status="NOT_FOUND",
                detail="No sandbox PR found to undo.",
            )
        if pr.status == "OPEN":
            self._sandbox.close_pr(pr.pr_id)
            return RemediationOutcome(
                action_id=action.action_id,
                idempotency_key=idem_key,
                succeeded=True,
                status="COMPENSATED",
                detail=f"Closed open revert PR {pr.pr_id}",
                external_ref=pr.pr_id,
            )
        comp = self._sandbox.open_compensating_pr(
            pr.pr_id,
            rollback_value=action.args.get("current_value", ""),
        )
        return RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=idem_key,
            succeeded=True,
            status="COMPENSATED",
            detail=f"Opened compensating PR {comp.pr_id}",
            external_ref=comp.pr_id,
        )
