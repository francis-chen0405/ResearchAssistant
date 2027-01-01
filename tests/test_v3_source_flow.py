"""Offline source-flow boundary regression."""

from pathlib import Path
from typing import Never
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_coordinator import next_round, session
from test_v3_scout import FakeScout

from researchassistant.agents.v3_group_workers import RollingAnalysis
from researchassistant.contracts.research_discovery import ScoutBatch, ScoutDecision, ScoutItem
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.config import ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMRequest
from researchassistant.providers.v3_admission import ServiceResult
from researchassistant.providers.v3_budget import Work
from researchassistant.research.v3_source_flow import SourceFlow


class SkipScout(FakeScout):
    def generate(self, request: LLMRequest) -> ScoutBatch:
        self.sends += 1
        return ScoutBatch(
            run_id=request.run_id,
            items=tuple(
                ScoutItem(
                    item_id=item.item_id, decision=ScoutDecision.SKIP, rationale="Not relevant"
                )
                for item in request.input_artifact.candidates
            ),
        )


@pytest.mark.parametrize(("size", "calls"), [(1, 1), (8, 2)])
def test_skipped_page_completes_without_capture(tmp_path: Path, size: int, calls: int) -> None:
    with session(tmp_path / "flow.db", uuid4()) as (owner, _):
        opened = next_round(owner, 1)
        search = opened.searches[0]
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [
                            {"url": f"https://example.org/report-{i}", "title": f"Study {i}"}
                            for i in range(size)
                        ],
                    },
                )
            ),
            base_url="https://api.exa.ai",
        )
        adapter = ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
        page = owner.page(search, adapter).result()
        scout = SkipScout(owner.budget)

        def no_capture(*args: object) -> Never:
            raise AssertionError("skip must not capture")

        flow = SourceFlow(owner, scout, no_capture, None, no_capture)
        assert flow.process_page(search, page, capacity=size).outcome == "empty"
        assert scout.sends == calls


def test_invalid_scout_page_settles_without_capture_and_replays(tmp_path: Path) -> None:
    class InvalidScout(FakeScout):
        def generate(self, request: LLMRequest) -> ScoutBatch:
            return super().generate(request).model_copy(update={"run_id": uuid4()})

    with session(tmp_path / "invalid.db", uuid4()) as (owner, _):
        search = next_round(owner, 1).searches[0]
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [{"url": "https://example.org/report", "title": "Study"}],
                    },
                )
            ),
            base_url="https://api.exa.ai",
        )
        page = owner.page(
            search, ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
        ).result()
        scout = InvalidScout(owner.budget)

        def no_capture(*args: object) -> Never:
            raise AssertionError("invalid Scout output must not authorize capture")

        flow = SourceFlow(owner, scout, no_capture, None, no_capture)
        assert flow.process_page(search, page, capacity=1).outcome == "failure"
        assert flow.process_page(search, page, capacity=1).outcome == "failure"
        assert scout.sends == 2


@pytest.mark.parametrize(
    "count,denied,failed,mixed,reverse,conflict",
    [
        (1, False, 0, False, False, False),
        (2, False, 0, False, False, False),
        (2, False, 0, False, False, True),
        (2, False, 0, False, True, False),
        (2, True, 0, False, False, False),
        (2, False, 1, False, False, False),
        (2, False, 2, False, False, False),
        (2, False, 0, True, False, False),
    ],
)
def test_page_capture_analysis_and_replay(
    tmp_path: Path,
    count: int,
    denied: bool,
    failed: int,
    mixed: bool,
    reverse: bool,
    conflict: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from threading import Event, Lock

    from test_v3_budget import Adapter
    from test_v3_coordinator import capacity
    from test_v3_grouped import judgment

    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig
    from researchassistant.providers.llm import LLMStage

    overlap = (
        count == 2 and not denied and not failed and not mixed and not reverse and not conflict
    )
    capture_lock = Lock()
    second_capture = Event()
    first_extraction = Event()
    second_finished = Event()
    work_indices: dict[str, int] = {}
    work_order: dict[int, str] = {}

    class EmptyExtractor(Adapter):
        def generate(self, request: LLMRequest) -> FindingsResponse | AnalysisResponse:
            self.sends += 1
            if request.stage == LLMStage.EXTRACTOR:
                first_extraction.set()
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
            return AnalysisResponse(
                assessments=[judgment(fid) for fid, _ in request.input_artifact.findings]
            )

    class MaybeAndSkipScout(FakeScout):
        def generate(self, request: LLMRequest) -> ScoutBatch:
            self.sends += 1
            return ScoutBatch(
                run_id=request.run_id,
                items=tuple(
                    ScoutItem(
                        item_id=item.item_id,
                        decision=ScoutDecision.MAYBE if i == 0 else ScoutDecision.SKIP,
                        rationale="Needs source inspection" if i == 0 else "Not relevant",
                    )
                    for i, item in enumerate(request.input_artifact.candidates)
                ),
            )

    run_id = uuid4()
    with session(tmp_path / "capture.db", run_id) as (owner, _):
        from researchassistant.research.v3_capacity import bounded_model_template

        cap = capacity(owner.budget, 1)
        scout_template = bounded_model_template(
            cap.scout.model_copy(update={"size": count}),
            max_serialized_input_bytes=max(16000, cap.scout.bound.input_tokens),
        )
        opened = owner.advance(
            cap.model_copy(update={"scout": scout_template, "available": count})
        ).result()
        search = opened.searches[0]
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [
                            {"url": f"https://example.org/report-{i}", "title": f"Study {i}"}
                            for i in range(count)
                        ],
                    },
                )
            ),
            base_url="https://api.exa.ai",
        )
        page = owner.page(
            search, ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
        ).result()
        html = (
            "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
            "participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
            + "The groups were similar at baseline. " * 50
            + "</p>"
        )
        captures = []

        def fetch(req: httpx.Request) -> httpx.Response:
            with capture_lock:
                captures.append(req)
            if failed and work_indices[str(req.url)] == failed - 1:
                return httpx.Response(403 if failed == 1 else 404)
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                content=(html + f"<p>Source {req.url.path}</p>").encode(),
            )

        acquisition = WigoloAcquisitionAdapter(
            CaptureConfig(provider_name="fixture"),
            source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
            host_resolver=lambda _: ("93.184.216.34",),
        )

        def quote(action: Action, index: int, request: ScrapeRequest) -> Work:
            work_indices[str(request.url)] = index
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

        scout = MaybeAndSkipScout(owner.budget) if mixed else FakeScout(owner.budget)
        model = EmptyExtractor(owner.budget)
        flow = SourceFlow(owner, scout, lambda: model, acquisition, quote)
        if conflict:
            from researchassistant.storage.v3_pursuits import AliasConflict

            existing_source = flow._existing_source

            def conflicting_source(target: Target, **kwargs: object) -> Assignment | None:
                if target.url and target.url.endswith("/report-0"):
                    raise AliasConflict("ambiguous alias bridge")
                return existing_source(target, **kwargs)

            monkeypatch.setattr(flow, "_existing_source", conflicting_source)
        if overlap or reverse:
            capture = flow._capture

            def controlled_capture(
                work: Work, request: ScrapeRequest, target: Target
            ) -> ServiceResult:
                work_order[work.index] = target.aliases[0]
                if overlap and work.index == 0:
                    assert second_capture.wait(10), "capture workers did not overlap"
                if overlap and work.index == 1:
                    second_capture.set()
                    assert first_extraction.wait(10), "extraction did not overlap capture"
                if reverse and work.index == 0:
                    assert second_finished.wait(10), "later capture did not finish first"
                result = capture(work, request, target)
                if reverse and work.index == 1:
                    second_finished.set()
                return result

            monkeypatch.setattr(flow, "_capture", controlled_capture)
        from researchassistant.research import v3_source_flow

        submitted: list[Assignment] = []
        submit = v3_source_flow.RollingAnalysis.submit

        def record_submission(rolling: RollingAnalysis, assignment: Assignment) -> None:
            submitted.append(assignment)
            submit(rolling, assignment)

        monkeypatch.setattr(v3_source_flow.RollingAnalysis, "submit", record_submission)
        if denied:
            from decimal import Decimal

            from researchassistant.providers.v3_admission import AdmissionDenied
            from researchassistant.providers.v3_budget import Shortfall

            reserve = flow._reserve_capture

            def limited(work: Work, work_id: str) -> None:
                if work.index == 1:
                    raise AdmissionDenied(
                        Shortfall(
                            resource="model/tokens",
                            reason="limit",
                            required=Decimal(1),
                            available=Decimal(0),
                            held=Decimal(0),
                            committed=Decimal(1),
                        )
                    )
                reserve(work, work_id)

            monkeypatch.setattr(flow, "_reserve_capture", limited)
        expected = count - int(denied) - int(bool(failed)) - int(mixed) - int(conflict)
        first = flow.process_page(search, page, capacity=count)
        assert first.outcome == "settled" and len(first.source_ids) == expected
        assert len(set(first.source_ids)) == expected
        assert len(submitted) == expected
        if reverse:
            works = {a.source.source_id: a.source.work_id for a in submitted}
            assert [works[s] for s in first.source_ids] == [work_order[0], work_order[1]]
        assignment = owner.director.checkpoint().assignments[0]
        assert assignment.retrieval
        assert assignment.retrieval.inputs.query_ids == (search.action.action_id,)
        assert assignment.retrieval.inputs.conceptual_query_ids == (
            search.compiled.conceptual_query.artifact_id,
        )
        assert assignment.retrieval.inputs.terms == ("direct evidence",)
        target = Target(url=assignment.source.work_id.removeprefix("url:"))
        assert flow._existing_source(target) == assignment
        assert flow.process_page(search, page, capacity=count) == first
        assert len(captures) == expected + int(bool(failed)) and scout.sends == 1
        if mixed:
            assert len(captures) == 1
            assert len(owner.director.checkpoint().assignments) == 1
        assert model.sends == 2 * expected
        assert owner.director.checkpoint().settlements
        from researchassistant.providers.v3_budget import BudgetRebind, BudgetRelease

        with owner.budget._transaction() as (_, replay):
            rebinds = [e for e in replay.events.values() if isinstance(e, BudgetRebind)]
            assert len(rebinds) == int(failed != 1)
            for transferred in rebinds:
                assert transferred.source.source_id == first.source_ids[0]
                assert all(key in replay.budget.closed for key in transferred.keys)
                assert all(key not in replay.budget.holds for key in transferred.keys)
            if failed == 2:
                assert any(
                    isinstance(e, BudgetRelease) and e.reason == "capture_failed"
                    for e in replay.events.values()
                )

    with session(tmp_path / "capture.db", run_id) as (owner, _):
        scout = FakeScout(owner.budget)
        model = EmptyExtractor(owner.budget)
        flow = SourceFlow(owner, scout, lambda: model, acquisition, quote)
        if not denied and not conflict:
            assert flow.process_page(search, page, capacity=count) == first
            assert scout.sends == model.sends == 0
            assert len(captures) == count - int(mixed)


def test_claim_fit_first_capture_reservation_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One affordable read. The selector recommends the denial for diversity."""
    from uuid import UUID

    from test_v3_coordinator import capacity
    from test_v3_discovery_collection import collection_session

    from researchassistant.agents import v3_selection
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )
    from researchassistant.contracts.v3_discovery import V3ScoutBatch, V3ScoutItem
    from researchassistant.research import v3_source_flow
    from researchassistant.research.v3_capacity import bounded_model_template
    from researchassistant.storage.v3_rows import screening

    denial = "The panel found that Exact Claim did not hold."
    support = "The panel found that Exact Claim held."
    records = [
        {"url": f"https://example.org/{i}", "title": f"Panel report {i}", "description": text}
        for i, text in enumerate((denial, support, None))
    ]

    class Scout(FakeScout):
        def generate(self, request: LLMRequest) -> V3ScoutBatch:
            self.sends += 1
            assert request.requested_output_type is V3ScoutBatch
            candidates = request.input_artifact.candidates
            assert len(candidates) == 3
            items = []
            for candidate in candidates:
                i = int(candidate.source_url.rsplit("/", 1)[1])
                text = records[i]["description"]
                assert not text or text in candidate.snippet
                items.append(
                    V3ScoutItem(
                        item_id=candidate.item_id,
                        decision=ScoutDecision.RETRIEVE if text else ScoutDecision.MAYBE,
                        rationale=("Panel denial", "Panel confirmation", "Title only")[i],
                        estimate=("contrary", "likely_direct_support", "unclear")[i],
                        reference_field="snippet" if text else None,
                        reference_text=text,
                    )
                )
            return V3ScoutBatch(run_id=request.run_id, items=tuple(items))

    class Selector(FakeScout):
        def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
            self.sends += 1
            assert support in request.rendered_prompt and denial in request.rendered_prompt
            opposite = next(
                c for c in request.input_artifact.candidates if c.source_url.endswith("/0")
            )
            return V2SourceSelectionModelOutput(
                recommendations=(
                    V2SourceSelectionRecommendation(
                        source_id=opposite.item_id, rationale="Diversity"
                    ),
                )
            )

    class StopBeforeTransport(Exception):
        pass

    with collection_session(tmp_path / "fit.db", uuid4(), claim_fit=True) as owner:
        cap = capacity(owner.budget, 1)
        template = bounded_model_template(
            cap.scout.model_copy(update={"size": 3}),
            max_serialized_input_bytes=max(24000, cap.scout.bound.input_tokens),
        )
        search = (
            owner.advance(cap.model_copy(update={"scout": template, "available": 3}))
            .result()
            .searches[0]
        )
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"costDollars": {"total": 0.007}, "results": [*records, records[1]]}
                )
            ),
            base_url="https://api.exa.ai",
        ) as client:
            page = owner.page(
                search, ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
            ).result()
        scout, selector = Scout(owner.budget), Selector(owner.budget)
        urls = {}

        def quote(action: Action, index: int, request: ScrapeRequest) -> Work:
            urls[index] = str(request.url)
            return cap.capture.model_copy(
                update={"owner": action.action_id, "index": index, "round_number": 1}
            )

        flow = SourceFlow(owner, scout, lambda: selector, None, quote)

        def check_order(*args: object, **kwargs: object) -> tuple[UUID, ...]:
            order = v3_selection.prioritize_frontier(*args, **kwargs)
            by_id = {c.item_id: c.source_url for c in kwargs["candidates"]}
            assert [by_id[key] for key in order] == [records[i]["url"] for i in (1, 2, 0)]
            return order

        monkeypatch.setattr(v3_source_flow, "prioritize_frontier", check_order)

        def first_slot(work: Work, work_id: str) -> Never:
            assert urls[work.index] == records[1]["url"]
            raise StopBeforeTransport

        monkeypatch.setattr(
            v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups))
        )
        monkeypatch.setattr(flow, "_reserve_capture", first_slot)
        for _ in range(2):
            with pytest.raises(StopBeforeTransport):
                flow.process_page(search, page, capacity=3)
        assert scout.sends == selector.sends == 1
        assert sorted(screening(owner.director.checkpoint()).values()) == [
            "maybe",
            "retrieve",
            "retrieve",
        ]


@pytest.mark.parametrize("tie", [False, True])
def test_after_early_selector_only_skips_an_invariant_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tie: bool
) -> None:
    from test_v3_budget import pair
    from test_v3_discovery_collection import collection_session

    from researchassistant.agents import v3_selection
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )
    from researchassistant.contracts.v3_discovery import V3ScoutItem

    with collection_session(tmp_path / "remaining.db", uuid4(), claim_fit=True) as owner:
        budget = owner.budget
        candidates = tuple(
            ScoutCandidate(
                item_id=uuid4(),
                direction="support",
                source_url=f"https://example.org/{i}",
                snippet="The panel found the effect.",
            )
            for i in range(2)
        )
        assessments = {
            c.item_id: V3ScoutItem(
                item_id=c.item_id,
                decision="retrieve",
                rationale="Panel evidence",
                estimate="likely_direct_support" if i == 0 or tie else "contrary",
                reference_field="snippet",
                reference_text=c.snippet,
            )
            for i, c in enumerate(candidates)
        }

        class Selector(FakeScout):
            def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
                self.sends += 1
                return V2SourceSelectionModelOutput(
                    recommendations=(
                        V2SourceSelectionRecommendation(
                            source_id=candidates[1].item_id, rationale="Stronger"
                        ),
                    )
                )

        selector = Selector(budget)
        monkeypatch.setattr(
            v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups))
        )
        args = dict(
            action_id=uuid4(),
            round_number=1,
            candidates=candidates,
            assessments=assessments,
            steps=tuple(pair(budget) for _ in candidates),
            gaps=(),
            provider=selector,
            limit=1,
            after_early=True,
        )
        order = v3_selection.prioritize_frontier(budget, **args)
        assert order[0] == candidates[int(tie)].item_id
        assert v3_selection.prioritize_frontier(budget, **args) == order
        assert selector.sends == int(tie)
