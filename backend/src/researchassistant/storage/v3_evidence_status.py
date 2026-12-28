"""Claim coverage and gap closure derived from the verified journal frontier."""

import re
from typing import TYPE_CHECKING

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_director import ReviewIntent, ReviewResult
from researchassistant.contracts.v3_evidence_status import (
    EvidenceLevel,
    EvidenceStatus,
    GapAssessment,
)
from researchassistant.storage.v3_checkpoint import Checkpoint

if TYPE_CHECKING:
    from researchassistant.evidence.v3_ranking import VerifiedFinding


def _component_terms(text: str) -> set[str]:
    """Conservative lexical guard against unrelated component substitutions."""
    stop = {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "than",
        "into",
        "are",
        "was",
        "were",
        "has",
        "have",
        "does",
        "can",
        "its",
        "their",
        "whether",
        "which",
        "about",
        "under",
        "between",
        "among",
        "within",
    }
    return {
        word
        for word in re.findall(r"[a-z]+", text.casefold())
        if len(word) > 2 and word not in stop
    }


def _covers_component(component: str, statements: tuple[str, ...]) -> bool:
    terms = _component_terms(component)
    observed = _component_terms(" ".join(statements))
    return bool(terms) and len(terms & observed) * 2 >= len(terms)


def evidence_status(
    cp: Checkpoint, evidence: tuple["VerifiedFinding", ...] | None = None
) -> EvidenceStatus:
    """Only a bound, explicit component judgment may close a gap.

    A search lane is an intent. Actual finding relationships determine whether
    evidence covers the support or challenge side of the claim.
    """
    if evidence is None:
        from researchassistant.storage.v3_projection import validated

        evidence = validated(cp).evidence
    rows = {r.item.finding_id: r for r in evidence}
    gaps = {g.gap_id: g for g in cp.history.gaps}
    intents = {r.review_id: r for r in cp.reviews if isinstance(r, ReviewIntent)}
    judgments = {}
    for result in cp.reviews:
        if not isinstance(result, ReviewResult) or not result.authorization:
            continue
        intent = intents.get(result.review_id)
        if not intent or result.authorization.run != cp.identity.ref:
            continue
        supplied = {o.finding_id for o in intent.briefing.view.observations}
        supplied_gaps = set(intent.briefing.gap_ids)
        for judgment in result.authorization.decision.gap_judgments:
            gap = gaps.get(judgment.gap_id)
            if (
                not gap
                or judgment.gap_id not in supplied_gaps
                or judgment.component != gap.unsupported_component
                or not set(judgment.finding_ids) <= supplied & rows.keys()
            ):
                continue
            bound = [rows[fid].item.assessment for fid in judgment.finding_ids]
            if judgment.coverage == "covered":
                relationship = (
                    "supports" if gap.direction == ResearchDirection.SUPPORT else "challenges"
                )
                # Conditional, tangential, or weak evidence can narrow a gap.
                # A strong score alone never establishes component coverage.
                if not _covers_component(
                    gap.unsupported_component, tuple(a.statement for a in bound)
                ) or not all(
                    a.relationship == relationship
                    and a.review is not None
                    and a.review.claim_fit >= 4
                    and a.axes.entailment >= 4
                    and a.axes.evidence_quality >= 4
                    and a.axes.directness >= 4
                    and not a.limitations
                    and not re.search(
                        r"\b(?:might|may|could|if|conditional|projected|predicted|estimated)\b",
                        a.statement,
                        re.I,
                    )
                    for a in bound
                ):
                    continue
            judgments[judgment.gap_id] = judgment
    assessments = tuple(
        GapAssessment(
            gap_id=g.gap_id,
            component=g.unsupported_component,
            direction=g.direction,
            judgment=judgments.get(g.gap_id),
        )
        for g in cp.history.gaps
    )
    unresolved = tuple(
        g.gap_id for g in assessments if not g.judgment or g.judgment.coverage != "covered"
    )
    requested = cp.identity.settings.directions.enabled_directions
    from researchassistant.contracts.v3_transition import OpenRound

    searched = {
        s.action.direction
        for event in cp.rounds
        if isinstance(event, OpenRound)
        for s in event.searches
    }
    unsearched = tuple(d for d in requested if d not in searched)
    relationships = {r.item.assessment.relationship for r in evidence}
    conflict = any(j.coverage == "conflicting" for j in judgments.values()) or (
        {"supports", "challenges"} <= relationships
    )
    useful = any(
        r.item.assessment.relationship != "unresolved"
        and r.item.assessment.review
        and r.item.assessment.review.claim_fit >= 3
        and r.item.assessment.axes.evidence_quality >= 3
        for r in evidence
    )
    status: EvidenceLevel
    if conflict:
        status = "conflicting"
    elif assessments and not unresolved and not unsearched:
        status = "strong"
    elif useful:
        status = "partial"
    else:
        status = "insufficient"
    return EvidenceStatus(
        status=status,
        gaps=assessments,
        unresolved_gap_ids=unresolved,
        requested_directions=requested,
        unsearched_directions=unsearched,
    )
