"""Real mapped capture, preview, serialized model bounds and restart. Mock HTTP only."""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import test_v3_budget as fixture
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample
from test_v3_passages import CLAIM, relationship_html

from researchassistant.agents.evidence_checkpoint import prepare_v3_early_source
from researchassistant.agents.v2_deep_analysis import prepare_v3_analysis
from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_passages import PassageTask, frozen_request
from researchassistant.common.resources import prompt_resource
from researchassistant.common.retrieval import LocalSearch, retrieval_settings
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
from researchassistant.contracts.model_evidence import V2EvidenceAnalystModelOutput
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_common import IncompatibleRun, fingerprint
from researchassistant.contracts.v3_passages import NumberedInput
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.llm import LLMStage, load_prompt_file, render_stage_prompt
from researchassistant.providers.mimo import _request_payload
from researchassistant.providers.model_choices import v3_option_for
from researchassistant.providers.v3_budget import Plan
from researchassistant.research.source_preview import build_claim_preview
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize("limit,relationship", [(32000, False), (9000, False), (32000, True)])
def test_full_adapter_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int, relationship: bool
) -> None:
    config = settings().model_copy(update={"local_retrieval": retrieval_settings(False)})
    monkeypatch.setattr(fixture, "settings", lambda: config)
    html = "".join(
        f"<h2>Results {i}</h2><p>Exact Claim measured a {i}% effect in Zürich. "
        + ("The sites were similar in both groups at baseline. " * 21)
        + "</p>"
        for i in range(1, 13)
    )
    if relationship:
        html = relationship_html().replace(CLAIM, "Exact Claim")
    path = tmp_path / "test.db"
    run_id = uuid4()
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, headers={"content-type": "text/html"}, content=html.encode()
                )
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with fixture.owner(path, run_id=run_id) as b:
        history, template, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        request = ScrapeRequest(url="https://example.org/report", timeout_seconds=10)
        inputs = adapter.capture_input(request, b.run.raw_claim)
        base = fixture.service("capture")
        work = base.model_copy(
            update={
                "owner": history.actions[0].action_id,
                "bound": base.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        snapshot = capture_source(b, work, adapter, request).capture.snapshot
        source = template.source.model_copy(
            update={
                "snapshot_id": snapshot.snapshot_id,
                "snapshot_sha256": snapshot.snapshot_sha256,
            }
        )
        key = "preview/01"
        preview = build_claim_preview(
            V2PreviewRequest(
                run_id=run_id,
                identity_key=key,
                artifact_id=discovery_id(run_id, "V2PreviewRequest", key),
                exact_claim=b.run.raw_claim,
                direction=template.direction,
                directions=config.directions,
                source_id=source.source_id,
                snapshot_id=source.snapshot_id,
                snapshot_hash=source.snapshot_sha256,
                preview_identity="source-claim-preview-v2",
            ),
            snapshot,
        )
        if not relationship:
            assert preview.relevance_score >= 90
        # Phase 07 owns grouped analysis. Bound an actual downstream template
        # with retained source context, the existing Analyst prompt and schema.
        context = NumberedInput(
            exact_claim=b.run.raw_claim,
            finding_limit=8,
            untrusted_segments=tuple(snapshot.normalized_text.split("\n\n")[:8]),
        )
        prompt = load_prompt_file(
            prompt_resource("v2_evidence_analyst_v9.md"), expected_stage=LLMStage.ANALYST
        )
        downstream = fixture.request(b, LLMStage.ANALYST, source=source.source_id).model_copy(
            update=dict(
                input_artifact=context,
                prompt=prompt,
                requested_output_type=V2EvidenceAnalystModelOutput,
                rendered_prompt=render_stage_prompt(prompt, context, V2EvidenceAnalystModelOutput),
            )
        )
        analyst = b.model_work(downstream, owner=source.source_id, round_number=6)
        task = PassageTask(source, template.origin_ids, analyst, preview=preview, input_limit=limit)
        if relationship:
            task = PassageTask(
                source,
                template.origin_ids,
                analyst,
                terms=("yearly outlay",),
                measurements=("spending per planted hectare",),
                comparisons=("untreated farms",),
                input_limit=limit,
            )
        a, early_request = prepare_v3_early_source(b, task, position=0)
        r = a.retrieval
        assert r.policy == "researchassistant-v3-passages-v2"
        if not relationship:
            assert r.band == "exceptional" and r.slots == 12
        assert r.input_tokens <= limit and r.input_tokens + 8192 + r.downstream_tokens <= 60000
        assert r.status.mode == "keyword" and r.status.reason == "disabled"
        req = frozen_request(b, a)
        payload = _request_payload(
            req, b.routing.configuration_for_stage(req.stage).config, v3_option_for(req.model_alias)
        )
        assert "Zürich" in str(payload) and "sentence_id" in str(payload)
        assert "selected_sentence_ranges" not in str(payload)
        print(
            "passages / adapter input bound / downstream",
            len(r.windows),
            r.input_tokens,
            r.downstream_tokens,
        )
        if relationship:
            assert "fell against untreated farms" in req.rendered_prompt
            assert "under irrigation alone" in req.rendered_prompt
            assert "no decrease" in req.rendered_prompt
            assert "excludes land rent" in req.rendered_prompt
            assert "Smith" not in req.rendered_prompt
            assert "[separate passage]" in req.rendered_prompt
            for span in a.selected:
                snapshot.verify_span(span.start, span.end, span.text)
        elif limit == 32000:
            assert len(r.windows) == 12 and len(req.rendered_prompt.encode()) > 8000
        else:
            assert (
                len(r.windows) < 12 and "whole_windows_trimmed_for_budget_or_context" in r.omissions
            )
        assert len(read_checkpoint(path, run_id).assignments) == 1
    monkeypatch.setattr("researchassistant.common.retrieval._probe", lambda: False)
    with fixture.owner(path, run_id=run_id) as b:
        assert not b.retrieval.fts
        monkeypatch.setattr(LocalSearch, "score", lambda *a: pytest.fail("reranked on restart"))
        saved, final_request = prepare_v3_analysis(b, task)
        assert final_request == early_request
        assert saved == a and frozen_request(b, saved) == req
    changed = config.model_copy(update={"local_retrieval": retrieval_settings(True)})
    monkeypatch.setattr(fixture, "settings", lambda: changed)
    with pytest.raises(IncompatibleRun), fixture.owner(path, run_id=run_id):
        pytest.fail("an incompatible embedding configuration resumed")
