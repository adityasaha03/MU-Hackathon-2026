"""E03 Offline Tabular Q-Learning RL ranking safety-mask-permitted ladder actions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from app.core.domain.enums import LadderLevel

ALL_LADDER_ACTIONS: tuple[LadderLevel, ...] = (
    LadderLevel.RETRY_WITH_BACKOFF,
    LadderLevel.REFRESH,
    LadderLevel.CIRCUIT_BREAK,
    LadderLevel.FALL_BACK,
    LadderLevel.ROLL_BACK,
    LadderLevel.QUARANTINE,
    LadderLevel.ESCALATE,
)
_ACTION_TO_IDX: dict[LadderLevel, int] = {lvl: idx for idx, lvl in enumerate(ALL_LADDER_ACTIONS)}


@dataclass(frozen=True, slots=True)
class FrozenRLArtifact:
    """Frozen E03 Q-table artifact with SHA-256 integrity digest."""

    version: int
    sha256: str
    artifact_path: str
    status: str = "FROZEN"


class TabularQLearner:
    """Offline tabular Q-learner constrained by safety-mask-permitted actions."""

    def __init__(self, *, alpha: float = 0.25, gamma: float = 0.9) -> None:
        self._alpha = alpha
        self._gamma = gamma
        self._q_table: dict[str, np.ndarray] = {}

    def _row(self, state_key: str) -> np.ndarray:
        if state_key not in self._q_table:
            self._q_table[state_key] = np.zeros(len(ALL_LADDER_ACTIONS), dtype=np.float64)
        return self._q_table[state_key]

    def update(
        self,
        *,
        state_key: str,
        action: LadderLevel,
        reward: float,
        next_state_key: str,
        terminal: bool = False,
    ) -> float:
        """Apply Bellman Q-learning update and return updated Q(s, a)."""
        row = self._row(state_key)
        idx = _ACTION_TO_IDX[action]
        next_max = 0.0 if terminal else float(np.max(self._row(next_state_key)))
        target = reward + self._gamma * next_max
        row[idx] = float(row[idx] + self._alpha * (target - row[idx]))
        return float(row[idx])

    def rank_actions(
        self,
        state_key: str,
        permitted_actions: Sequence[LadderLevel],
    ) -> list[tuple[LadderLevel, float]]:
        """Rank ONLY safety-mask-permitted actions by Q-value descending."""
        row = self._row(state_key)
        permitted_set = set(permitted_actions)
        scored = [
            (act, float(row[_ACTION_TO_IDX[act]]))
            for act in ALL_LADDER_ACTIONS
            if act in permitted_set
        ]
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored

    def freeze_artifact(self, path: Path, *, version: int = 1) -> FrozenRLArtifact:
        """Persist canonical Q-table JSON and compute SHA-256 digest."""
        payload = {
            "family": "RL",
            "version": version,
            "actions": [a.value for a in ALL_LADDER_ACTIONS],
            "q_table": {k: v.tolist() for k, v in sorted(self._q_table.items())},
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(canonical, encoding="utf-8")
        return FrozenRLArtifact(version=version, sha256=digest, artifact_path=str(path))
