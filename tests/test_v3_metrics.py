"""Progress counts use the same validated evidence snapshot."""

from pathlib import Path

import pytest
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
        assert result.analyzed_sources == 1
        assert result.pending_groups == 1
        assert result.quotes > 0
        assert result.physical_attempts == len(state.budget.starts)
        assert result.budget.unresolved == state.budget.unresolved
        assert result.budget.unmeasured == state.budget.unmeasured
        for actual, saved in zip(result.budget.balances, state.budget.balances, strict=True):
            for field in type(actual).model_fields:
                assert getattr(actual, field) == getattr(saved, field)
