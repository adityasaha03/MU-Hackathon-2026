"""E04 Federated Learning (3-client sample-weighted FedAvg with SGDClassifier)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import SGDClassifier  # type: ignore[import-untyped]

TEAM_CLIENTS: tuple[str, ...] = ("client-payments", "client-ledger", "client-platform")


@dataclass(frozen=True, slots=True)
class LocalClientDataset:
    """Isolated local team dataset (never persisted to central DB)."""

    client_id: str
    features: np.ndarray
    labels: np.ndarray


@dataclass(frozen=True, slots=True)
class ClientModelUpdate:
    """Validated parameter update submitted by a local client."""

    client_id: str
    coef: np.ndarray
    intercept: np.ndarray
    sample_count: int
    local_accuracy: float


@dataclass(frozen=True, slots=True)
class FedAvgRoundResult:
    """Output of a validated sample-weighted FedAvg round."""

    accepted_clients: tuple[str, ...]
    rejected_clients: tuple[str, ...]
    global_coef: np.ndarray
    global_intercept: np.ndarray
    global_holdout_accuracy: float
    artifact_sha256: str


def train_local_client(
    dataset: LocalClientDataset,
    *,
    classes: np.ndarray,
    seed: int = 42,
) -> ClientModelUpdate:
    """Train local SGDClassifier(loss='log_loss') on isolated team dataset."""
    clf = SGDClassifier(loss="log_loss", max_iter=200, random_state=seed)
    clf.fit(dataset.features, dataset.labels)
    preds = clf.predict(dataset.features)
    acc = float(np.mean(preds == dataset.labels))
    assert clf.coef_ is not None and clf.intercept_ is not None
    return ClientModelUpdate(
        client_id=dataset.client_id,
        coef=np.array(clf.coef_, dtype=np.float64),
        intercept=np.array(clf.intercept_, dtype=np.float64),
        sample_count=len(dataset.labels),
        local_accuracy=round(acc, 4),
    )


def validate_client_update(
    update: ClientModelUpdate,
    *,
    expected_coef_shape: tuple[int, ...],
    max_norm: float = 500.0,
) -> tuple[bool, str | None]:
    """Reject duplicate/invalid shape, non-finite values, or norm-explosion updates."""
    if update.sample_count <= 0:
        return False, "NON_POSITIVE_SAMPLE_COUNT"
    if update.coef.shape != expected_coef_shape:
        return False, "SHAPE_MISMATCH"
    if not (np.all(np.isfinite(update.coef)) and np.all(np.isfinite(update.intercept))):
        return False, "NON_FINITE_PARAMETERS"
    norm = float(np.linalg.norm(update.coef))
    if norm > max_norm:
        return False, "NORM_EXCEEDED"
    return True, None


def run_federated_round(
    updates: Sequence[ClientModelUpdate],
    *,
    holdout_features: np.ndarray,
    holdout_labels: np.ndarray,
    expected_coef_shape: tuple[int, ...],
    min_quorum: int = 3,
    max_norm: float = 500.0,
) -> FedAvgRoundResult:
    """Validate updates, enforce quorum, compute sample-weighted FedAvg, and freeze SHA-256."""
    seen: set[str] = set()
    accepted: list[ClientModelUpdate] = []
    rejected: list[str] = []

    for upd in updates:
        if upd.client_id in seen:
            rejected.append(upd.client_id)
            continue
        ok, _ = validate_client_update(
            upd, expected_coef_shape=expected_coef_shape, max_norm=max_norm
        )
        if not ok:
            rejected.append(upd.client_id)
            continue
        seen.add(upd.client_id)
        accepted.append(upd)

    if len(accepted) < min_quorum:
        raise ValueError(f"Quorum not met: {len(accepted)} < {min_quorum}")

    total_samples = sum(u.sample_count for u in accepted)
    global_coef = sum((u.coef * (u.sample_count / total_samples)) for u in accepted)
    global_intercept = sum((u.intercept * (u.sample_count / total_samples)) for u in accepted)
    assert isinstance(global_coef, np.ndarray) and isinstance(global_intercept, np.ndarray)

    logits = holdout_features @ global_coef.T + global_intercept
    preds = (logits.ravel() > 0).astype(int)
    holdout_acc = float(np.mean(preds == holdout_labels))

    payload = {
        "clients": [u.client_id for u in accepted],
        "coef": np.round(global_coef, 8).tolist(),
        "intercept": np.round(global_intercept, 8).tolist(),
    }
    sha = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return FedAvgRoundResult(
        accepted_clients=tuple(u.client_id for u in accepted),
        rejected_clients=tuple(rejected),
        global_coef=global_coef,
        global_intercept=global_intercept,
        global_holdout_accuracy=round(holdout_acc, 4),
        artifact_sha256=sha,
    )
