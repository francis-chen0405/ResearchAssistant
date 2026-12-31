"""Unexpected failures retain only safe call-site metadata and existing exposure."""

from pathlib import Path
from uuid import uuid4

from test_v3_budget import request
from test_v3_coordinator import next_round, session

from researchassistant.contracts.v3_transition import Stopping
from researchassistant.providers.llm import LLMStage, V2CancellationRequested
from researchassistant.research.v3_failure import (
    failure_detail,
    record_failure,
    record_failure_state,
)
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.sqlite_policy import DatabaseBusyError


def _busy_cleanup() -> None:
    raise DatabaseBusyError("private cleanup context")


def test_failure_detail_preserves_cancellation_context_without_messages() -> None:
    try:
        try:
            raise V2CancellationRequested("private cancellation context")
        except V2CancellationRequested:
            _busy_cleanup()
    except DatabaseBusyError as exc:
        detail = failure_detail(exc)
    assert "DatabaseBusyError at " in detail
    assert "while handling V2CancellationRequested at " in detail
    assert "private" not in detail


def test_failure_detail_respects_suppressed_context() -> None:
    try:
        try:
            raise ValueError("private")
        except ValueError:
            raise RuntimeError("private") from None
    except RuntimeError as exc:
        detail = failure_detail(exc)
    assert "RuntimeError at " in detail
    assert "ValueError" not in detail
    assert "private" not in detail


def test_unresolved_receipt_takes_precedence_over_cancel_cleanup(tmp_path: Path) -> None:
    with session(tmp_path / "unknown.db", uuid4()) as (owner, _):
        budget = owner.budget
        budget._reserve(
            budget.model_work(request(budget, LLMStage.PLANNER), owner=uuid4(), round_number=1),
            None,
            uuid4(),
        )
        try:
            try:
                raise V2CancellationRequested("private")
            except V2CancellationRequested:
                _busy_cleanup()
        except DatabaseBusyError as exc:
            _, cancelled = record_failure_state(budget, exc)
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        stop = next(e for e in state.rounds if isinstance(e, Stopping))
        assert not cancelled
        assert stop.reason == "unknown"
        assert state.budget.unresolved


def test_other_failure_during_cancellation_remains_failure(tmp_path: Path) -> None:
    with session(tmp_path / "genuine.db", uuid4()) as (owner, _):
        budget = owner.budget
        try:
            try:
                raise V2CancellationRequested("private")
            except V2CancellationRequested as exc:
                raise ValueError("private") from exc
        except ValueError as exc:
            _, cancelled = record_failure_state(budget, exc)
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        stop = next(e for e in state.rounds if isinstance(e, Stopping))
        assert not cancelled
        assert stop.reason == "invalid"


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
