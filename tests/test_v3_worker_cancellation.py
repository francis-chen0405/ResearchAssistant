"""Cancellation must stop admissions while allowing an in-flight receipt to settle."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel
from test_v3_budget import Adapter, followup, owner, request, snapshot
from test_v3_handoffs import NOW

from researchassistant.providers.llm import LLMRequest, LLMStage, V2CancellationRequested
from researchassistant.providers.v3_admission import ServiceResult
from researchassistant.providers.v3_budget import BudgetFinish
from researchassistant.research.v3_failure import record_failure_state
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.run_cancellation import request_run_cancellation
from researchassistant.storage.sqlite_policy import DatabaseBusyError
from researchassistant.storage.v3_worker import lookup


def test_polling_gate_timeout_during_cancellation_then_settlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("researchassistant.storage.v3_worker._STALL_TIMEOUT", 0.1)
    transport_entered, finish_transport = Event(), Event()
    poll_entered, finish_poll = Event(), Event()
    with owner(tmp_path / "poll-cancel.db") as budget:

        class Delayed(Adapter):
            def generate(self, req: LLMRequest) -> BaseModel:
                transport_entered.set()
                assert finish_transport.wait(15)
                return super().generate(req)

        worker = lookup(budget.path, budget.run.run_id)
        assert worker is not None

        def poll(conn: sqlite3.Connection) -> None:
            poll_entered.set()
            assert finish_poll.wait(15)

        adapter = Delayed(budget)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(
                budget.dispatch_model,
                request(budget, LLMStage.PLANNER),
                owner=uuid4(),
                round_number=1,
                provider=adapter,
            )
            try:
                assert transport_entered.wait(5)
                request_run_cancellation(budget.path, budget.run.run_id, requested_at=NOW)
                polling = pool.submit(worker.read, poll)
                assert poll_entered.wait(5)
                try:
                    raise V2CancellationRequested("cancelled")
                except V2CancellationRequested:
                    with pytest.raises(DatabaseBusyError) as caught:
                        with journal.budget_transaction(budget.path, budget.run):
                            pytest.fail("gate unexpectedly available")
                failure = caught.value
            finally:
                finish_poll.set()
                finish_transport.set()
            polling.result(timeout=10)
            pending.result(timeout=10)
        detail, cancelled = record_failure_state(budget, failure)
        assert cancelled
        assert "DatabaseBusyError" in detail and "V2CancellationRequested" in detail
        saved = snapshot(budget)
        assert len(saved.starts) == len(saved.finishes) == adapter.sends == 1
        assert not saved.unresolved


def test_independent_cancel_during_request_allows_settlement(tmp_path: Path) -> None:
    with owner(tmp_path / "cancel.db") as budget:

        class CancellingAdapter(Adapter):
            def generate(self, request: LLMRequest) -> BaseModel:
                request_run_cancellation(budget.path, budget.run.run_id, requested_at=NOW)
                return super().generate(request)

        adapter = CancellingAdapter(budget)
        budget.dispatch_model(
            request(budget, LLMStage.PLANNER),
            owner=uuid4(),
            round_number=1,
            provider=adapter,
        )
        saved = snapshot(budget)
        assert len(saved.starts) == len(saved.finishes) == 1
        assert not saved.unresolved
        assert saved.balance("model/usd").spent > 0
        with pytest.raises(V2CancellationRequested):
            budget.dispatch_model(
                request(budget, LLMStage.PLANNER),
                owner=uuid4(),
                round_number=1,
                provider=adapter,
            )
        assert adapter.sends == 1


def test_known_pre_dispatch_failure_releases_only_new_receipts(tmp_path: Path) -> None:
    class Disconnected(Adapter):
        def generate(self, request: LLMRequest) -> BaseModel:
            raise httpx.ConnectTimeout("connection not established")

    with owner(tmp_path / "dispatch.db") as budget:
        with pytest.raises(httpx.ConnectTimeout):
            budget.dispatch_model(
                request(budget, LLMStage.PLANNER),
                owner=uuid4(),
                round_number=1,
                provider=Disconnected(budget),
            )
        saved = snapshot(budget)
        assert saved.finishes[0].no_dispatch_charge is True
        assert saved.balance("model/calls").committed == 0
        assert saved.balance("model/usd").committed == 0
        assert not saved.unmeasured

        # Receipts written before the marker retain their historical exposure.
        start = budget._reserve(
            budget.model_work(request(budget, LLMStage.PLANNER), owner=uuid4(), round_number=1),
            None,
            uuid4(),
        )
        budget.reconcile(
            BudgetFinish(
                run=budget.run.ref, physical_id=start.physical_id, state="pre_dispatch_failure"
            )
        )
        saved = snapshot(budget)
        assert saved.finishes[-1].no_dispatch_charge is None
        assert saved.balance("model/usd").committed > 0
        assert start.physical_id in saved.unmeasured


def test_known_service_connect_failure_releases_capacity(tmp_path: Path) -> None:
    with owner(tmp_path / "service.db") as budget:
        plan = followup(budget, extra=False).hold
        assert plan
        page = plan.quotes[0].work
        budget.dispatch_service(
            page,
            concrete=lambda: page.bound,
            send=lambda _: ServiceResult(state="pre_dispatch_failure", cost_usd=0),
        )
        saved = snapshot(budget)
        assert saved.finishes[0].no_dispatch_charge is True
        assert saved.balance("provider/openalex/calls").committed == 0
        assert saved.balance("provider/openalex/usd").spent == 0
        with pytest.raises(ValueError, match="no-dispatch"):
            BudgetFinish(
                run=budget.run.ref,
                physical_id=saved.starts[0].physical_id,
                state="unknown",
                no_dispatch_charge=True,
            )
