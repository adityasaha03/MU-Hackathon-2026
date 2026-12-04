"""Local bare-Git PR/CI/sync-controller HTTP sandbox service for docker-compose."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import uvicorn
from app.adapters.remediation.git_saga import LocalGitSandbox
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

_DATA_DIR = Path(os.environ.get("GIT_SANDBOX_DATA_DIR", "/var/lib/git-sandbox"))
sandbox = LocalGitSandbox(root_dir=_DATA_DIR)
app = FastAPI(title="CHA-BAGAN Git Sandbox", version="0.1.0")


class OpenPrBody(BaseModel):
    path: str
    field_path: str
    target_value: Any
    idempotency_key: str
    controller: str = "argocd"


class CiBody(BaseModel):
    passed: bool = True


class MergeBody(BaseModel):
    sync_succeeds: bool = True


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "bare_repo": str(sandbox.bare_repo)}


@app.post("/prs")
def open_pr(body: OpenPrBody) -> dict[str, Any]:
    pr = sandbox.open_revert_pr(
        rel_path=body.path,
        field_path=body.field_path,
        target_value=body.target_value,
        idempotency_key=body.idempotency_key,
        controller=body.controller,
    )
    return {"pr_id": pr.pr_id, "branch": pr.branch, "status": pr.status}


@app.post("/prs/{pr_id}/ci")
def run_ci(pr_id: str, body: CiBody) -> dict[str, Any]:
    if pr_id not in sandbox.prs:
        raise HTTPException(status_code=404, detail=f"Unknown PR {pr_id}")
    passed = sandbox.run_ci(pr_id, should_pass=body.passed)
    return {"pr_id": pr_id, "ci_passed": passed, "status": sandbox.prs[pr_id].status}


@app.post("/prs/{pr_id}/merge")
def merge_pr(pr_id: str, body: MergeBody) -> dict[str, Any]:
    if pr_id not in sandbox.prs:
        raise HTTPException(status_code=404, detail=f"Unknown PR {pr_id}")
    sandbox.approve_pr(pr_id)
    try:
        pr = sandbox.merge_and_sync(pr_id, sync_succeeds=body.sync_succeeds)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"pr_id": pr.pr_id, "status": pr.status, "synced": pr.synced}


@app.post("/prs/{pr_id}/close")
def close_pr(pr_id: str) -> dict[str, Any]:
    if pr_id not in sandbox.prs:
        raise HTTPException(status_code=404, detail=f"Unknown PR {pr_id}")
    pr = sandbox.close_pr(pr_id)
    return {"pr_id": pr.pr_id, "status": pr.status}


if __name__ == "__main__":
    port = int(os.environ.get("GIT_SANDBOX_PORT", "8090"))
    uvicorn.run(app, host="0.0.0.0", port=port)
