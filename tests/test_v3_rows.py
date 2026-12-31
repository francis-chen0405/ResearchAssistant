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


def test_withheld_interpretation_is_visible_only_in_historical_trail(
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
        row = next(
            r
            for r in rows(state, projection)
            if r.section == "trail" and r.audit_id == extraction.finding_ids[0]
        )
        assert row.section == "trail" and row.reason == "numeric_mismatch"
        review = next(r for r in rows(state, projection) if r.section == "promising")
        assert review.work_id == row.work_id and review.audit_id == row.audit_id
        assert review.reason == "Figures differ"
        assert review.audit_finding and review.audit_finding.assessment is None
        assert review.audit_finding.proposition is None
        assert review.audit_finding.quotes
        assert all(q.after for q in review.audit_finding.quotes)
        assert row.url == str(assignment.snapshot.source_url)
        assert not row.findings and not row.rankings
        audit = row.audit_finding
        assert audit and audit.source_id == assignment.source.source_id
        assert audit.assessment and audit.assessment.statement == "The effect was 999%."
        assert audit.quotes
        for quote in audit.quotes:
            assert assignment.snapshot.normalized_text[quote.start : quote.end] == quote.text


def test_review_reasons_are_not_arbitrary_rejections() -> None:
    # Unknown reasons remain audit history, not new review leads.
    state = SimpleNamespace(
        assignments=(),
        linked=(),
        release=None,
        budget=SimpleNamespace(starts=(), finishes=(), no_passage_releases=()),
        extractions=(),
        discovery=(),
        rounds=(),
        outcomes=(),
        pursuits=(),
        settlements=(
            SimpleNamespace(
                group=SimpleNamespace(source=SimpleNamespace(work_id="w")),
                items=(SimpleNamespace(state="rejected", finding_id="f", reason="low_fit"),),
            ),
        ),
    )
    view = SimpleNamespace(evidence=(), withheld=(), recommendations=SimpleNamespace(combined=()))
    assert [row.section for row in rows(state, view)] == ["trail"]


def test_fresh_review_sibling_and_missing_quote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from test_v3_findings import Responses, proposals, report
    from test_v3_grouped import current_prompts, judgment

    from researchassistant.agents.v3_analysis import prepare_groups
    from researchassistant.agents.v3_extraction import extract
    from researchassistant.agents.v3_group_workers import run_group
    from researchassistant.api.application_services.v3_live import page
    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.evidence.v3_synthesis import synthesis_input
    from researchassistant.storage.v3_projection import validated
    from researchassistant.storage.v3_transactions import read_checkpoint

    current_prompts(monkeypatch)
    path, rid = tmp_path / "siblings.db", uuid4()
    with report(path, monkeypatch, rid) as (owner, assignment):
        assert assignment.admission_policy == "context_v2"
        model = Responses([FindingsResponse(candidates=proposals(assignment)[:2])])
        extraction = extract(owner, assignment, model)
        good, bad = extraction.finding_ids
        (task,) = prepare_groups(owner, assignment, extraction)
        assert task.request.prompt.version == "researchassistant-v3-analysis-v4"
        model.outputs.append(
            AnalysisResponse(
                assessments=[judgment(good), {**judgment(bad), "statement": "The effect was 999%."}]
            )
        )
        run_group(owner, task, model)
        state = read_checkpoint(path, rid)
        view = validated(state)
        assert [r.item.finding_id for r in view.evidence] == [good]
        assert [fid for rank in view.rankings for fid in rank.finding_ids] == [good]
        data = synthesis_input(state, view, view.evidence_status)
        assert [f.finding_id for f in data.findings] == [good]
        assert "999%" not in data.model_dump_json()
        for status in ("running", "completed"):
            live = page(
                state,
                str(path),
                status,
                known=None,
                cursor=None,
                limit=25,
                scope="live",
                work_id=None,
            )
            assert live.metrics.unique_works == live.metrics.admitted_findings == 1
            (row,) = live.items
            assert row.section == "analyzed" and row.audit_id == bad
            assert row.reason == "Figures differ" and len(row.findings) == 1
        audit = next(r for r in rows(state, view) if r.section == "trail" and r.audit_id == bad)
        assert audit.audit_finding.quotes and "999%" not in audit.model_dump_json()

        # Simulate a damaged projection without changing the journal or the source.
        damaged = validated(state, damaged=frozenset({good}))
        assert not damaged.evidence and not damaged.rankings
        assert not synthesis_input(state, damaged, damaged.evidence_status).findings
        assert len([r for r in rows(state, damaged) if r.section == "promising"]) == 1


def test_absent_primary_is_a_link_only_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from test_v3_findings import Responses, proposals, report
    from test_v3_grouped import current_prompts

    from researchassistant.agents.v3_extraction import extract
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.storage.v3_projection import validated
    from researchassistant.storage.v3_transactions import read_checkpoint

    current_prompts(monkeypatch)
    path, rid = tmp_path / "missing.db", uuid4()
    with report(path, monkeypatch, rid) as (owner, assignment):
        primary = next(p for p in proposals(assignment))
        primary.update(
            primary={"sentence_id": 99999, "end_id": 99999}, proposition="Invented quote"
        )
        response = FindingsResponse(candidates=[primary])
        extract(owner, assignment, Responses([response, response]))
        state = read_checkpoint(path, rid)
        view = validated(state)
        assert not view.evidence and not view.rankings
        (review,) = (r for r in rows(state, view) if r.section == "promising")
        assert review.reason == "Quote mismatch" and review.url == str(
            assignment.snapshot.source_url
        )
        assert not review.findings and not review.audit_finding
        assert "Invented quote" not in review.model_dump_json()


def test_unsupported_polarity_surfaces_as_context_mismatch() -> None:
    from uuid import uuid4

    source = SimpleNamespace(
        source_id=uuid4(), snapshot_id=uuid4(), snapshot_sha256="s", work_id="w"
    )
    snapshot = SimpleNamespace(
        source_url="https://example.org/source",
        original_url=None,
        normalized_text="source",
        mapping=None,
    )
    assignment = SimpleNamespace(source=source, snapshot=snapshot, admission_policy="context_v2")
    candidate = SimpleNamespace(proposition="invalid interpretation")
    extraction = SimpleNamespace(
        source=source,
        finding_ids=("f",),
        candidates=(candidate,),
        failure="rejected",
        groups=(),
        issues=(),
    )
    issue = SimpleNamespace(state="rejected", finding_id="f", reason="unsupported_polarity")
    state = SimpleNamespace(
        assignments=(assignment,),
        linked=(),
        release=None,
        budget=SimpleNamespace(starts=(), finishes=(), no_passage_releases=()),
        extractions=(extraction,),
        discovery=(),
        rounds=(),
        outcomes=(),
        pursuits=(),
        settlements=(SimpleNamespace(group=SimpleNamespace(source=source), items=(issue,)),),
    )
    view = SimpleNamespace(evidence=(), withheld=(), recommendations=SimpleNamespace(combined=()))
    review = next(row for row in rows(state, view) if row.section == "promising")
    assert review.reason == "Context mismatch"
    assert review.audit_finding and not review.audit_finding.quotes
    assert review.audit_finding.proposition is None
