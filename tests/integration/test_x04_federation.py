"""X04 integration tests for E04 3-client Federated Learning (FedAvg)."""

from __future__ import annotations

import numpy as np
import pytest
from extensions.federation import (
    TEAM_CLIENTS,
    ClientModelUpdate,
    LocalClientDataset,
    run_federated_round,
    train_local_client,
)


def _make_synthetic_team_data(seed: int, n: int = 40) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    x_pos = rng.normal(loc=2.0, scale=0.6, size=(n // 2, 2))
    x_neg = rng.normal(loc=-2.0, scale=0.6, size=(n // 2, 2))
    x = np.vstack([x_pos, x_neg])
    y = np.array([1] * (n // 2) + [0] * (n // 2))
    return x, y


def test_x04_federated_learning_three_clients_and_validation() -> None:
    """E04 trains 3 isolated clients, rejects invalid/duplicate updates, runs weighted FedAvg."""
    classes = np.array([0, 1])
    updates = []
    for idx, client_id in enumerate(TEAM_CLIENTS):
        x, y = _make_synthetic_team_data(seed=100 + idx)
        updates.append(train_local_client(LocalClientDataset(client_id, x, y), classes=classes))

    bad_shape = ClientModelUpdate(
        client_id="rogue-client",
        coef=np.zeros((1, 99)),
        intercept=np.zeros((1,)),
        sample_count=10,
        local_accuracy=0.5,
    )
    holdout_x, holdout_y = _make_synthetic_team_data(seed=999, n=30)

    res = run_federated_round(
        [*updates, bad_shape],
        holdout_features=holdout_x,
        holdout_labels=holdout_y,
        expected_coef_shape=(1, 2),
        min_quorum=3,
    )
    assert res.accepted_clients == TEAM_CLIENTS
    assert "rogue-client" in res.rejected_clients
    assert res.global_holdout_accuracy >= 0.9
    assert len(res.artifact_sha256) == 64

    with pytest.raises(ValueError, match="Quorum not met"):
        run_federated_round(
            updates[:2],
            holdout_features=holdout_x,
            holdout_labels=holdout_y,
            expected_coef_shape=(1, 2),
            min_quorum=3,
        )
