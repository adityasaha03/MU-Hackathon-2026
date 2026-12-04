"""X03 integration tests for E03 Offline Tabular Q-Learning RL."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.core.domain.enums import LadderLevel
from extensions.learning import TabularQLearner


def test_x03_tabular_q_learning_safety_mask_and_ranking_update(tmp_path: Path) -> None:
    """E03 ranks only safety-mask-permitted actions and updates held-out ranking via Bellman."""
    learner = TabularQLearner(alpha=0.5, gamma=0.9)
    state = "payments-api:503-UC"
    permitted = (LadderLevel.RETRY_WITH_BACKOFF, LadderLevel.CIRCUIT_BREAK, LadderLevel.ROLL_BACK)

    before = learner.rank_actions(state, permitted)
    assert [act for act, _ in before] == list(permitted)

    # Reward ROLL_BACK positively and RETRY_WITH_BACKOFF negatively
    learner.update(
        state_key=state,
        action=LadderLevel.ROLL_BACK,
        reward=1.0,
        next_state_key="recovered",
        terminal=True,
    )
    learner.update(
        state_key=state,
        action=LadderLevel.RETRY_WITH_BACKOFF,
        reward=-0.5,
        next_state_key=state,
        terminal=False,
    )

    after = learner.rank_actions(state, permitted)
    assert after[0][0] == LadderLevel.ROLL_BACK
    assert all(act in permitted for act, _ in after)

    artifact = learner.freeze_artifact(tmp_path / "rl_qtable_v1.json", version=1)
    assert artifact.status == "FROZEN"
    raw = Path(artifact.artifact_path).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == artifact.sha256
