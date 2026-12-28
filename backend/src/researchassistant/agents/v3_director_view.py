"""Build a bounded Director input directly from the replayed checkpoint.

Byte counting provides a conservative upper bound for byte-based tokenizers. The
claim, budget and source count are mandatory; oversized mandatory input fails
closed instead of silently changing the claim or financial state.
"""

import json
from itertools import zip_longest
from uuid import UUID

from researchassistant.contracts.v3_director_view import DirectorObservation, DirectorView
from researchassistant.contracts.v3_evidence import Admission, Withheld
from researchassistant.storage.v3_checkpoint import Checkpoint

MAX_VIEW_BYTES = 16000


def assessed_sources(checkpoint: Checkpoint) -> tuple[UUID, ...]:
    """Count a source once, regardless of the number of settled groups."""
    settled = {
        s.group.source.source_id
        for s in checkpoint.settlements
        if any(
            isinstance(i, Admission) or (isinstance(i, Withheld) and i.assessment is not None)
            for i in s.items
        )
    }
    return tuple(sorted(set(checkpoint.completed_sources) & settled, key=str))


def build_director_view(
    checkpoint: Checkpoint,
    *,
    closed_gap_ids: tuple[str, ...] = (),
    leads: tuple[str, ...] = (),
    prior_decisions: tuple[str, ...] = (),
    pending: tuple[str, ...] = (),
    previous_sources: tuple[UUID, ...] = (),
    max_bytes: int = MAX_VIEW_BYTES,
) -> DirectorView:
    from researchassistant.storage.v3_projection import validated

    verified = {r.item.finding_id for r in validated(checkpoint).evidence}
    observations = []
    failures = []
    for settlement in checkpoint.settlements:
        for item in settlement.items:
            if isinstance(item, Admission) and item.finding_id in verified:
                a = item.assessment
                observations.append(
                    DirectorObservation(
                        source_id=settlement.group.source.source_id,
                        finding_id=a.finding_id,
                        statement=a.statement,
                        relationship=a.relationship,
                        limitations=a.limitations,
                        score=a.axes.relevance,
                        claim_fit=a.review.claim_fit if a.review else None,
                        quality=a.axes.evidence_quality,
                        directness=a.axes.directness,
                        entailment=a.axes.entailment,
                        new=settlement.group.source.source_id not in previous_sources,
                    )
                )
            elif isinstance(item, Withheld):
                failures.append(f"{item.finding_id}: {item.state}: {item.reason}")
    rank = {}
    from researchassistant.storage.v3_projection import validated

    if observations:
        for position, entry in enumerate(validated(checkpoint).rankings):
            for finding_id in entry.finding_ids:
                rank.setdefault(finding_id, position)
    strongest = sorted(
        observations,
        key=lambda o: (rank.get(o.finding_id, 10000), -o.score, str(o.source_id), o.finding_id),
    )
    recent = sorted(
        (o for o in observations if o.new), key=lambda o: (str(o.source_id), o.finding_id)
    )
    observations = []
    seen = set()
    for pair in zip_longest(strongest, recent):
        for item in pair:
            if item is not None and item.finding_id not in seen:
                observations.append(item)
                seen.add(item.finding_id)
    failures.extend(
        f"{o.attempt.physical_id}: {o.state}" for o in checkpoint.outcomes if o.state != "completed"
    )
    failures.extend(
        f"{a.physical_id}: unknown"
        for a in checkpoint.uncertain
        if not any(o.attempt == a for o in checkpoint.outcomes)
    )
    work = {s.physical_id: s.quote.work for s in checkpoint.budget.starts}
    failures.extend(
        f"{work[f.physical_id].stage}/{work[f.physical_id].owner}: {f.state}"
        for f in checkpoint.budget.finishes
        if f.state != "completed"
    )
    from researchassistant.contracts.v3_transition import ActionDone, OpenRound

    completed = {e.action_id: e.outcome for e in checkpoint.rounds if isinstance(e, ActionDone)}
    searches = [s for o in checkpoint.rounds if isinstance(o, OpenRound) for s in o.searches]
    failures.extend(
        f"{s.action.action_id} {s.compiled.query_text[:160]}: {completed[s.action.action_id]}"
        for s in searches
        if completed.get(s.action.action_id) in {"access", "failure", "empty"}
    )
    pending = (
        *pending,
        *(
            f"{s.action.action_id} {s.compiled.query_text[:160]}"
            for s in searches
            if s.action.action_id not in completed
        ),
    )
    entries = {
        "gaps": tuple(g for g in checkpoint.history.gaps if g.gap_id not in closed_gap_ids),
        "observations": tuple(observations),
        "failed_attempts": tuple(sorted(failures)),
        "prior_decisions": prior_decisions,
        "leads": leads,
        "pending": tuple(checkpoint.live.analysis_pending) + pending,
    }
    selected: dict[str, tuple] = {k: () for k in entries}
    assessed = assessed_sources(checkpoint)

    def make() -> DirectorView:
        return DirectorView(
            run=checkpoint.identity.ref,
            exact_claim=checkpoint.identity.raw_claim,
            enabled_lanes=checkpoint.identity.settings.directions.enabled_directions,
            assessed_sources=assessed[:32],
            budget=json.dumps(
                {
                    "balances": [
                        b.model_dump(mode="json")
                        for b in checkpoint.budget.balances
                        if not b.resource.startswith("source/")
                    ],
                    "unresolved_count": len(checkpoint.budget.unresolved),
                    "unmeasured_count": len(checkpoint.budget.unmeasured),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
            omitted=tuple((k, len(v) - len(selected[k])) for k, v in entries.items())
            + (("assessed_sources", max(0, len(assessed) - 32)),),
            **selected,
        )

    def size() -> int:
        return len(make().model_dump_json().encode("utf-8"))

    if size() > max_bytes:
        raise ValueError("mandatory Director input exceeds budget")
    for index in range(max(map(len, entries.values()), default=0)):
        for key, values in entries.items():
            if index >= len(values):
                continue
            selected[key] += (values[index],)
            if size() > max_bytes:
                selected[key] = selected[key][:-1]
    return make()
