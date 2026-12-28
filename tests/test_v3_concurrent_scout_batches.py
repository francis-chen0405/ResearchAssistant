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
