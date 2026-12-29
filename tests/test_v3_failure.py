"""Unexpected failures retain only safe call-site metadata and existing exposure."""

from pathlib import Path
from uuid import uuid4

from researchassistant.contracts.v3_transition import Stopping
from researchassistant.research.v3_failure import failure_detail, record_failure
from researchassistant.storage import v3_transactions as journal

from test_v3_coordinator import next_round, session


def test_failure_is_durable_without_exception_contents_or_releasing_holds(tmp_path: Path) -> None:
    with session(tmp_path / "failure.db", uuid4()) as (owner, _):
        next_round(owner, 1)
        budget = owner.budget
        before = journal.read_checkpoint(budget.path, budget.run.run_id).budget
        try:
            raise ValueError("private source text and credential")
        except ValueError as exc:
            detail = record_failure(budget, exc)
            assert detail == failure_detail(exc)
            assert record_failure(budget, exc) == detail
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        stop = next(e for e in state.rounds if isinstance(e, Stopping))
        assert stop.reason == "invalid"
        assert stop.detail == detail
        assert "ValueError" in detail
        assert "private" not in detail
        assert state.budget == before
