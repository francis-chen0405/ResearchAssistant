"""Frozen V3 ranking policy for replaying historical seven-stage journals."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from fractions import Fraction
from uuid import UUID

from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.research_directions import ResearchDirection, ResearchDirections
from researchassistant.contracts.v3_actions import SourceRef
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

_WEIGHTS = (60, 25, 15)
_RELATION = {ResearchDirection.SUPPORT: "supports", ResearchDirection.CHALLENGE: "challenges"}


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


def _aggregate(rows: list[VerifiedFinding]) -> tuple[RankKey, SourceAxes, int]:
    top = rows[:3]
    weights = _WEIGHTS[: len(top)]
    sums = [0] * 5
    numerator = 0
    for r, w in zip(top, weights, strict=True):
        a = r.axes
        for i, value in enumerate(
            (a.entailment, a.evidence_quality, a.relevance, a.directness, a.quotation_usefulness)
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
) -> tuple[RecommendationOrder, tuple[Ranking, ...]]:
    works: dict[str, list[VerifiedFinding]] = defaultdict(list)
    families = {}
    warnings: dict[UUID, list[str]] = defaultdict(list)
    for notice in lineage:
        for sid in notice.source_ids:
            warnings[sid].append(notice.explanation)
    for row in evidence:
        sid = row.source.source_id
        works[row.source.work_id].append(row)
        if sid not in families:
            families[sid] = source_family_key(snapshots[sid], track_shared_data=True)
    for rows in works.values():
        rows.sort(key=VerifiedFinding.sort_key)
    strongest: dict[str, RankKey] = {}
    ranks = []
    for direction in directions.enabled_directions:
        lane = []
        for work, rows in works.items():
            eligible = [r for r in rows if r.item.assessment.relationship == _RELATION[direction]]
            if eligible:
                key, axes, numerator = _aggregate(eligible)
                strongest[work] = min(strongest.get(work, key), key)
                lane.append((key, axes, numerator, eligible[:3]))
        ordered = sorted(lane, key=lambda x: x[0])
        for position, (_, axes, numerator, top) in enumerate(ordered, 1):
            ranks.append(
                Ranking(
                    direction=direction,
                    source=top[0].source,
                    position=position,
                    finding_ids=tuple(r.item.finding_id for r in top),
                    axes=axes,
                    numerator=numerator,
                    denominator=100 * axes.denominator,
                    recommended=position <= 5,
                )
            )

    # Count a registered family once per work even with multiple source records.
    publications = {(r.source.work_id, families[r.source.source_id]) for r in evidence}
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
    return RecommendationOrder(combined=tuple(combined), limitations=limitations), tuple(ranks)
