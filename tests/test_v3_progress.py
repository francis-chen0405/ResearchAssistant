"""Round progress is calculated from validated, owned evidence."""

from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_findings import proposals, report
from test_v3_grouped import Analyst

from researchassistant.agents.v3_analysis import prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_group_workers import run_group
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.storage.v3_progress import freeze_progress, round_progress
from researchassistant.storage.v3_transactions import read_checkpoint


def test_late_settlement_belongs_to_original_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "data.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (budget, assignment):
        baseline = freeze_progress(read_checkpoint(path, rid))
        model = Analyst([FindingsResponse(candidates=proposals(assignment)[:5])])
        extraction = extract(budget, assignment, model)
        one, two = prepare_groups(budget, assignment, extraction)
        run_group(budget, two, model)
        run_group(budget, one, model)
        state = read_checkpoint(path, rid)
        progress = round_progress(state, assignment.round_number, baseline)
        assert progress.improved
        assert len(progress.new_findings) == 5
        assert not round_progress(state, 2, baseline).improved
        assert not round_progress(state, assignment.round_number, freeze_progress(state)).improved
