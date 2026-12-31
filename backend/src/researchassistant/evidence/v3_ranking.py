"""One deterministic reading order for validated V3 evidence."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from fractions import Fraction
from uuid import UUID

from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.research_directions import (
    ResearchDirection,
    ResearchDirections,
)
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import V3Model
from researchassistant.contracts.v3_evidence import (
    Admission,
    Axes,
    Candidate,
    RankedFinding,
    RankedWork,
    Ranking,
    RecommendationOrder,
    SourceAxes,
)
from researchassistant.evidence.shared_data import (
    DATA_FAMILY_PREFIX,
    shared_data_limitations,
    source_family_key,
)
from researchassistant.evidence.study_lineage import StudyLineageNotice
from researchassistant.evidence.v3_study_lineage import (
    duplicate_groups,
    overlap_warnings,
    registered_study,
)

_WEIGHTS = (60, 25, 15)
_RELATION = {
    ResearchDirection.SUPPORT: "supports",
    ResearchDirection.CHALLENGE: "challenges",
}


class VerifiedFinding(V3Model):
    source: SourceRef
    direction: ResearchDirection  # Search provenance only.
    candidate: Candidate
    item: Admission

    @property
    def axes(self) -> Axes:
        return self.item.assessment.axes

    @property
    def hundredths(self) -> int:
        a = self.axes
        return (
            40 * a.entailment
            + 20 * a.evidence_quality
            + 25 * a.relevance
            + 10 * a.directness
            + 5 * a.quotation_usefulness
        )

    def sort_key(self) -> tuple[int, int, int, int, int, int, str]:
        loc = next(q.location for q in self.candidate.quotes if q.role == "primary")
        if loc is None:
            raise ValueError("ranking requires an original primary location")
        return (
            -self.hundredths,
            -self.axes.entailment,
            -self.axes.evidence_quality,
            loc.page or 0,
            loc.start,
            loc.end,
            self.item.finding_id,
        )


# Fraction compares by integer cross multiplication. Never sort display values.
RankKey = tuple[Fraction, int, int, int, str]


def recommendation_eligible(row: VerifiedFinding) -> bool:
    """V2 quality rule. A single well-reviewed primary outcome can qualify.

    Scores are on the 1–5 analyst scale. Attribution, weak claim fit,
    material conditions and missing methodological review prevent recommendation.
    Duplicate and registered-data overlap are handled separately at selection.
    """
    review = row.item.assessment.review
    a = row.axes
    return bool(
        row.item.assessment.relationship in {"supports", "challenges"}
        and review
        and review.basis == "outcome"
        and review.methodology
        and review.claim_fit >= 4
        and min(a.entailment, a.evidence_quality, a.relevance, a.directness) >= 4
        and not row.candidate.material
    )


def _distinct_findings(rows: list[VerifiedFinding]) -> list[VerifiedFinding]:
    """Avoid giving repeated primary passages extra weight within a work."""
    seen: set[tuple[str, str]] = set()
    distinct = []
    for row in rows:
        primary = next(q.location for q in row.candidate.quotes if q.role == "primary")
        if primary is None:
            raise ValueError("ranking requires an original primary location")
        key = (row.item.assessment.relationship, " ".join(primary.text.split()))
        if key not in seen:
            seen.add(key)
            distinct.append(row)
    return distinct


def _original_available(snapshot: SourceSnapshot) -> bool:
    # Legacy captures have no document provenance. Explicit access limits take
    # precedence when Phase 03 supplied them.
    return not (
        isinstance(snapshot, MappedSnapshot)
        and snapshot.mapping.document
        and snapshot.mapping.document.access != "full_text"
    )


def _aggregate(rows: list[VerifiedFinding]) -> tuple[RankKey, SourceAxes, int]:
    top = rows[:3]
    weights = _WEIGHTS[: len(top)]
    sums = [0] * 5
    numerator = 0
    for r, w in zip(top, weights, strict=True):
        a = r.axes
        for i, value in enumerate(
            (
                a.entailment,
                a.evidence_quality,
                a.relevance,
                a.directness,
                a.quotation_usefulness,
            )
        ):
            sums[i] += w * value
        numerator += w * r.hundredths
    axes = SourceAxes(numerators=tuple(sums), denominator=sum(weights))
    best = top[0]
    key = (
        -Fraction(numerator, 100 * axes.denominator),
        -best.hundredths,
        -best.axes.entailment,
        -best.axes.evidence_quality,
        best.source.work_id,
    )
    return key, axes, numerator


def rank_evidence(
    evidence: tuple[VerifiedFinding, ...],
    directions: ResearchDirections,
    snapshots: Mapping[UUID, SourceSnapshot],
    lineage: tuple[StudyLineageNotice, ...],
    *,
    contextual: bool = False,
) -> tuple[RecommendationOrder, tuple[Ranking, ...]]:
    works: dict[str, list[VerifiedFinding]] = defaultdict(list)
    families = {}
    for row in evidence:
        sid = row.source.source_id
        works[row.source.work_id].append(row)
        if sid not in families:
            families[sid] = source_family_key(snapshots[sid], track_shared_data=True)
    for rows in works.values():
        rows.sort(key=VerifiedFinding.sort_key)
    groups = duplicate_groups({r.source.source_id: r.source.work_id for r in evidence}, snapshots)
    studies = {
        r.source.source_id: registered_study(snapshots[r.source.source_id], primary_outcome=True)
        for r in evidence
        if r.item.assessment.review and r.item.assessment.review.basis == "outcome"
    }
    warnings = overlap_warnings(lineage, families)
    strongest: dict[str, RankKey] = {}
    ranks = []
    for direction in directions.enabled_directions:
        lane = []
        for work, rows in works.items():
            eligible = _distinct_findings(
                [r for r in rows if r.item.assessment.relationship == _RELATION[direction]]
            )
            if eligible:
                key, axes, numerator = _aggregate(eligible)
                strongest[work] = min(strongest.get(work, key), key)
                lane.append((key, axes, numerator, eligible[:3]))
        ordered = sorted(lane, key=lambda x: x[0])
        used_groups: set[str] = set()
        used_data: set[str] = set()
        used_studies: set[str] = set()
        recommended_count = 0
        for position, (_, axes, numerator, top) in enumerate(ordered, 1):
            sid = top[0].source.source_id
            group = groups[sid]
            family = families[sid]
            registered = family.startswith(DATA_FAMILY_PREFIX)
            study = studies.get(sid)
            can_recommend = (
                any(
                    recommendation_eligible(r)
                    and _original_available(snapshots[r.source.source_id])
                    for r in top
                )
                and group not in used_groups
                and (not registered or family not in used_data)
                and (not study or study not in used_studies)
                and recommended_count < 5
            )
            if can_recommend:
                used_groups.add(group)
                if registered:
                    used_data.add(family)
                if study:
                    used_studies.add(study)
                recommended_count += 1
            ranks.append(
                Ranking(
                    direction=direction,
                    source=top[0].source,
                    position=position,
                    finding_ids=tuple(r.item.finding_id for r in top),
                    axes=axes,
                    numerator=numerator,
                    denominator=100 * axes.denominator,
                    recommended=can_recommend,
                )
            )

    # Count a registered family once per work even with multiple source records.
    publications = {(groups[r.source.source_id], families[r.source.source_id]) for r in evidence}
    counts = Counter(family for _, family in publications)
    limitations = shared_data_limitations(counts.elements())
    combined = []
    order = sorted(strongest, key=strongest.__getitem__) + sorted(works.keys() - strongest.keys())
    for work in order:
        rows = works[work]
        ids = {r.source.source_id for r in rows}
        notes = {note for sid in ids for note in warnings[sid]}
        if len(ids) > 1:
            notes.add("Multiple captures refer to this work. They do not establish replication.")
        if any(groups[sid] == groups[other] and sid != other for sid in ids for other in groups):
            notes.add(
                "Related captures share a work identifier or identical text. "
                "They do not establish replication."
            )
        if any(not _original_available(snapshots[sid]) for sid in ids):
            notes.add("Full original text is unavailable for at least one capture.")
        if not any(recommendation_eligible(r) for r in rows):
            notes.add(
                "No finding meets the recommendation quality rule. "
                "Recommendation requires a direct primary outcome with strong claim fit, "
                "methodological review and quality scores."
            )
        if any(not families[sid].startswith(DATA_FAMILY_PREFIX) for sid in ids):
            notes.add("Study independence is unverified for this work.")
        for sid in ids:
            if studies.get(sid):
                notes.add(f"Registered trial {studies[sid]}.")
        if not contextual and any(
            r.item.assessment.review and r.item.assessment.review.basis == "attributed"
            for r in rows
        ):
            notes.add("Some findings are secondhand reports; the original result is unverified.")
        for sid in ids:
            family = families[sid]
            if family.startswith(DATA_FAMILY_PREFIX) and counts[family] > 1:
                anchor = family.removeprefix(DATA_FAMILY_PREFIX)
                notes.add(f"Shared registered data source ({anchor}).")
        combined.append(
            RankedWork(
                work_id=work,
                warnings=tuple(sorted(notes)),
                findings=tuple(
                    RankedFinding(
                        relationship=r.item.assessment.relationship,
                        source_id=r.source.source_id,
                        finding_id=r.item.finding_id,
                        binding=r.item.binding,
                        hundredths=r.hundredths,
                    )
                    for r in rows
                ),
            )
        )
    return RecommendationOrder(
        policy="researchassistant-v3-ranking-v3"
        if contextual
        else "researchassistant-v3-ranking-v2",
        combined=tuple(combined),
        limitations=limitations,
    ), tuple(ranks)
