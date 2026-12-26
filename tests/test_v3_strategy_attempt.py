from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel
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


@pytest.mark.parametrize("calls,cost,tokens", [(1, "0.20", 500_000), (160, "20", 1_000_000)])
def test_invalid_repair_requires_fresh_admission(
    tmp_path: Path, calls: int, cost: str, tokens: int
) -> None:
    from researchassistant.agents.v3_strategy_attempt import StrategyFailure

    with owner(tmp_path / "repair.db", calls=calls, cost=cost, tokens=tokens) as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        adapter, key = Adapter(budget), uuid4()

        def validate(output: BaseModel) -> BaseModel:
            if adapter.sends == 1:
                raise ValueError("untrusted text")
            return output

        def run() -> BaseModel:
            return strategy_attempt(
                budget,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=budget.scheduler.check_cancelled,
                validate_output=validate,
            )

        if calls == 1:
            with pytest.raises(StrategyFailure) as error:
                run()
            assert error.value.reason == "budget"
        else:
            assert run() == req.input_artifact
        state = snapshot(budget)
        assert adapter.sends == len(state.starts) == min(calls, 2)
        assert state.finishes[0].state == "invalid_output"
        assert state.finishes[0].result_json is None
        assert not state.unresolved
