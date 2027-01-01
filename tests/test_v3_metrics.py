"""Progress counts use the same validated evidence snapshot."""

from pathlib import Path

import pytest
from pydantic import BaseModel
from test_v3_handoffs import run

from researchassistant.storage.v3_checkpoint import Replay
from researchassistant.storage.v3_metrics import metrics
from researchassistant.storage.v3_projection import validated


def test_empty_checkpoint_and_stale_projection() -> None:
    state = Replay(run()).checkpoint()
    view = validated(state)
    result = metrics(state, view)
    assert result.rounds == result.actions == result.admitted_findings == 0
    assert result.screened_references is None and result.confirmed_studies is None
    assert result.unresolved_gap_ids is None and result.stop is None
    assert result.budget.balances
    with pytest.raises(ValueError, match="projection"):
        metrics(state, view.model_copy(update={"revision": view.revision + 1}))


def test_partial_evidence_and_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import uuid4

    from test_v3_findings import proposals, report
    from test_v3_grouped import Analyst

    from researchassistant.agents.v3_analysis import prepare_groups
    from researchassistant.agents.v3_extraction import extract
    from researchassistant.agents.v3_group_workers import run_group
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.storage.v3_transactions import read_checkpoint

    path = tmp_path / "data.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (owner, assignment):
        model = Analyst([FindingsResponse(candidates=proposals(assignment)[:6])])
        extraction = extract(owner, assignment, model)
        _, second = prepare_groups(owner, assignment, extraction)
        run_group(owner, second, model)
        state = read_checkpoint(path, rid)
        result = metrics(state, validated(state))
        assert result.admitted_findings == 3
        assert result.sources_with_valid_candidates == 1
        assert result.withheld_findings == 0
        assert result.capture_attempts == sum(
            s.quote.work.stage == "capture" for s in state.budget.starts
        )
        assert result.unusable_captures == 0
        assert result.analyzed_sources == 1
        assert result.pending_groups == 1
        assert result.quotes > 0
        assert result.physical_attempts == len(state.budget.starts)
        assert result.budget.unresolved == state.budget.unresolved
        assert result.budget.unmeasured == state.budget.unmeasured
        for actual, saved in zip(result.budget.balances, state.budget.balances, strict=True):
            for field in type(actual).model_fields:
                assert getattr(actual, field) == getattr(saved, field)


@pytest.mark.parametrize("assessed", [False, True])
def test_analyzed_sources_include_valid_withheld_assessments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, assessed: bool
) -> None:
    import json
    from uuid import uuid4

    from test_v3_findings import proposals, report
    from test_v3_grouped import Analyst

    from researchassistant.agents.v3_analysis import prepare_groups
    from researchassistant.agents.v3_extraction import extract
    from researchassistant.agents.v3_group_workers import run_group
    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.providers.llm import LLMRequest, LLMStage
    from researchassistant.storage.v3_transactions import read_checkpoint

    class WithheldAnalyst(Analyst):
        def generate(self, request: LLMRequest) -> BaseModel:
            output = super().generate(request)
            if request.stage == LLMStage.EXTRACTOR:
                return output
            if not assessed:
                return AnalysisResponse(assessments=[])
            values = [json.loads(raw) for raw in output.assessments]
            for value in values:
                value["axes"]["evidence_quality"] = 1
            return AnalysisResponse(assessments=values)

    path, rid = tmp_path / "withheld.db", uuid4()
    with report(path, monkeypatch, rid) as (owner, assignment):
        model = WithheldAnalyst([FindingsResponse(candidates=proposals(assignment)[:3])])
        extraction = extract(owner, assignment, model)
        (group,) = prepare_groups(owner, assignment, extraction)
        run_group(owner, group, model)
        state = read_checkpoint(path, rid)
        result = metrics(state, validated(state))
        assert result.admitted_findings == 0
        assert result.analyzed_sources == int(assessed)
        assert result.sources_with_valid_candidates == 1
        assert result.withheld_findings == 3


def test_timeline_rounds_resume_and_settlement(tmp_path: Path) -> None:
    from uuid import uuid4

    from test_v3_coordinator import next_round, session

    from researchassistant.contracts.v3_transition import ActionDone
    from researchassistant.storage.v3_timeline import timeline

    path, rid = tmp_path / "rounds.db", uuid4()
    with session(path, rid) as (owner, _):
        assert not timeline(owner.director.checkpoint(), evidence=False).rounds
        first = next_round(owner, 1)
        before = timeline(owner.director.checkpoint(), evidence=False)
        assert before.rounds[0].activities[0].stage == "planner"
        assert not before.rounds[0].settled
    with session(path, rid) as (owner, _):
        assert timeline(owner.director.checkpoint(), evidence=False) == before
        second = next_round(owner, 2)
        current = timeline(owner.director.checkpoint(), evidence=False)
        assert current.rounds[0].decision == "targeted"
        assert current.rounds[1].activities[0].stage == "search_agent"
        assert "strategy" not in current.model_dump_json()
        for opened in (second, first):
            owner.complete(
                ActionDone(action_id=opened.searches[0].action.action_id, outcome="empty")
            )
        cp = owner.director.checkpoint()
        assert all(r.settled for r in timeline(cp, evidence=False).rounds)
        assert not timeline(cp, evidence=False).finalizing
        assert not timeline(cp, evidence=True).finalizing
        owner.stop("no_path", "No productive action remains")
        assert owner.reconcile()
        cp = owner.director.checkpoint()
        assert timeline(cp, evidence=True).finalizing


def test_missed_reads_count_slots_without_recovered_captures() -> None:
    from types import SimpleNamespace
    from typing import cast
    from uuid import uuid4

    from researchassistant.storage.v3_checkpoint import Checkpoint
    from researchassistant.storage.v3_metrics import unsuccessful_source_reads

    owner = uuid4()
    starts, finishes = [], []

    def record(index: int, stage: str, state: str, captured: bool = False) -> None:
        work = SimpleNamespace(owner=owner, index=index, stage=stage)
        pid = uuid4()
        starts.append(SimpleNamespace(physical_id=pid, quote=SimpleNamespace(work=work)))
        finishes.append(SimpleNamespace(physical_id=pid, state=state, capture=captured))

    for index in range(11):
        record(index * 16, "resolve", "failed")
        record(index, "capture", "failed")
    record(1, "resolve", "completed", True)
    record(3, "capture", "unknown")
    record(11, "analyst", "failed")
    budget = SimpleNamespace(starts=starts, finishes=finishes)
    assert unsuccessful_source_reads(cast(Checkpoint, SimpleNamespace(budget=budget))) == 10
