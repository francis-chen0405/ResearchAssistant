"""One verified evidence pool and reading order for inspection and release."""

from pathlib import Path
from uuid import UUID

from researchassistant.contracts.v3_common import V3Model
from researchassistant.contracts.v3_evidence import (
    FinalOrder,
    Ranking,
    RecommendationOrder,
    Withheld,
)
from researchassistant.evidence.report_identity import captured_body_key
from researchassistant.evidence.study_lineage import (
    LineageInput,
    StudyLineageNotice,
    build_study_lineage_notices,
)
from researchassistant.evidence.v3_admission import FindingPolicy
from researchassistant.evidence.v3_originals import OriginalDisplay, original_pairs
from researchassistant.evidence.v3_ranking import VerifiedFinding, rank_evidence
from researchassistant.storage.v3_checkpoint import Checkpoint


class Projection(V3Model):
    recommendations: RecommendationOrder
    rankings: tuple[Ranking, ...]
    revision: int
    evidence: tuple[VerifiedFinding, ...]
    withheld: tuple[Withheld, ...]
    pending: tuple[str, ...]
    mirrors: tuple[tuple[UUID, UUID], ...]
    lineage: tuple[StudyLineageNotice, ...]
    originals: tuple[OriginalDisplay, ...] = ()
    shared_work: tuple[tuple[UUID, UUID], ...]

    @property
    def analyzed(self) -> tuple[UUID, ...]:
        return tuple(dict.fromkeys(row.source.source_id for row in self.evidence))


def validated(
    state: Checkpoint, *, releasing: bool = False, damaged: frozenset[str] = frozenset()
) -> Projection:
    if releasing and (
        state.uncertain
        or state.budget.unresolved
        or state.live.analysis_pending
        or len(state.completed_sources) != len(state.assignments)
    ):
        raise ValueError("unfinished release")
    rows = []
    sources = []
    snapshots = {}
    withheld = []
    mirrors = []
    shared = []
    bodies = {}
    works = {}
    settled = {s.group.group_id: s for s in state.settlements}
    extracted = {e.source.source_id: e for e in state.extractions}
    for a in state.assignments:
        sid = a.source.source_id
        if not a.retrieval or sid not in extracted:
            continue
        if a.source.run != state.identity.ref:
            raise ValueError("foreign run or claim")
        a.check_origins(state.history)
        e = extracted[sid]
        policy = FindingPolicy(a, e)
        body = captured_body_key(a.snapshot)
        if e.mirror_of:
            mirrors.append((e.mirror_of, sid))
        sources.append(LineageInput(source_id=sid, source_url=a.snapshot.source_url))
        snapshots[sid] = a.snapshot
        for group in e.groups:
            s = settled.get(group.group_id)
            if not s:
                continue
            s.check_input(
                e,
                {
                    gid
                    for action in state.history.actions
                    if action.action_id in a.origin_ids
                    for gid in action.proposal.gap_ids
                },
            )
            for item in s.items:
                if isinstance(item, Withheld):
                    withheld.append(item)
                    continue
                result = policy.revalidate(item)
                if item.finding_id in damaged:
                    result = Withheld(
                        state="rejected", finding_id=item.finding_id, reason="projection_mismatch"
                    )
                if isinstance(result, Withheld):
                    if releasing:
                        raise ValueError("unsafe release evidence")
                    withheld.append(result)
                    continue
                first = bodies.setdefault((a.direction, body), sid) if body else sid
                if first != sid:
                    if (first, sid) not in mirrors:
                        mirrors.append((first, sid))
                    continue
                owner = works.setdefault(a.source.work_id, sid)
                if owner != sid and (owner, sid) not in shared:
                    shared.append((owner, sid))
                rows.append(
                    VerifiedFinding(
                        source=a.source,
                        direction=a.direction,
                        candidate=policy.candidates[item.finding_id],
                        item=result,
                    )
                )
    lineage = build_study_lineage_notices(tuple(sources), snapshots=snapshots)
    recommendations, rankings = rank_evidence(
        tuple(rows), state.identity.settings.directions, snapshots, lineage
    )
    return Projection(
        recommendations=recommendations,
        rankings=rankings,
        revision=state.live.revision,
        evidence=tuple(rows),
        withheld=tuple(withheld),
        pending=state.live.analysis_pending,
        mirrors=tuple(mirrors),
        lineage=lineage,
        originals=original_pairs(tuple(rows), state.assignments, state.pursuits),
        shared_work=tuple(shared),
    )


def read_evidence(path: Path, run_id: UUID, *, releasing: bool = False) -> Projection:
    """Read one committed version. Corrupt journal envelopes always fail closed."""
    from researchassistant.storage import store, v3_transactions
    from researchassistant.storage.store_schema import V3_FINDINGS_SCHEMA_VERSION

    damaged: set[str] = set()
    with store.open_read_only_store(path) as reader:
        if reader.compatibility.schema_version != V3_FINDINGS_SCHEMA_VERSION:
            raise ValueError("not a V3 database")
        identity = v3_transactions._identity(reader.connection, run_id)
        state = v3_transactions._restore(
            reader.connection, identity, damaged=None if releasing else damaged
        ).checkpoint()
    return validated(state, releasing=releasing, damaged=frozenset(damaged))


def final_order(state: Checkpoint, release_sha256: str) -> FinalOrder:
    """Freeze the same order against a specific pre-release journal revision."""
    view = validated(state, releasing=True)
    return FinalOrder(
        run=state.identity.ref,
        revision=view.revision,
        rankings=view.rankings,
        recommendations=view.recommendations,
        release_sha256=release_sha256,
    )
