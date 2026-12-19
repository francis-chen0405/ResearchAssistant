"""Owned capture settlement, restart, exact locations and tamper rejection."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from test_v3_budget import Plan, owner, service
from test_v3_handoffs import NOW, sample
from test_v3_pdf_capture import _pdf
from test_v3_structure import ruled

from researchassistant.agents.v3_capture import capture_source
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Assignment, mapped_passages
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.research.source_preview import build_capture_windows
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize("structured", [False, True])
def test_checkpoint_reuse_and_map_binding(tmp_path: Path, structured: bool) -> None:
    path = tmp_path / "capture.sqlite"
    run_id = uuid4()
    payload = ruled(6) if structured else _pdf(6, 50)
    calls = []

    def fetch(request: httpx.Request) -> httpx.Response:
        assert b.scheduler.transport_running == 1
        calls.append(request.url)
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=payload)

    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture", max_pdf_pages=2),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url="https://example.org/p.pdf", timeout_seconds=10)
    template = service("capture")
    inputs = adapter.capture_input(request, "Exact Claim")
    work = template.model_copy(
        update={"bound": template.bound.model_copy(update={"request_sha256": fingerprint(inputs)})}
    )
    with owner(path, run_id=run_id) as b:
        history, template_assignment, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        work = work.model_copy(update={"owner": history.actions[0].action_id})
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        result = capture_source(b, work, adapter, request)
        assert b.scheduler.transport_running == 0
        assert result.capture
        s = result.capture.snapshot
        assert s.mapping.extracted_pages == (1, 6)
        assert s.mapping.omissions[0].first_page == 2 and s.mapping.omissions[0].last_page == 5
        spans = mapped_passages(s)
        assert spans[0].page == 1 and spans[-1].page == 6
        before, after = s.mapping.blocks
        with pytest.raises(ValueError, match="boundary"):
            s.verify_span(
                before.end - 5, after.start + 5, s.normalized_text[before.end - 5 : after.start + 5]
            )
        windows = build_capture_windows(s)
        if structured:
            assert windows and len(s.mapping.tables) == 2
            assert s.mapping.tables[1].numeric_context(2, 2).currencies == ("EUR",)
        for window in windows:
            s.mapping.region(
                window.start - len(window.context_before), window.end + len(window.context_after)
            )
        source = template_assignment.source.model_copy(
            update=dict(snapshot_id=s.snapshot_id, snapshot_sha256=s.snapshot_sha256)
        )
        assigned = Assignment.model_validate(
            template_assignment.model_copy(
                update=dict(snapshot=s, source=source, selected=(spans[0], spans[-1]))
            )
        )
        append(path, b.run, assigned, NOW)
        with pytest.raises(ValueError, match="unmapped sentence"):
            Assignment.model_validate(
                assigned.model_copy(update={"selected": (spans[0].model_copy(update={"page": 6}),)})
            )
        swapped = s.mapping.model_copy(update={"sampled": False})
        with pytest.raises(ValueError, match="identity"):
            MappedSnapshot.model_validate(s.model_copy(update={"mapping": swapped}))
    with owner(path, run_id=run_id) as reopened:
        replayed = capture_source(reopened, work, adapter, request)
        assert fingerprint(replayed) == fingerprint(result)
        assert len(calls) == 1
        saved = read_checkpoint(path, run_id)
        assert len(saved.budget.starts) == 1
        assert fingerprint(saved.assignments[0]) == fingerprint(assigned)
        with pytest.raises(ValueError, match="authorized input"):
            capture_source(
                reopened, work, adapter, request.model_copy(update={"timeout_seconds": 1.0})
            )
