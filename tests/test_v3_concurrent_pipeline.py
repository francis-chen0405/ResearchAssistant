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
from researchassistant.providers.llm import (
    LLMRequest,
    LLMStage,
    V2CancellationRequested,
)
from researchassistant.providers.v3_admission import Decision
from researchassistant.providers.v3_budget import Plan
from researchassistant.storage.run_cancellation import request_run_cancellation


def test_parallel_plans_cannot_reserve_the_same_last_call(tmp_path: Path) -> None:
    with owner(tmp_path / "plans.db", calls=1) as budget:
        gate = Barrier(2)
        plans = [
            (
                uuid4(),
                Plan(
                    priority="analysis",
                    steps=(work(budget, LLMStage.ANALYST, source=uuid4()),),
                ),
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
                budget.dispatch_model,
                req,
                owner=uuid4(),
                round_number=1,
                provider=adapter,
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


@pytest.mark.parametrize(
    "redirect",
    [
        "",
        "shared",
        "direct-first",
        "redirect-first",
        "failed-direct-first",
        "failed-redirect-first",
    ],
)
def test_later_capture_reaches_analysis_before_earlier_capture_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, redirect: str
) -> None:
    """An independent ready capture must not wait for the first transport."""
    from threading import local

    import httpx
    from pydantic import SecretStr
    from test_v3_coordinator import capacity, session
    from test_v3_grouped import judgment
    from test_v3_scout import FakeScout

    from researchassistant.contracts.scraping import ScrapeRequest
    from researchassistant.contracts.v3_actions import Action
    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.contracts.v3_pursuit import Target
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig, ExaConfig
    from researchassistant.providers.exa import ExaSearchAdapter
    from researchassistant.providers.v3_admission import ServiceResult
    from researchassistant.providers.v3_budget import Work
    from researchassistant.research.v3_source_flow import SourceFlow

    later_analyzed = Event()
    later_returned = Event()
    earlier_returned = Event()
    both_claimed = Barrier(2)
    capture_order: dict[int, str] = {}
    capture_thread = local()

    class Model(Adapter):
        def generate(self, req: LLMRequest) -> FindingsResponse | AnalysisResponse:
            self.sends += 1
            if req.stage == LLMStage.EXTRACTOR:
                return FindingsResponse(
                    candidates=[
                        dict(
                            measurement="effect",
                            period="study period",
                            scope="sites",
                            kind="observed",
                            proposition="The study measured an effect across sites.",
                            primary=dict(sentence_id=2, end_id=2),
                            supporting=None,
                            contextual=None,
                            material=False,
                            pointers=[],
                        )
                    ]
                )
            later_analyzed.set()
            return AnalysisResponse(
                assessments=[judgment(fid) for fid, _ in req.input_artifact.findings]
            )

    with session(tmp_path / "rolling.db", uuid4()) as (owner, _):
        from researchassistant.research.v3_capacity import bounded_model_template

        cap = capacity(owner.budget, 1)
        template = bounded_model_template(
            cap.scout.model_copy(update={"size": 2}),
            max_serialized_input_bytes=max(16000, cap.scout.bound.input_tokens),
        )
        search = (
            owner.advance(cap.model_copy(update={"scout": template, "available": 2}))
            .result()
            .searches[0]
        )
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [
                            {
                                "url": f"https://example.org/report-{i}",
                                "title": f"Study {i}",
                            }
                            for i in range(2)
                        ],
                    },
                )
            ),
            base_url="https://api.exa.ai",
        ) as client:
            page = owner.page(
                search,
                ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client),
            ).result()

        html = (
            "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
            "participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
            + "The groups were similar at baseline. " * 50
            + "</p>"
        )
        acquisition = WigoloAcquisitionAdapter(
            CaptureConfig(provider_name="fixture"),
            source_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: (
                        httpx.Response(302, headers={"location": "https://example.org/shared"})
                        if redirect == "shared" and req.url.path != "/shared"
                        else httpx.Response(
                            302,
                            headers={"location": capture_order[1].removeprefix("url:")},
                        )
                        if redirect.endswith("-first")
                        and str(req.url) == capture_order[0].removeprefix("url:")
                        else httpx.Response(404)
                        if redirect.startswith("failed-") and capture_thread.index == 1
                        else httpx.Response(
                            200,
                            headers={"content-type": "text/html"},
                            content=(html + f"<p>Source {req.url.path}</p>").encode(),
                        )
                    )
                )
            ),
            host_resolver=lambda _: ("93.184.216.34",),
        )

        def quote(action: Action, index: int, req: ScrapeRequest) -> Work:
            base = cap.capture
            return base.model_copy(
                update={
                    "owner": action.action_id,
                    "index": index,
                    "round_number": action.round_number,
                    "bound": base.bound.model_copy(
                        update={
                            "request_sha256": fingerprint(
                                acquisition.capture_input(req, owner.budget.run.raw_claim)
                            )
                        }
                    ),
                }
            )

        model = Model(owner.budget)
        flow = SourceFlow(owner, FakeScout(owner.budget), lambda: model, acquisition, quote)
        capture = flow._capture

        def controlled(work: Work, req: ScrapeRequest, target: Target) -> ServiceResult:
            capture_thread.index = work.index
            capture_order[work.index] = target.aliases[0]
            if redirect.endswith("-first") and not earlier_returned.is_set():
                both_claimed.wait(10)
            if redirect.endswith("redirect-first"):
                if work.index == 1:
                    assert earlier_returned.wait(10)
            elif work.index == 0:
                gate = later_returned if redirect else later_analyzed
                assert gate.wait(10), "later capture never reached its handoff"
            result = capture(work, req, target)
            if work.index == 1:
                later_returned.set()
            else:
                earlier_returned.set()
            return result

        monkeypatch.setattr(flow, "_capture", controlled)
        result = flow.process_page(search, page, capacity=2)
        state = owner.director.checkpoint()
        works = {a.source.source_id: a.source.work_id for a in state.assignments}
        assert result.outcome == "settled"
        expected = [capture_order[0]] if redirect else [capture_order[0], capture_order[1]]
        if redirect.endswith("-first") and not redirect.startswith("failed-"):
            expected = [capture_order[1]]
        assert [works[sid] for sid in result.source_ids] == expected
        assert len(state.settlements) == len(expected)
        assert not state.budget.holds
        assert flow.process_page(search, page, capacity=2) == result
        if redirect.startswith("failed-"):
            from researchassistant.storage import store
            from researchassistant.storage import v3_transactions as journal

            with store.open_read_only_store(owner.budget.path) as reader:
                saved = journal.optional_snapshot(reader, owner.budget.run.run_id)
            replayed = journal.ActiveSnapshot(journal.replay_snapshot(saved))
            for alias in capture_order.values():
                matches = replayed.matches(Target(url=alias.removeprefix("url:")))
                assert [item.source.source_id for item in matches] == list(result.source_ids)
            assert str(state.assignments[0].snapshot.original_url) == capture_order[0].removeprefix(
                "url:"
            )
        assert model.sends == 2 * len(expected)
