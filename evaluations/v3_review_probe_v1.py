"""Synthetic fault injection for the final evidence checks and review gate.

Reviewer responses are authored oracle responses, not measured reviewer accuracy.
"""

from uuid import UUID

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_common import V3RunRef, fingerprint
from researchassistant.contracts.v3_evidence_status import EvidenceStatus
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
from researchassistant.evidence.v3_synthesis import assess_review, check_draft


def run_probe() -> dict:
    uid = UUID(int=1)
    text = "Under scenario A, crop loss could reach 20% by 2050."
    finding = BoundFinding(
        finding_id="a" * 64,
        ledger_id=uid,
        source_id=uid,
        snapshot_id=uid,
        snapshot_sha256="e" * 64,
        work_id="fixture-work",
        study_id=None,
        search_direction=ResearchDirection.SUPPORT,
        relationship="qualifies",
        passages=(BoundPassage(text=text, start=0, end=len(text)),),
        qualifiers=("Scenario A only",),
        statement=text,
    )
    contrary_text = "Under scenario A, crop loss could remain below 5% by 2050."
    contrary = finding.model_copy(
        update={
            "finding_id": "b" * 64,
            "ledger_id": UUID(int=2),
            "source_id": UUID(int=2),
            "snapshot_id": UUID(int=2),
            "snapshot_sha256": "f" * 64,
            "work_id": "contrary-work",
            "statement": contrary_text,
            "passages": (BoundPassage(text=contrary_text, start=0, end=len(contrary_text)),),
        }
    )
    data = SynthesisInput(
        run=V3RunRef(
            pipeline_identity="researchassistant-v3",
            run_id=uid,
            claim_sha256="c" * 64,
            execution_sha256="d" * 64,
        ),
        exact_claim="Crop loss will cause extinction",
        directions=(ResearchDirection.SUPPORT,),
        evidence_status=EvidenceStatus(
            status="conflicting",
            gaps=(),
            unresolved_gap_ids=(),
            requested_directions=(ResearchDirection.SUPPORT,),
            unsearched_directions=(),
        ),
        findings=(finding, contrary),
    )
    statement = Statement(
        finding_id=finding.finding_id,
        ledger_id=uid,
        source_id=uid,
        passage_indexes=(0,),
        relationship="qualifies",
        text=text,
        quote="crop loss could reach 20%",
        qualifiers=finding.qualifiers,
    )
    contrary_statement = Statement(
        finding_id=contrary.finding_id,
        ledger_id=contrary.ledger_id,
        source_id=contrary.source_id,
        passage_indexes=(0,),
        relationship="qualifies",
        text=contrary_text,
        quote="crop loss could remain below 5%",
        qualifiers=contrary.qualifiers,
    )
    draft = Draft(
        statements=(statement, contrary_statement),
        interpretation=Interpretation(
            finding_ids=(finding.finding_id, contrary.finding_id),
            text="The projections conflict and do not establish extinction.",
        ),
    )
    if check_draft(data, draft):
        raise ValueError("invalid synthetic control")
    # Semantic faults deliberately require an authored reviewer response.
    faults = (
        (
            "numbers",
            {"text": "Crop loss reached 30%."},
            "unsupported_number",
            "numbers",
        ),
        (
            "citation",
            {"source_id": UUID(int=2)},
            "citation_or_relationship",
            "attribution",
        ),
        ("qualification", {"qualifiers": ()}, "missing_or_changed_caveat", "caveats"),
        (
            "quotation",
            {"quote": "crop loss reached 20%"},
            "quote_not_verbatim",
            "quotation",
        ),
        ("causality", {"text": "Scenario A causes extinction."}, None, "causality"),
        ("claim_fit", {"text": "The scenario proves extinction."}, None, "claim_fit"),
    )
    results = []
    for name, update, expected, facet in faults:
        mutated = draft.model_copy(
            update={"statements": (statement.model_copy(update=update), contrary_statement)}
        )
        codes = [issue.code for issue in check_draft(data, mutated)]
        response = ReviewResponse(
            draft_sha256=fingerprint(mutated),
            global_failures=(),
            reason="Injected fault",
            statements=tuple(
                StatementReview(
                    statement_id=i,
                    failed=(facet,) if n == 0 else (),
                    reason="Authored fault label",
                )
                for n, i in enumerate(mutated.statement_ids)
            ),
        )
        reviewed = assess_review(data, mutated, response)
        results.append(
            {
                "fault": name,
                "expected_literal_code": expected,
                "literal_detected": expected in codes if expected else None,
                "literal_codes": codes,
                "oracle_review_status": reviewed.status,
                "oracle_review_detected": any(i.code == "review_" + facet for i in reviewed.issues),
            }
        )
    conflict = draft.model_copy(
        update={
            "interpretation": Interpretation(
                finding_ids=(finding.finding_id,),
                text="Scenario A establishes extinction.",
            )
        }
    )
    response = ReviewResponse(
        draft_sha256=fingerprint(conflict),
        global_failures=("contrary_evidence",),
        reason="Authored reviewer flags omitted conflicting evidence",
        statements=tuple(
            StatementReview(statement_id=i, failed=(), reason="Checked")
            for i in conflict.statement_ids
        ),
    )
    reviewed = assess_review(data, conflict, response)
    codes = [issue.code for issue in check_draft(data, conflict)]
    results.append(
        {
            "fault": "conflict",
            "expected_literal_code": None,
            "literal_detected": None,
            "literal_codes": codes,
            "oracle_review_status": reviewed.status,
            "oracle_review_detected": any(
                i.code == "review_contrary_evidence" for i in reviewed.issues
            ),
        }
    )
    insufficient = data.model_copy(
        update={
            "evidence_status": data.evidence_status.model_copy(update={"status": "insufficient"})
        }
    )
    return {
        "origin": "synthetic",
        "review_origin": "authored_oracle",
        "control_issues": len(check_draft(data, draft)),
        "faults": results,
        "insufficient_conclusion_blocked": any(
            i.code == "insufficient_conclusion" for i in check_draft(insufficient, draft)
        ),
        "missing_review_status": assess_review(data, draft, None).status,
        "model_calls": 0,
        "model_usd": "0",
        "independent_human_accuracy": None,
    }


if __name__ == "__main__":
    import json

    print(json.dumps(run_probe(), indent=2, sort_keys=True))
