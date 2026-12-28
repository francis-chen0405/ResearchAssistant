from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from researchassistant.contracts.v3_pursuit import Target
from researchassistant.storage.v3_rows import V3Row, capture_diagnostics, rows


def test_rows_partition_pursuits_and_preserve_failures() -> None:
    target = Target(url="https://example.org/article", title="Article")

    def pursuit(status: str, work: str) -> SimpleNamespace:
        return SimpleNamespace(action=None, status=status, work_id=work, target=target)

    state = SimpleNamespace(
        assignments=(),
        linked=(),
        release=None,
        budget=SimpleNamespace(starts=(), finishes=(), no_passage_releases=()),
        extractions=(),
        discovery=(),
        rounds=(),
        settlements=(),
        outcomes=(),
        pursuits=(
            pursuit("provider_failure", "failed"),
            pursuit("accepted", "active"),
            pursuit("rate_limited", "failed"),
        ),
    )
    view = SimpleNamespace(evidence=(), withheld=(), recommendations=SimpleNamespace(combined=()))
    result = rows(state, view)
    assert [(row.section, row.status) for row in result] == [
        ("promising", "screening_pending"),
        ("trail", "provider_failure"),
        ("trail", "rate_limited"),
    ]
    assert result[0].url == "https://example.org/article"
    with pytest.raises(ValidationError):
        result[0].status = "changed"


def test_row_wire_model_rejects_unknown_sections() -> None:
    with pytest.raises(ValidationError):
        V3Row(section="recommended", work_id="work", status="ready")


def test_duplicate_capture_diagnostic_is_distinct_from_no_passage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("researchassistant.storage.v3_rows.fingerprint", lambda _: "receipt")
    url = "https://example.org/duplicate"
    finish = SimpleNamespace(
        physical_id="other", capture=SimpleNamespace(request=SimpleNamespace(url=url))
    )
    release = SimpleNamespace(evidence_sha256="receipt", reason="duplicate_capture", detail=None)
    state = SimpleNamespace(
        budget=SimpleNamespace(starts=(), finishes=(finish,), no_passage_releases=(release,))
    )
    assert capture_diagnostics(state)[url] == "duplicate_capture"


def test_discovery_and_audit_statuses() -> None:
    from uuid import uuid4

    item = uuid4()
    target = Target(url="https://example.org/report", title="Report", year=2020)
    rank = SimpleNamespace(item_id=item, work_key="w")
    plan = SimpleNamespace(
        targets=((item, target),), batches=((item,),), ranks=(rank,), owner=uuid4()
    )
    rejection = SimpleNamespace(state="rejected", finding_id="f", reason="unsafe")
    group = SimpleNamespace(source=SimpleNamespace(work_id="other"))
    state = SimpleNamespace(
        assignments=(),
        linked=(),
        release=None,
        budget=SimpleNamespace(starts=(), finishes=(), no_passage_releases=()),
        extractions=(),
        pursuits=(),
        discovery=(plan,),
        rounds=(),
        settlements=(SimpleNamespace(group=group, items=(rejection,)),),
        outcomes=(),
    )
    view = SimpleNamespace(evidence=(), withheld=(), recommendations=SimpleNamespace(combined=()))
    result = rows(state, view)
    assert [(r.section, r.status) for r in result] == [
        ("promising", "screening_pending"),
        ("trail", "rejected"),
    ]
    assert result[0].title == "Report" and result[0].date == "2020"
    assert result[1].reason == "unsafe" and not result[1].findings


def test_ranked_admitted_rows_keep_quote_and_pending_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from test_v3_findings import proposals, report
    from test_v3_grouped import Analyst

    from researchassistant.agents.v3_analysis import prepare_groups
    from researchassistant.agents.v3_extraction import extract
    from researchassistant.agents.v3_group_workers import run_group
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.storage.v3_projection import validated
    from researchassistant.storage.v3_transactions import read_checkpoint

    path = tmp_path / "rows.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (owner, assignment):
        model = Analyst([FindingsResponse(candidates=proposals(assignment))])
        extraction = extract(owner, assignment, model)
        first, second = prepare_groups(owner, assignment, extraction)
        run_group(owner, second, model)
        state = read_checkpoint(path, rid)
        view = validated(state)
        result = rows(state, view)
        row = next(item for item in result if item.section == "analyzed")
        assert row.partial and first.group.group_id in view.pending
        assert [f.finding_id for f in row.findings] == [
            f.finding_id for f in view.recommendations.combined[0].findings
        ]
        assert row.findings[0].proposition == "The study measured a change across sites."
        assert row.findings[0].quotes[0].text
        assert row.findings[0].quotes[0].role == "primary"


def test_withheld_candidate_is_visible_only_in_trail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from test_v3_findings import Responses, proposals, report
    from test_v3_grouped import judgment

    from researchassistant.agents.v3_analysis import prepare_groups
    from researchassistant.agents.v3_extraction import extract
    from researchassistant.agents.v3_group_workers import run_group
    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.storage.v3_projection import validated
    from researchassistant.storage.v3_transactions import read_checkpoint

    path = tmp_path / "withheld.db"
    run_id = uuid4()
    with report(path, monkeypatch, run_id) as (owner, assignment):
        model = Responses([FindingsResponse(candidates=proposals(assignment)[:1])])
        extraction = extract(owner, assignment, model)
        (task,) = prepare_groups(owner, assignment, extraction)
        assessment = judgment(extraction.finding_ids[0])
        assessment["statement"] = "The effect was 999%."
        response = AnalysisResponse(assessments=[assessment])
        model.outputs.extend([response, response])
        run_group(owner, task, model)
        state = read_checkpoint(path, run_id)
        projection = validated(state)
        assert not projection.evidence
        row = next(r for r in rows(state, projection) if r.audit_id == extraction.finding_ids[0])
        assert row.section == "trail" and row.reason == "numeric_mismatch"
        assert row.url == str(assignment.snapshot.source_url)
        assert not row.findings and not row.rankings
        audit = row.audit_finding
        assert audit and audit.source_id == assignment.source.source_id
        assert audit.assessment and audit.assessment.statement == "The effect was 999%."
        assert audit.quotes
        for quote in audit.quotes:
            assert assignment.snapshot.normalized_text[quote.start : quote.end] == quote.text
