"""Malformed extraction children do not erase independently bound siblings."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_findings import Responses, proposals, report

from researchassistant.agents.v3_analysis import prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.contracts.v3_findings import FindingsResponse


def test_malformed_child_preserves_original_passage_for_analyst(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with report(tmp_path / "malformed.db", monkeypatch, uuid4()) as (budget, assignment):
        item = proposals(assignment)[0]
        # The tuple is the encoded representation retained by the response model.
        first = FindingsResponse(candidates=(json.dumps(item), "{"))
        provider = Responses([first, FindingsResponse(candidates=[None, None])])

        extraction = extract(budget, assignment, provider)

        assert len(extraction.candidates) == 1
        assert any(
            issue.index == 1 and issue.reason == "invalid_child" for issue in extraction.issues
        )
        assert len(provider.requests) == 2
        assert extract(budget, assignment, provider) == extraction
        assert len(provider.requests) == 2

        task = prepare_groups(budget, assignment, extraction)[0]
        finding = task.request.input_artifact.findings[0][1]
        location = finding.quotes[0].location
        assert location.text == assignment.snapshot.normalized_text[location.start : location.end]
        assert finding == extraction.candidates[0]
        nearby = task.request.input_artifact.nearby_passages
        assert nearby and all(p in assignment.selected for p in nearby)
        assert sum(len(p.model_dump_json().encode()) for p in nearby) <= 2048
