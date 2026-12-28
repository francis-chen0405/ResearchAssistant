"""Concurrent admission and cancellation at the physical transport boundary."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel
from test_v3_budget import Adapter, owner, request, snapshot, work
from test_v3_handoffs import NOW

from researchassistant.agents.v3_strategy_attempt import strategy_attempt
from researchassistant.providers.llm import LLMRequest, LLMStage, V2CancellationRequested
from researchassistant.providers.v3_admission import Decision
from researchassistant.providers.v3_budget import Plan
from researchassistant.storage.run_cancellation import request_run_cancellation


def test_parallel_plans_cannot_reserve_the_same_last_call(tmp_path: Path) -> None:
    with owner(tmp_path / "plans.db", calls=1) as budget:
        gate = Barrier(2)
        plans = [
            (
                uuid4(),
                Plan(priority="analysis", steps=(work(budget, LLMStage.ANALYST, source=uuid4()),)),
            )
            for _ in range(2)
        ]

        def reserve(entry: tuple[UUID, Plan]) -> Decision:
            plan_id, plan = entry
            gate.wait(timeout=5)
            return budget.choose((plan,), plan_id=plan_id)

        with ThreadPoolExecutor(2) as pool:
            decisions = list(pool.map(reserve, plans))
        assert sum(d.hold is not None for d in decisions) == 1
        winner = next(i for i, d in enumerate(decisions) if d.hold)
        plan_id, plan = plans[winner]
        assert budget.choose((plan,), plan_id=plan_id).replayed
        state = snapshot(budget)
        assert state.balance("model/calls").held == 1
        assert not state.starts


def test_duplicate_inflight_send_is_rejected_then_replayed(tmp_path: Path) -> None:
    entered, finish = Event(), Event()
    with owner(tmp_path / "duplicate.db") as budget:

        class Blocked(Adapter):
            def generate(self, req: LLMRequest) -> BaseModel:
                entered.set()
                assert finish.wait(5)
                return super().generate(req)

        adapter, key = Blocked(budget), uuid4()
        req = request(budget, LLMStage.GAP_ANALYSIS)
        req = req.model_copy(update={"requested_output_type": type(req.input_artifact)})
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(
                strategy_attempt,
                budget,
                req,
                adapter,
                owner=key,
                round_number=1,
                pre_dispatch=budget.scheduler.check_cancelled,
            )
            assert entered.wait(5)
            try:
                with pytest.raises(ValueError, match="already started"):
                    budget.dispatch_model(req, owner=key, round_number=1, provider=adapter)
            finally:
                finish.set()
            result = first.result(5)
        replay = strategy_attempt(
            budget,
            req,
            adapter,
            owner=key,
            round_number=1,
            pre_dispatch=lambda: pytest.fail("unexpected transport"),
        )
        assert replay == result
        state = snapshot(budget)
        assert adapter.sends == len(state.starts) == len(state.finishes) == 1
        assert not state.unresolved


def test_cancel_during_transport_settles_and_blocks_new_work(tmp_path: Path) -> None:
    entered, finish = Event(), Event()
    with owner(tmp_path / "cancel.db") as budget:

        class Blocked(Adapter):
            def generate(self, req: LLMRequest) -> BaseModel:
                entered.set()
                assert finish.wait(5)
                return super().generate(req)

        adapter = Blocked(budget)
        req = request(budget, LLMStage.PLANNER)
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(
                budget.dispatch_model, req, owner=uuid4(), round_number=1, provider=adapter
            )
            assert entered.wait(5)
            try:
                request_run_cancellation(budget.path, budget.run.run_id, requested_at=NOW)
                with pytest.raises(V2CancellationRequested):
                    budget.dispatch_model(req, owner=uuid4(), round_number=1, provider=adapter)
            finally:
                finish.set()
            first.result(5)
        state = snapshot(budget)
        assert adapter.sends == len(state.starts) == len(state.finishes) == 1
        assert not state.unresolved and state.balance("model/usd").spent > 0
