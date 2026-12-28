"""Compute round progress without attributing later rounds to earlier ones."""

from fractions import Fraction

from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_progress import Baseline, DirectionScore, Progress
from researchassistant.evidence.v3_ranking import VerifiedFinding, rank_evidence
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_projection import validated


def _key(row: VerifiedFinding) -> tuple[str, str]:
    return row.source.work_id, " ".join(row.candidate.proposition.casefold().split())


def _scores(rankings: tuple) -> tuple[DirectionScore, ...]:
    best = {}
    for rank in rankings:
        score = Fraction(rank.numerator, rank.denominator)
        if rank.direction not in best or score > best[rank.direction]:
            best[rank.direction] = score
    return tuple(
        DirectionScore(direction=d, numerator=v.numerator, denominator=v.denominator)
        for d, v in sorted(best.items(), key=lambda x: x[0].value)
    )


def freeze_progress(checkpoint: Checkpoint) -> Baseline:
    projection = validated(checkpoint)
    return Baseline(
        run=checkpoint.identity.ref,
        revision=checkpoint.live.revision,
        finding_ids=tuple(row.item.finding_id for row in projection.evidence),
        finding_keys=tuple(_key(row) for row in projection.evidence),
        change_ids=tuple(fingerprint(change) for change in checkpoint.changes),
        scores=_scores(projection.rankings),
    )


def round_progress(checkpoint: Checkpoint, number: int, baseline: Baseline) -> Progress:
    if checkpoint.identity.ref != baseline.run or checkpoint.live.revision < baseline.revision:
        raise ValueError("baseline does not belong to this checkpoint frontier")
    projection = validated(checkpoint)
    rows = {row.item.finding_id: row for row in projection.evidence}
    if not set(baseline.finding_ids) <= rows.keys():
        raise ValueError("baseline evidence no longer validates")
    owners = {a.source.source_id: a.round_number for a in checkpoint.assignments}
    owned = {
        fid: row
        for fid, row in rows.items()
        if fid not in baseline.finding_ids and owners.get(row.source.source_id) == number
    }
    seen = set(baseline.finding_keys)
    new = []
    for fid, row in sorted(owned.items()):
        assessment = row.item.assessment
        key = _key(row)
        if (
            key not in seen
            and assessment.review
            and assessment.review.claim_fit >= 3
            and assessment.axes.evidence_quality >= 3
        ):
            new.append(fid)
            seen.add(key)
    judgments = {
        g.gap_id: g.judgment
        for g in projection.evidence_status.gaps
        if g.judgment and g.judgment.coverage in {"partial", "covered"}
    }
    narrowed = set()
    qualifications = set()
    legacy = not any(r.stage == "reviewer" for r in checkpoint.identity.settings.routes)
    for change in checkpoint.changes:
        row = owned.get(change.evidence_id)
        if not row or fingerprint(change) in baseline.change_ids:
            continue
        a = row.item.assessment
        judgment = judgments.get(change.gap_id)
        if legacy and change.kind == "gap_narrowed" and change.gap_id in a.addressed_gap_ids:
            narrowed.add(change.gap_id)
        elif (
            change.kind == "gap_narrowed"
            and judgment
            and change.evidence_id in judgment.finding_ids
        ):
            narrowed.add(change.gap_id)
        if change.kind == "qualification" and (a.limitations or a.relationship == "qualifies"):
            qualifications.add(change.evidence_id)
    subset = tuple(
        row
        for row in projection.evidence
        if row.item.finding_id in set(baseline.finding_ids) | set(owned)
    )
    snapshots = {a.source.source_id: a.snapshot for a in checkpoint.assignments}
    if legacy:
        from researchassistant.evidence.v3_ranking_legacy import rank_evidence as rank_legacy

        ranker = rank_legacy
    else:
        ranker = rank_evidence
    _, ranks = ranker(
        subset, checkpoint.identity.settings.directions, snapshots, projection.lineage
    )
    before = {s.direction: Fraction(s.numerator, s.denominator) for s in baseline.scores}
    directions = tuple(
        s.direction
        for s in _scores(ranks)
        if s.direction in before
        and Fraction(s.numerator, s.denominator) - before[s.direction] >= Fraction(1, 4)
    )
    return Progress(
        run=baseline.run,
        round_number=number,
        baseline_revision=baseline.revision,
        revision=checkpoint.live.revision,
        new_findings=tuple(new),
        narrowed_gaps=tuple(sorted(narrowed)),
        qualifications=tuple(sorted(qualifications)),
        improved_directions=directions,
    )
