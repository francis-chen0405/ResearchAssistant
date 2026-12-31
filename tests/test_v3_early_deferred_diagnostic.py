"""Controlled scheduling comparison; synthetic studies are not quality evidence."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_budget import Adapter
from test_v3_coordinator import capacity, next_round
from test_v3_discovery_collection import collection_session
from test_v3_grouped import judgment
from test_v3_scout import FakeScout

from researchassistant.contracts.research_discovery import ScoutDecision
from researchassistant.contracts.research_selection import (
    V2SourceSelectionModelOutput,
    V2SourceSelectionRecommendation,
)
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_analysis import AnalysisResponse
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_discovery import V3ScoutBatch, V3ScoutItem
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig, ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.providers.v3_budget import Work
from researchassistant.research.v3_source_flow import SourceFlow


def test_matched_early_deferred_capture_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both arms use the same settings and data; only early eligibility differs."""
    import researchassistant.research.v3_source_flow as source_flow

    eligible = source_flow.early_read_eligible

    def exercise(
        early: bool,
    ) -> tuple[str, list[tuple[str, bool]], list[tuple[str, str, str]], int, dict[str, Decimal]]:
        monkeypatch.setattr(
            source_flow, "early_read_eligible", eligible if early else lambda *a, **k: False
        )
        late_finished = Event()
        late_started = Event()
        release_late = Event()
        first_capture = Event()
        captures = []
        with collection_session(
            tmp_path / f"arm-{early}.db", uuid4(), claim_fit=True, parallel=True
        ) as owner:
            search = next_round(owner, 1).searches[0]
            records = [
                {
                    "url": f"https://example.org/study-{i}",
                    "title": f"Original study {i}",
                    "description": f"Exact Claim was measured in controlled study {i} at sites.",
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
            later = work.requests[1].input_artifact.candidates[0]

            class Scout(FakeScout):
                def generate(self, request: LLMRequest) -> V3ScoutBatch:
                    candidates = request.input_artifact.candidates
                    if any(c.item_id == later.item_id for c in candidates):
                        late_started.set()
                        assert release_late.wait(10)
                        late_finished.set()
                    return V3ScoutBatch(
                        run_id=request.run_id,
                        items=tuple(
                            V3ScoutItem(
                                item_id=c.item_id,
                                decision=ScoutDecision.RETRIEVE
                                if c.item_id in {first.item_id, later.item_id}
                                else ScoutDecision.SKIP,
                                rationale="Controlled original study",
                                estimate=(
                                    "contrary"
                                    if c.direction.value == "challenge"
                                    else "likely_direct_support"
                                )
                                if c.item_id in {first.item_id, later.item_id}
                                else "unclear",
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

            class Model(Adapter):
                def generate(
                    self, request: LLMRequest
                ) -> FindingsResponse | AnalysisResponse | V2SourceSelectionModelOutput:
                    self.sends += 1
                    if request.stage == LLMStage.SOURCE_SELECTION:
                        return V2SourceSelectionModelOutput(
                            recommendations=tuple(
                                V2SourceSelectionRecommendation(
                                    source_id=c.item_id, rationale="Original controlled study"
                                )
                                for c in request.input_artifact.candidates
                            )
                        )
                    if request.stage == LLMStage.EXTRACTOR:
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
                        assessments=[
                            dict(judgment(fid), relationship="supports")
                            for fid, _ in request.input_artifact.findings
                        ]
                    )

            html = (
                "<h2>Results</h2><p>Exact Claim measured a 5% effect across participating sites "
                "during the study period, with researchers observing comparable groups "
                "and recording "
                "outcomes for all participants. "
                + "The groups were similar at baseline. " * 50
                + "</p>"
            )

            def fetch(request: httpx.Request) -> httpx.Response:
                captures.append((str(request.url), late_finished.is_set()))
                first_capture.set()
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    content=(
                        html
                        + (
                            f"<p>Independent site {request.url.path} recorded unique "
                            "outcomes for this cohort.</p>" * 70
                        )
                    ).encode(),
                )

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

            model = Model(owner.budget)
            flow = SourceFlow(owner, Scout(owner.budget), lambda: model, acquisition, quote)
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(flow.process_page, search, page, capacity=8)
                try:
                    assert late_started.wait(10)
                    if early:
                        assert first_capture.wait(10)
                finally:
                    release_late.set()
                result = future.result(timeout=20)
            state = owner.director.checkpoint()
            assert not state.budget.holds and not state.budget.unresolved
            supports = sorted(
                (s.group.source.work_id, item.assessment.statement, item.assessment.relationship)
                for s in state.settlements
                for item in s.items
                if item.state == "admitted"
            )
            costs = {
                b.resource: b.spent for b in state.budget.balances if b.resource.endswith("/usd")
            }
            return result.outcome, captures, supports, len(state.budget.starts), costs

    results = [exercise(True), exercise(False)]

    assert results[0][0] == results[1][0] == "settled"
    assert results[0][1][0][1] is False
    assert results[1][1][0][1] is True
    assert len(results[0][1]) == len(results[1][1]) == 2
    assert {url for url, _ in results[0][1]} == {url for url, _ in results[1][1]}
    assert len(results[0][2]) == 2 and results[0][2] == results[1][2]
    assert all(entry[2] == "supports" for entry in results[0][2])
    assert results[0][3] <= results[1][3]
    assert results[0][4].keys() == results[1][4].keys()
    assert all(cost <= results[1][4][key] for key, cost in results[0][4].items())
    for mode, (_, _, _, attempts, costs) in zip(("early", "deferred"), results, strict=True):
        print(mode, "starts", attempts, "known USD", sum(costs.values()))
