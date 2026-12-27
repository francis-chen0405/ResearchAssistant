"""Offline strategy retries across interruption and cancellation boundaries."""

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel
from test_v3_budget import Adapter, owner, request, snapshot

from researchassistant.agents.v3_strategy_attempt import StrategyFailure, strategy_attempt
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.providers.llm import LLMStage, V2CancellationRequested
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.storage.v3_transactions import read_checkpoint


@pytest.mark.parametrize("cancel", [False, True])
def test_resume_measured_invalid_before_retry(tmp_path: Path, cancel: bool) -> None:
    path, run_id, key = tmp_path / "retry.sqlite", uuid4(), uuid4()
    with owner(path, run_id=run_id) as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        adapter = Adapter(budget)
        checks = 0

        def authority() -> None:
            nonlocal checks
            checks += 1
            if checks == 2:
                if cancel:
                    raise V2CancellationRequested()
                raise KeyboardInterrupt()

        def validate(output: BaseModel) -> BaseModel:
            raise ValueError("invalid fixture output")

        with pytest.raises(V2CancellationRequested if cancel else KeyboardInterrupt):
            strategy_attempt(
                budget,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=authority,
                validate_output=validate,
            )
        state = snapshot(budget)
        assert adapter.sends == len(state.starts) == len(state.finishes) == 1
        assert state.finishes[0].state == "invalid_output"
        assert state.finishes[0].usage is not None
        assert not state.unresolved

    with owner(path, run_id=run_id) as resumed:
        adapter.b = resumed
        result = strategy_attempt(
            resumed,
            req,
            adapter,
            owner=key,
            round_number=1,
            pre_dispatch=resumed.scheduler.check_cancelled,
        )
        assert result == req.input_artifact
        assert adapter.sends == 2
        state = snapshot(resumed)
        assert [s.quote.work.number for s in state.starts] == [1, 2]
        assert [f.state for f in state.finishes] == ["invalid_output", "completed"]
        assert not state.unresolved
        assert (
            strategy_attempt(
                resumed,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=lambda: pytest.fail("completed replay dispatched"),
            )
            == result
        )
        assert adapter.sends == 2
    assert read_checkpoint(path, run_id).budget == state


def test_resume_retry_rechecks_call_limit(tmp_path: Path) -> None:
    path, run_id, key = tmp_path / "limit.sqlite", uuid4(), uuid4()
    with owner(path, calls=1, run_id=run_id) as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        adapter = Adapter(budget)

        def invalid(output: BaseModel) -> BaseModel:
            raise ValueError("invalid fixture output")

        with pytest.raises(StrategyFailure) as error:
            strategy_attempt(
                budget,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=budget.scheduler.check_cancelled,
                validate_output=invalid,
            )
        assert error.value.reason == "budget"
    with owner(path, calls=1, run_id=run_id) as resumed:
        adapter.b = resumed
        with pytest.raises(StrategyFailure) as error:
            strategy_attempt(
                resumed,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=resumed.scheduler.check_cancelled,
            )
        assert error.value.reason == "budget"
        assert adapter.sends == 1
        assert len(snapshot(resumed).starts) == 1


def test_integrity_error_is_not_a_recoverable_strategy_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with owner(tmp_path / "integrity.sqlite") as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        adapter = Adapter(budget)

        def reject(*args: object, **kwargs: object) -> BaseModel:
            raise IncompatibleRun("changed execution identity")

        monkeypatch.setattr(RunBudget, "dispatch_model", reject)
        with pytest.raises(IncompatibleRun, match="execution identity"):
            strategy_attempt(
                budget,
                req,
                adapter,
                owner=uuid4(),
                round_number=1,
                pre_dispatch=budget.scheduler.check_cancelled,
            )
        assert not snapshot(budget).starts


def test_changed_replay_request_is_fatal(tmp_path: Path) -> None:
    with owner(tmp_path / "changed.sqlite") as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        adapter, key = Adapter(budget), uuid4()
        strategy_attempt(budget, req, adapter, owner=key, round_number=1, pre_dispatch=lambda: None)
        changed = req.model_copy(update={"rendered_prompt": req.rendered_prompt + " changed"})
        with pytest.raises(IncompatibleRun, match="changed saved model request"):
            strategy_attempt(
                budget, changed, adapter, owner=key, round_number=1, pre_dispatch=lambda: None
            )
        assert adapter.sends == 1


def test_unresolved_other_call_is_not_reported_as_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with owner(tmp_path / "unknown.sqlite") as budget:
        req = request(budget, LLMStage.GAP_ANALYSIS)
        adapter = Adapter(budget)

        def interrupt(finish: object) -> None:
            raise RuntimeError("interrupted before settlement")

        with monkeypatch.context() as patch:
            patch.setattr(budget, "reconcile", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                budget.dispatch_model(req, owner=uuid4(), round_number=1, provider=adapter)
        with pytest.raises(StrategyFailure) as error:
            strategy_attempt(
                budget,
                req,
                adapter,
                owner=uuid4(),
                round_number=1,
                pre_dispatch=budget.scheduler.check_cancelled,
            )
        assert error.value.reason == "unknown"
        assert adapter.sends == 1 and snapshot(budget).unresolved
