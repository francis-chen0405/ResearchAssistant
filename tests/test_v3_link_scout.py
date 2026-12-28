"""Linked Scout input retains a direction without fabricated query provenance."""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import test_v3_budget as fixture
from pydantic import BaseModel
from test_v3_findings import report
from test_v3_handoffs import run, sample
from test_v3_scout import FakeScout

from researchassistant.agents.v3_discovery import scout_batch
from researchassistant.agents.v3_link_scout import (
    capture_link,
    linked_scout_input,
    prepare_link_scout,
)
from researchassistant.contracts.research_discovery import (
    ScoutBatch,
    ScoutCandidate,
    ScoutDecision,
    ScoutItem,
)
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.llm import LLMRequest
from researchassistant.providers.v3_budget import Plan
from researchassistant.research.v3_pursuits import investigate
from researchassistant.storage.v3_transactions import read_checkpoint


def test_link_input_uses_existing_scout_shape() -> None:
    value = run()
    history, _, _ = sample(value)
    link = history.actions[1]
    candidate = ScoutCandidate(
        item_id=uuid4(),
        direction=link.direction,
        source_url="https://example.org/original",
        title="Original study",
    )
    request = linked_scout_input(link, value.settings.directions, value.raw_claim, (candidate,))
    assert request.candidates == (candidate,)
    assert "query" not in request.model_dump()
    with pytest.raises(ValueError, match="citation or trace"):
        linked_scout_input(
            history.actions[0], value.settings.directions, value.raw_claim, (candidate,)
        )
    with pytest.raises(ValueError, match="one to six"):
        linked_scout_input(link, value.settings.directions, value.raw_claim, (candidate,) * 7)


@pytest.mark.parametrize(
    "decision", [ScoutDecision.RETRIEVE, ScoutDecision.MAYBE, ScoutDecision.SKIP]
)
def test_link_scout_capture_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: ScoutDecision
) -> None:
    class DecisionScout(FakeScout):
        def generate(self, request: LLMRequest) -> BaseModel:
            self.sends += 1
            return ScoutBatch(
                run_id=request.run_id,
                items=tuple(
                    ScoutItem(item_id=item.item_id, decision=decision, rationale="Fixture decision")
                    for item in request.input_artifact.candidates
                ),
            )

    path, run_id = tmp_path / "link.db", uuid4()
    calls = []

    def fetch(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<h1>Results</h1><p>" + "Study outcome was 10 percent. " * 50 + "</p>",
        )

    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url="https://example.org/original", timeout_seconds=10)
    html = "".join(
        f'<h2>Results {i}</h2><p>According to <a href="{request.url}">the study</a>, '
        f"Exact Claim measured a {i}% effect in Zürich across the participating sites during "
        "the complete study period, with researchers observing comparable groups and "
        "carefully recording outcomes for all participants. "
        + ("The sites were similar in both groups at baseline. " * 21)
        + "</p>"
        for i in range(1, 13)
    )
    with report(path, monkeypatch, run_id, html=html) as (b, assignment):
        links = investigate(b, assignment.source.source_id)
        (pursuit,) = (p for p in links if p.action)
        assert pursuit.action and pursuit.target.location == request.url
        assert sum(p.debit for p in links) == 2
        assert {p.relation for p in read_checkpoint(path, run_id).pursuits} == {"cited", "original"}
    with fixture.owner(path, run_id=run_id) as b:
        scout = prepare_link_scout(b, pursuit)
        base = fixture.service("capture")
        work = base.model_copy(
            update={
                "owner": pursuit.action.action_id,
                "bound": base.bound.model_copy(
                    update={
                        "request_sha256": fingerprint(
                            adapter.capture_input(request, b.run.raw_claim)
                        )
                    }
                ),
            }
        )
        with pytest.raises(ValueError, match="settled Scout"):
            capture_link(b, pursuit, work, adapter, request)
        fake = DecisionScout(b)
        scout_batch(b, scout, 0, fake)
        if decision == ScoutDecision.SKIP:
            with pytest.raises(ValueError, match="settled Scout"):
                capture_link(b, pursuit, work, adapter, request)
            assert not calls
            return
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        first = capture_link(b, pursuit, work, adapter, request)
        assert first.capture
    with fixture.owner(path, run_id=run_id) as b:
        replay = capture_link(b, pursuit, work, adapter, request)
        assert fingerprint(replay) == fingerprint(first)
        assert len(calls) == 1
