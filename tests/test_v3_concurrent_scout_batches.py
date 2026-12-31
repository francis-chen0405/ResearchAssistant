"""A failed Scout batch must not discard independent sibling decisions."""

from decimal import Decimal
from pathlib import Path
from threading import Event, Lock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_coordinator import capacity, next_round, session
from test_v3_scout import FakeScout

from researchassistant.contracts.research_discovery import ScoutBatch, ScoutDecision, ScoutItem
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.config import ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMRequest
from researchassistant.providers.v3_admission import ServiceResult
from researchassistant.providers.v3_budget import Work
from researchassistant.research.v3_source_flow import SourceFlow


def test_concurrent_scout_failure_preserves_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session(tmp_path / "siblings.db", uuid4()) as (owner, _):
        search = next_round(owner, 1).searches[0]
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [
                            {"url": f"https://example.org/report-{i}", "title": f"Study {i}"}
                            for i in range(18)
                        ],
                    },
                )
            ),
            base_url="https://api.exa.ai",
        )
        page = owner.page(
            search, ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
        ).result()
        work = owner.prepare_scout_pages(((search, page),), capacity=18)
        assert len(work.plan.batches) >= 3
        failed = set(work.plan.batches[1])
        sibling = set(work.plan.batches[2])
        sibling_started = Event()
        failed_started = Event()
        lock = Lock()
        calls = []

        class SplitScout(FakeScout):
            def generate(self, request: LLMRequest) -> ScoutBatch:
                ids = {item.item_id for item in request.input_artifact.candidates}
                with lock:
                    calls.append(ids)
                if ids == failed:
                    failed_started.set()
                    assert sibling_started.wait(10)
                    return super().generate(request).model_copy(update={"run_id": uuid4()})
                if ids == sibling:
                    sibling_started.set()
                    assert failed_started.wait(10)
                return ScoutBatch(
                    run_id=request.run_id,
                    items=tuple(
                        ScoutItem(
                            item_id=item.item_id,
                            decision=ScoutDecision.RETRIEVE
                            if item.item_id in sibling
                            else ScoutDecision.SKIP,
                            rationale="Fixture decision",
                        )
                        for item in request.input_artifact.candidates
                    ),
                )

        def quote(action: Action, index: int, request: ScrapeRequest) -> Work:
            return capacity(owner.budget, 1).capture.model_copy(
                update={
                    "owner": action.action_id,
                    "index": index,
                    "round_number": action.round_number,
                }
            )

        flow = SourceFlow(owner, SplitScout(owner.budget), lambda: None, None, quote)
        captured = []
        monkeypatch.setattr(
            "researchassistant.research.v3_source_flow.prioritize_frontier",
            lambda *args, candidates, **kwargs: tuple(c.item_id for c in candidates),
        )
        monkeypatch.setattr(flow, "_reserve_capture", lambda *_: None)
        monkeypatch.setattr(flow, "_release_failed_capture", lambda *_: None)

        def capture(work: Work, request: ScrapeRequest, target: Target) -> ServiceResult:
            captured.append(request.url)
            return ServiceResult(state="failed", cost_usd=Decimal(0))

        monkeypatch.setattr(flow, "_capture", capture)
        result = flow.process_page(search, page, capacity=18)
        assert result.outcome == "failure"
        urls = {
            item.source_url
            for req in work.requests
            for item in req.input_artifact.candidates
            if item.item_id in sibling
        }
        assert set(captured) == urls
        assert len(captured) == len(urls)
        assert calls.count(failed) == 2
        assert calls.count(sibling) == 1


@pytest.mark.parametrize(("cancel", "last_slot"), [(False, False), (True, False), (False, True)])
def test_late_scout_batch_does_not_block_eligible_capture(
    tmp_path: Path,
    cancel: bool,
    last_slot: bool,
) -> None:
    """A direct first result starts capture while a later direct result is pending."""
    from uuid import uuid5

    from test_v3_discovery_collection import collection_session

    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_discovery import V3ScoutBatch, V3ScoutItem
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig
    from researchassistant.providers.llm import V2CancellationRequested
    from researchassistant.storage.v3_transactions import read_checkpoint

    capture_started = Event()
    late_returned = Event()
    captured = []
    path, rid = tmp_path / "early.db", uuid4()
    with collection_session(
        path, rid, claim_fit=True, parallel=True, capture_limit=1 if last_slot else None
    ) as owner:
        search = next_round(owner, 1).searches[0]
        records = [
            {
                "url": f"https://example.org/report-{i}",
                "title": f"Study {i}",
                "description": (
                    f"Exact Claim was observed in study {i} across sites. "
                    + (
                        "A large representative randomized study confirmed the finding."
                        if i == 1
                        else "A preliminary study measured the finding."
                    )
                ),
            }
            for i in range(8)
        ]
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"costDollars": {"total": 0.007}, "results": records}
                )
            ),
            base_url="https://api.exa.ai",
        )
        page = owner.page(
            search, ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
        ).result()
        work = owner.prepare_scout_pages(((search, page),), capacity=8)
        assert len(work.requests) >= 2
        first = work.requests[0].input_artifact.candidates[0]
        later = next(
            c
            for c in work.requests[1].input_artifact.candidates
            if c.source_url.endswith("report-1")
        )

        class GatedScout(FakeScout):
            def generate(self, request: LLMRequest) -> V3ScoutBatch:
                candidates = request.input_artifact.candidates
                if any(c.item_id == later.item_id for c in candidates):
                    if last_slot:
                        assert not capture_started.is_set()
                    else:
                        assert capture_started.wait(10), "first eligible capture never started"
                    late_returned.set()
                return V3ScoutBatch(
                    run_id=request.run_id,
                    items=tuple(
                        V3ScoutItem(
                            item_id=c.item_id,
                            decision=ScoutDecision.RETRIEVE
                            if c.item_id in {first.item_id, later.item_id}
                            else ScoutDecision.SKIP,
                            rationale="Preliminary direct study"
                            if c.item_id == first.item_id
                            else "Stronger representative direct study",
                            estimate=(
                                (
                                    "contrary"
                                    if c.direction.value == "challenge"
                                    else "likely_direct_support"
                                )
                                if c.item_id in {first.item_id, later.item_id}
                                else "unclear"
                            ),
                            reference_field="snippet"
                            if c.item_id in {first.item_id, later.item_id}
                            else None,
                            reference_text=c.snippet
                            if c.item_id in {first.item_id, later.item_id}
                            else None,
                        )
                        for c in candidates
                    ),
                )

        def fetch(request: httpx.Request) -> httpx.Response:
            captured.append(str(request.url))
            if str(request.url) == first.source_url:
                assert not late_returned.is_set()
                if cancel:
                    owner.budget.scheduler.stop_admission()
                capture_started.set()
            return httpx.Response(404)

        acquisition = WigoloAcquisitionAdapter(
            CaptureConfig(provider_name="fixture"),
            source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
            host_resolver=lambda _: ("93.184.216.34",),
        )

        def quote(action: Action, index: int, request: ScrapeRequest) -> Work:
            base = capacity(owner.budget, 1).capture
            return base.model_copy(
                update={
                    "owner": action.action_id,
                    "index": index,
                    "round_number": action.round_number,
                    "bound": base.bound.model_copy(
                        update={
                            "request_sha256": fingerprint(
                                acquisition.capture_input(request, owner.budget.run.raw_claim)
                            )
                        }
                    ),
                }
            )

        class Selector(FakeScout):
            def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
                self.sends += 1
                assert late_returned.is_set()
                return V2SourceSelectionModelOutput(
                    recommendations=(
                        V2SourceSelectionRecommendation(
                            source_id=later.item_id, rationale="Stronger direct evidence"
                        ),
                    )
                )

        selector = Selector(owner.budget)
        flow = SourceFlow(owner, GatedScout(owner.budget), lambda: selector, acquisition, quote)
        if last_slot:
            result = flow.process_page(search, page, capacity=8)
            assert captured == [later.source_url]
            assert flow.process_page(search, page, capacity=8) == result
            assert captured == [later.source_url] and selector.sends == 1
            assert (
                sum(
                    s.quote.work.stage == "capture"
                    for s in owner.director.checkpoint().budget.starts
                )
                == 1
            )
            return
        if cancel:
            with pytest.raises(V2CancellationRequested):
                flow.process_page(search, page, capacity=8)
            owner.stop("cancelled", "Cancelled during early capture")
        else:
            result = flow.process_page(search, page, capacity=8)
            assert result.outcome == "access"
            assert late_returned.is_set()
            assert captured == [first.source_url, later.source_url]
            starts = owner.director.checkpoint().budget.starts
            assert flow.process_page(search, page, capacity=8) == result
            assert owner.director.checkpoint().budget.starts == starts
            assert captured == [first.source_url, later.source_url]
            early_rank = next(r.rank for r in work.plan.ranks if r.item_id == first.item_id)
            early_plan = uuid5(search.action.action_id, f"capture/{300 + early_rank}")
            with owner.budget._transaction() as (_, replay):
                assert early_plan in replay.budget.plans
                assert not any(pid == early_plan for pid, _ in replay.budget.holds.values())

    if cancel:
        state = read_checkpoint(path, rid)
        assert captured == [first.source_url]
        assert not state.budget.holds and not state.budget.unresolved
        assert len(state.budget.starts) == len(state.budget.finishes)
        assert sum(s.quote.work.stage == "capture" for s in state.budget.starts) == 1
        assert not state.assignments
