from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_budget import Adapter, owner, request, snapshot

from researchassistant.agents.v3_strategy_attempt import strategy_attempt
from researchassistant.providers.llm import LLMStage


def test_saved_response_replays_without_send(tmp_path: Path) -> None:
    with owner(tmp_path / "replay.db") as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        adapter, key = Adapter(budget), uuid4()
        first = strategy_attempt(
            budget, req, adapter, owner=key, round_number=1, pre_dispatch=lambda: None
        )
        second = strategy_attempt(
            budget,
            req,
            adapter,
            owner=key,
            round_number=1,
            pre_dispatch=lambda: pytest.fail("replayed send"),
        )
        assert first == second
        assert adapter.sends == 1
        assert snapshot(budget).finishes[0].result_json


def test_stale_authority_never_reserves(tmp_path: Path) -> None:
    with owner(tmp_path / "stale.db") as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        adapter = Adapter(budget)

        def reject() -> None:
            raise ValueError("stale")

        with pytest.raises(ValueError, match="stale"):
            strategy_attempt(
                budget, req, adapter, owner=uuid4(), round_number=1, pre_dispatch=reject
            )
        assert not snapshot(budget).starts
        assert adapter.sends == 0
