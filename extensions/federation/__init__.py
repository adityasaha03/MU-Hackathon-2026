"""E04 Federated Learning (Flower / FedAvg) extension."""

from extensions.federation.fedavg import (
    TEAM_CLIENTS,
    ClientModelUpdate,
    FedAvgRoundResult,
    LocalClientDataset,
    run_federated_round,
    train_local_client,
    validate_client_update,
)

__all__ = [
    "TEAM_CLIENTS",
    "ClientModelUpdate",
    "FedAvgRoundResult",
    "LocalClientDataset",
    "run_federated_round",
    "train_local_client",
    "validate_client_update",
]
