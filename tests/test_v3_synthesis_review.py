from uuid import UUID

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_common import V3RunRef, fingerprint
from researchassistant.contracts.v3_evidence_status import EvidenceStatus, GapAssessment
from researchassistant.contracts.v3_synthesis import (
    BoundFinding,
    BoundPassage,
    Draft,
    Interpretation,
    ReviewResponse,
    Statement,
    StatementReview,
    SynthesisInput,
)
from researchassistant.evidence.v3_synthesis import assess_review, check_correction, check_draft


def fixture() -> tuple[SynthesisInput, Draft]:
    uid = UUID(int=1)
    fid, gap = "a" * 64, "b" * 64
    run = V3RunRef(
        pipeline_identity="researchassistant-v3",
        run_id=uid,
        claim_sha256="c" * 64,
        execution_sha256="d" * 64,
    )
    status = EvidenceStatus(
        status="partial",
        gaps=(
            GapAssessment(
                gap_id=gap,
                component="Whether extinction follows",
                direction=ResearchDirection.SUPPORT,
                judgment=None,
            ),
        ),
        unresolved_gap_ids=(gap,),
        requested_directions=(ResearchDirection.SUPPORT,),
        unsearched_directions=(ResearchDirection.CHALLENGE,),
    )
    text = "Under scenario A, crop loss could reach 20% by 2050."
    finding = BoundFinding(
        finding_id=fid,
        ledger_id=uid,
        source_id=uid,
        snapshot_id=uid,
        snapshot_sha256="e" * 64,
        work_id="work",
        study_id=None,
        search_direction=ResearchDirection.SUPPORT,
        relationship="qualifies",
        passages=(BoundPassage(text=text, start=0, end=len(text)),),
        qualifiers=("Scenario A only",),
        statement=text,
    )
    data = SynthesisInput(
        run=run,
        exact_claim="Crop loss will cause extinction",
        directions=(ResearchDirection.SUPPORT,),
        evidence_status=status,
        findings=(finding,),
    )
    s = Statement(
        finding_id=fid,
        ledger_id=uid,
        source_id=uid,
        passage_indexes=(0,),
        relationship="qualifies",
        text=text,
        quote="crop loss could reach 20%",
        qualifiers=("Scenario A only",),
    )
    return data, Draft(
        statements=(s,),
        gap_ids=(gap,),
        interpretation=Interpretation(
            finding_ids=(fid,),
            text="Scenario A may cause crop loss but does not establish extinction.",
        ),
    )


def test_literal_binding_and_review() -> None:
    data, draft = fixture()
    assert not check_draft(data, draft)
    response = ReviewResponse(
        draft_sha256=fingerprint(draft),
        statements=tuple(
            StatementReview(statement_id=i, failed=(), reason="Supported conditionally")
            for i in draft.statement_ids
        ),
        global_failures=(),
        reason="Gaps disclosed",
    )
    assert assess_review(data, draft, response).status == "passed"
    assert assess_review(data, draft, None).status == "unavailable"
    assert (
        assess_review(data, draft, response.model_copy(update={"draft_sha256": "f" * 64})).status
        == "failed"
    )


def test_reject_mutated_numbers_caveats_quotes_and_foreign_citation() -> None:
    data, draft = fixture()
    statement = draft.statements[0]
    for update, code in (
        ({"text": "Crop loss reached 30%."}, "unsupported_number"),
        ({"qualifiers": ()}, "missing_or_changed_caveat"),
        ({"quote": "crop loss reached 20%"}, "quote_not_verbatim"),
        ({"source_id": UUID(int=2)}, "citation_or_relationship"),
        ({"passage_indexes": (1,)}, "foreign_passage"),
    ):
        mutated = draft.model_copy(update={"statements": (statement.model_copy(update=update),)})
        assert code in {i.code for i in check_draft(data, mutated)}


def test_independent_review_and_bounded_correction() -> None:
    data, draft = fixture()
    response = ReviewResponse(
        draft_sha256=fingerprint(draft),
        statements=(
            StatementReview(
                statement_id=draft.statements[0].statement_id,
                failed=("causality",),
                reason="Projection does not establish causation",
            ),
            StatementReview(
                statement_id=draft.interpretation.statement_id, failed=(), reason="Bounded"
            ),
        ),
        global_failures=(),
        reason="Revise",
    )
    review = assess_review(data, draft, response)
    assert review.status == "failed"
    revised = draft.model_copy(
        update={
            "statements": (
                draft.statements[0].model_copy(
                    update={"text": "Scenario A projects crop loss of 20% by 2050."}
                ),
            )
        }
    )
    assert not check_correction(data, draft, revised, review)
    assert check_correction(data, draft, revised, assess_review(data, draft, None))
    assert assess_review(data, revised, response).status == "failed"


def test_interpretation_requires_bound_citations_and_review() -> None:
    data, draft = fixture()
    assert draft.interpretation is not None
    foreign = draft.interpretation.model_copy(update={"finding_ids": ("f" * 64,)})
    assert "foreign_interpretation_citation" in {
        i.code for i in check_draft(data, draft.model_copy(update={"interpretation": foreign}))
    }
    assert "missing_interpretation" in {
        i.code for i in check_draft(data, draft.model_copy(update={"interpretation": None}))
    }
    insufficient = data.model_copy(
        update={
            "evidence_status": data.evidence_status.model_copy(update={"status": "insufficient"})
        }
    )
    assert "insufficient_conclusion" in {i.code for i in check_draft(insufficient, draft)}
    incomplete = ReviewResponse(
        draft_sha256=fingerprint(draft),
        statements=(
            StatementReview(
                statement_id=draft.statements[0].statement_id, failed=(), reason="Checked"
            ),
        ),
        global_failures=(),
        reason="Incomplete",
    )
    assert "incomplete_review" in {i.code for i in assess_review(data, draft, incomplete).issues}
