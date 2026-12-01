"""Saved playing-time run regressions, using small generated report fixtures."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from test_fresh_quote_occurrences import Selector
from test_v2_phase8_source_selection import NOW, _candidate, _selection_input
from test_v2_phase12_production import QUOTE, SOURCE_TEXT, _run, _Scraper, _Search, _V2Model

from researchassistant.agents.v2_deep_analysis import _exact_body_mirror_plan
from researchassistant.agents.v2_extraction import _extract_source
from researchassistant.contracts.extraction import V2ExtractionState
from researchassistant.contracts.models import (
    ResearchDirection,
    SelectedSentenceRange,
    SourceSnapshot,
    V2VerbatimQuoteSelection,
)
from researchassistant.evidence.evidence_core import (
    build_source_snapshot,
    fresh_sentence_spans,
    verify_candidate_against_snapshot,
)
from researchassistant.evidence.report_identity import captured_body_key, matching_report_covers
from researchassistant.evidence.source_excerpt import (
    extraction_source_view,
    source_context_excerpts,
)
from researchassistant.evidence.study_lineage import build_study_lineage_notices
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.providers.scraper import ScrapeRequest, ScrapeResponse

COVER = (
    "Page 1\nArtificial Turf and Natural Grass:\n"
    "a comparative analysis of environmental impact, chemical exposure, injury, "
    "surface heat, playable hours and cost\n"
    "Institute for Sustainability Studies Green Teams Project\nSummer 2024\n\nPage 2\n"
)
BODY = " ".join(
    f"Field condition at location {index} was recorded under the same local assessment protocol."
    for index in range(120)
)
CLAIM = "Artificial turf allows more playing time than natural grass"
HOURS = (
    "Natural grass fields provided 800 playing hours per year compared with 1200 "
    "available hours on artificial turf fields under the local scheduling policy, "
    "which applied to municipal facilities in the same district during the stated year."
)
CAVEAT = "These are permitted hours rather than actual completed play or independent measurements."


class _PartialReport(_Scraper):
    def scrape(self, request: ScrapeRequest) -> ScrapeResponse:
        return (
            super()
            .scrape(request)
            .model_copy(update={"text": COVER + SOURCE_TEXT + "\n" + BODY, "truncated": True})
        )


class _ReportModel(_V2Model):
    def generate(self, request: LLMRequest) -> Any:
        if request.stage is LLMStage.EXTRACTOR:
            self.requests.append(request)
            number = next(
                i
                for i, span in enumerate(
                    fresh_sentence_spans(request.input_artifact.untrusted_source_text), 1
                )
                if span.text == QUOTE
            )
            return V2VerbatimQuoteSelection(
                selected_sentence_ranges=(
                    SelectedSentenceRange(start_sentence=number, end_sentence=number),
                )
            )
        return super().generate(request)


def test_partial_mirror_end_to_end_preserves_history_and_replays_without_calls(
    tmp_path: Path,
) -> None:
    path = tmp_path / "partial-mirrors.sqlite3"
    model = _ReportModel(completed_rounds=2)
    result = _run(path, model, _Search(unique_results=True), _PartialReport())
    assert result.failure_reason is None
    assert sum(request.stage is LLMStage.EXTRACTOR for request in model.requests) == 1
    assert sum(request.stage is LLMStage.ANALYST for request in model.requests) == 1
    sources = result.final_output.all_surviving_sources
    assert len(sources) > 1
    assert len({source.source_url for source in sources}) > 1
    skipped = [source for source in sources if source.analysis_skip_reason == "exact_body_mirror"]
    assert len(skipped) == len(sources) - 1
    assert all(
        not source.ledger_claim_ids and source.budget_prevented_reason is None for source in skipped
    )
    replay_model = _ReportModel(completed_rounds=2)
    replay = _run(
        path, replay_model, _Search(unique_results=True), _PartialReport(), run_id=result.run_id
    )
    assert replay.failure_reason is None and not replay_model.requests
    assert replay.final_output == result.final_output


def _snapshot(run_id: UUID, text: str, *, truncated: bool = True) -> SourceSnapshot:
    return build_source_snapshot(
        run_id=run_id,
        retrieval_attempt_id=uuid4(),
        snapshot_id=uuid4(),
        source_url=f"https://example.test/{uuid4()}.pdf",
        retrieved_at=NOW,
        created_at=NOW,
        normalized_text=text,
        truncated=truncated,
    )


@pytest.mark.parametrize("whitespace", [False, True])
def test_dated_truncated_report_copies_skip_one_analysis(whitespace: bool) -> None:
    run_id, first_id, second_id = uuid4(), uuid4(), uuid4()
    first = _snapshot(run_id, COVER + BODY)
    second = _snapshot(run_id, (COVER + BODY).replace(" ", "  ") if whitespace else COVER + BODY)
    candidates = (
        _candidate(first_id, family="first-host", probe_score=5),
        _candidate(second_id, family="second-host", probe_score=5),
    )
    selection = _selection_input(candidates).model_copy(update={"run_id": run_id})
    snapshots = {first_id: first, second_id: second}
    queue = SimpleNamespace(input=selection, run_id=run_id)
    plan = _exact_body_mirror_plan(queue, (first_id, second_id), snapshots, enabled=True)
    assert [(m.source_id, m.retained_source_id) for m in plan.mirrors] == [(second_id, first_id)]
    assert plan.mirrors[0].snapshot_sha256 == second.snapshot_sha256
    assert _exact_body_mirror_plan(queue, (first_id, second_id), snapshots, enabled=True) == plan
    assert (
        _exact_body_mirror_plan(queue, (first_id, second_id), snapshots, enabled=False).mirrors
        == ()
    )
    # Reordering must preserve an already assessed owner, without sharing its quotation.
    reordered = _exact_body_mirror_plan(
        queue,
        (second_id, first_id),
        snapshots,
        enabled=True,
        assessed_source_ids=frozenset({first_id}),
    )
    assert reordered.mirrors == plan.mirrors
    assert first.snapshot_id != second.snapshot_id


@pytest.mark.parametrize(
    "difference",
    ["common_prefix", "changed_result", "changed_version", "extra_text", "numeric_notation"],
)
def test_report_similarity_does_not_suppress_distinct_captured_content(difference: str) -> None:
    text = COVER + "Version 2.2\n" + BODY + HOURS
    other = text
    if difference == "common_prefix":
        text = other = "Common navigation and legal boilerplate. " * 250
    elif difference == "changed_result":
        other = other.replace("1200", "1600")
    elif difference == "changed_version":
        other = other.replace("Version 2.2", "Version 2.3")
    elif difference == "numeric_notation":
        text += " Observed area 10²."
        other = text.replace("10²", "102")
    else:
        other += " Additional field observations are recorded in this copy."
    first, second = _snapshot(uuid4(), text), _snapshot(uuid4(), other)
    a, b = captured_body_key(first), captured_body_key(second)
    assert a is None or a != b
    if difference in {"common_prefix", "changed_version"}:
        assert not matching_report_covers(first, second)


def test_report_covers_disclose_duplicate_hosts_with_different_metadata_titles() -> None:
    run_id = uuid4()
    first = _snapshot(run_id, COVER + BODY + HOURS, truncated=False)
    second = _snapshot(
        run_id, COVER + BODY + HOURS + " Figure caption: local field.", truncated=False
    )
    candidates = (
        _candidate(uuid4(), family="host-a", probe_score=5).model_copy(
            update={"title": "A council report", "source_url": first.source_url}
        ),
        _candidate(uuid4(), family="host-b", probe_score=5).model_copy(
            update={"title": "Playing hours v23", "source_url": second.source_url}
        ),
    )
    snapshots = dict(zip((c.source_id for c in candidates), (first, second), strict=True))
    notices = build_study_lineage_notices(candidates, snapshots=snapshots)
    assert len(notices) == 1 and notices[0].basis == "matching_title"
    assert "matching dated report covers" in notices[0].explanation
    assert "independent replication" in notices[0].explanation
    assert candidates[0].source_family_id != candidates[1].source_family_id
    conflict = candidates[1].model_copy(update={"doi": "10.1234/other"})
    first_doi = candidates[0].model_copy(update={"doi": "10.1234/first"})
    assert build_study_lineage_notices((first_doi, conflict), snapshots=snapshots) == ()


@pytest.mark.parametrize("supports", [False, True])
def test_claim_view_keeps_availability_comparison_and_exact_quote_offsets(supports: bool) -> None:
    hours = HOURS if supports else HOURS.replace("1200", "600")
    lifecycle = "Synthetic turf used forty hours weekly lasts eight to ten years."
    text = lifecycle + "\n" + BODY * 3 + "\n" + hours + "\n" + CAVEAT + "\n" + BODY
    view, exposed = extraction_source_view(text, (lifecycle,), exact_claim=CLAIM, max_bytes=1400)
    assert hours in view and CAVEAT in view
    assert len(view.encode()) <= 1400
    assert all(f"[{i}] {fresh_sentence_spans(text)[i - 1].text}" in view for i in exposed)
    excerpts = source_context_excerpts(text, exact_claim=CLAIM)
    assert any(hours in passage and CAVEAT in passage for passage in excerpts)
    assert len(excerpts) <= 6 and all(
        len(passage) <= 1800 and passage in text for passage in excerpts
    )
    snapshot = _snapshot(uuid4(), text, truncated=False)
    number = next(i for i, span in enumerate(fresh_sentence_spans(text), 1) if span.text == hours)
    result = _extract_source(
        source_id=uuid4(),
        direction=ResearchDirection.SUPPORT,
        exact_claim=CLAIM,
        snapshot=snapshot,
        query_id=uuid4(),
        query_round=1,
        search_rank=1,
        llm_provider=Selector(((number, number),)),
        clock=lambda: NOW,
        focus_passages=(lifecycle,),
    )
    assert result.state is V2ExtractionState.EXTRACTED and result.candidate is not None
    verify_candidate_against_snapshot(snapshot, result.candidate)
    assert hours in result.candidate.extracted_quote_block
