"""Gap closure requires an explicit, scoped judgment over strong verified findings."""

from types import SimpleNamespace as NS
from typing import Any

from researchassistant.contracts.research_directions import ResearchDirection as Direction
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_director import GapJudgment, ReviewIntent, ReviewResult
from researchassistant.contracts.v3_transition import OpenRound
from researchassistant.storage.v3_evidence_status import evidence_status


def frontier(
    *,
    component: str = "human extinction",
    statement: str = "Human extinction occurred.",
    quality: int = 4,
    relationship: str = "supports",
    limitations: tuple[str, ...] = (),
    coverage: Any = "covered",
    judgment: bool = True,
    searched: bool = True,
) -> tuple[Any, str]:
    fid, gid = digest("finding"), digest("gap")
    gap = NS(gap_id=gid, unsupported_component=component, direction=Direction.SUPPORT)
    assessment = NS(
        statement=statement,
        relationship=relationship,
        limitations=limitations,
        review=NS(claim_fit=quality),
        axes=NS(entailment=quality, evidence_quality=quality, directness=quality),
    )
    intent = ReviewIntent.model_construct(
        review_id="review",
        briefing=NS(gap_ids=(gid,), view=NS(observations=(NS(finding_id=fid),))),
    )
    j = GapJudgment(
        gap_id=gid,
        component=component,
        finding_ids=(fid,),
        coverage=coverage,
        rationale="Assessment of the exact component",
    )
    result = ReviewResult.model_construct(
        review_id="review",
        authorization=NS(run="run", decision=NS(gap_judgments=(j,) if judgment else ())),
    )
    cp = NS(
        identity=NS(ref="run", settings=NS(directions=NS(enabled_directions=(Direction.SUPPORT,)))),
        history=NS(gaps=(gap,)),
        reviews=(intent, result),
        rounds=(OpenRound.model_construct(searches=(NS(action=NS(direction=Direction.SUPPORT)),)),)
        if searched
        else (),
    )
    view = NS(evidence=(NS(item=NS(finding_id=fid, assessment=assessment)),))
    return evidence_status(cp, view.evidence), gid


def test_direct_component_judgment_can_close_without_source_minimum() -> None:
    status, gid = frontier()
    assert status.status == "strong"
    assert status.unresolved_gap_ids == ()
    assert status.gaps[0].judgment.finding_ids == (digest("finding"),)
    assert status.unsearched_directions == ()
    assert frontier(searched=False)[0].status == "partial"


def test_weak_conditional_or_tangential_evidence_cannot_close() -> None:
    for options in (
        {"quality": 2},
        {"statement": "Projected crop loss may occur."},
        {"statement": "Crop loss occurred.", "component": "human extinction"},
        {"relationship": "qualifies"},
        {"limitations": ("Only one region",)},
        {"coverage": "partial"},
        {"judgment": False},
    ):
        status, gid = frontier(**options)
        assert status.unresolved_gap_ids == (gid,)
        assert status.status != "strong"
    assert frontier(quality=2)[0].status == "insufficient"


def test_challenge_requires_actual_challenge() -> None:
    status, gid = frontier(relationship="challenges")
    assert status.unresolved_gap_ids == (gid,)


def test_explicit_conflicting_judgment_remains_unresolved() -> None:
    status, gid = frontier(coverage="conflicting")
    assert status.status == "conflicting"
    assert status.unresolved_gap_ids == (gid,)
