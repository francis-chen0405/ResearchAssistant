"""Cancellation must stop admissions while allowing an in-flight receipt to settle."""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel
from test_v3_budget import Adapter, followup, owner, request, snapshot
from test_v3_handoffs import NOW

from researchassistant.providers.llm import LLMRequest, LLMStage, V2CancellationRequested
from researchassistant.providers.v3_admission import ServiceResult
from researchassistant.providers.v3_budget import BudgetFinish
from researchassistant.storage.run_cancellation import request_run_cancellation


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
