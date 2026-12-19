"""The run owner freezes all origin links before handing a work to Scout."""

from uuid import UUID

from researchassistant.contracts.v3_director import Opportunities
from researchassistant.contracts.v3_evidence import Admission
from researchassistant.contracts.v3_lookup import LookupSkip, ParsedLookup
from researchassistant.contracts.v3_priority import PriorityAction, PrioritySignal, PrioritySignals
from researchassistant.contracts.v3_pursuit import Lead, Pursuit
from researchassistant.contracts.v3_transition import ExpansionGrant, RoundSettled, Stopping
from researchassistant.evidence.v3_references import local_candidates, qualifies, rank_score
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_transitions import remaining_gaps


def freeze(budget: RunBudget, lead: Lead, *, review: UUID | None = None) -> Pursuit:
    return freeze_many(budget, (lead,), review=review)[0]


def freeze_many(
    budget: RunBudget, leads: tuple[Lead, ...], *, review: UUID | None = None
) -> tuple[Pursuit, ...]:
    if review and len(leads) != 1:
        raise ValueError("a Director grant names one target")
    results = []
    with journal.budget_transaction(budget.path, budget.run) as (conn, r):
        for lead in dict.fromkeys(leads):
            saved = r.events.get("pursuit/" + lead.key + ("/grant" if review else ""))
            if isinstance(saved, Pursuit):
                results.append(saved)
                continue
            budget.scheduler.check_cancelled()
            if review:
                a = r.assigned[lead.parent.source_id]
                journal.publish(
                    conn,
                    r,
                    ExpansionGrant(
                        review_id=review,
                        parent_id=a.origin_ids[0],
                        direction=a.direction,
                        kind="trace" if lead.relation == "original" else "citation",
                        target_sha256=lead.key,
                        depth=r.visits.depth[
                            r.visits.aliases["source:" + str(lead.parent.source_id)]
                        ]
                        + 1,
                    ),
                    budget.clock(),
                )
            decision = r.visits.decide(r, lead, review)
            journal.publish(conn, r, decision, budget.clock())
            if decision.action:
                journal.publish(conn, r, decision.action, budget.clock())
            results.append(decision)
    return tuple(results)


def investigate(budget: RunBudget, source_id: UUID) -> tuple[Pursuit, ...]:
    cp = journal.read_checkpoint(budget.path, budget.run.run_id)
    a = next(a for a in cp.assignments if a.source.source_id == source_id)
    # The production owner investigates only completed sources. A prior local
    # nomination was committed atomically: use its frozen order and scores on
    # restart rather than re-nominating as gap coverage changes.
    prior = tuple(
        p for p in cp.pursuits if p.parent == a.source and not p.lookup_id and not p.grant
    )
    if prior and source_id in cp.completed_sources:
        return prior
    extraction = next((e for e in cp.extractions if e.source == a.source), None)
    admitted = tuple(
        i
        for s in cp.settlements
        if s.group.source == a.source
        for i in s.items
        if isinstance(i, Admission)
    )
    gaps = tuple(
        g for g in cp.history.gaps if g.direction == a.direction and g.gap_id in remaining_gaps(cp)
    )
    refs = local_candidates(a, extraction, cp.identity.raw_claim, gaps, search=budget.retrieval)
    results = []
    for item in refs:
        try:
            target = item.reference.target()
        except ValueError:
            continue
        explicit = bool(
            extraction
            and any(
                p.sentence_id == item.sentence_id
                and p.literal.casefold()
                in {
                    item.pointer.casefold(),
                    (target.doi or "").casefold(),
                    (target.url or "").casefold(),
                }
                for c in extraction.candidates
                for p in c.pointers
            )
        )
        trace = explicit or item.attributed and (item.signals.relevance or 0) >= 0.5
        citation = qualifies(
            admitted,
            actionable=bool(target.aliases),
            identifiable_references=True,
            relevant_attribution=trace and (item.signals.relevance or 0) >= 0.5,
            gap_match=(item.signals.gap or 0) >= 0.5,
        )
        for relation, eligible in ((item.reference.relation, citation), ("original", trace)):
            if eligible:
                lead = Lead(
                    parent=a.source,
                    target=target,
                    relation=relation,
                    context=item.context[:4096],
                    sentence_id=item.sentence_id,
                    pointer=item.pointer[:4096],
                    uncertain=item.uncertain,
                    score=rank_score(item.signals),
                )
                results.append(lead)
    if not results:
        journal.append(
            budget.path,
            budget.run,
            LookupSkip(
                parent=a.source,
                relation="cited",
                status="no_useful_reference"
                if cp.identity.settings.expansion_permissions.seed_expansion_enabled
                else "disabled",
            ),
            budget.clock(),
        )
        return ()
    return freeze_many(budget, tuple(results))


def expansion_options(cp: Checkpoint, base: Opportunities) -> Opportunities:
    """Supply unresolved citations as leads, never as an executable search instruction."""
    used = any(isinstance(x, (ExpansionGrant, Stopping)) for x in cp.rounds)
    settled = {x.progress.round_number for x in cp.rounds if isinstance(x, RoundSettled)}
    leads = list(base.leads)
    options = list(base.options)
    seen = {x.action_id for x in options}
    for record in cp.lookups:
        if not isinstance(record, (LookupSkip, ParsedLookup)):
            continue
        method = (
            record.relation if isinstance(record, LookupSkip) else record.intent.lookup.relation
        )
        source = record.parent if isinstance(record, LookupSkip) else record.intent.parent
        if method != "exact" and record.status in {
            "unresolved",
            "no_useful_reference",
            "missing_identity",
        }:
            leads.append(
                f"Unresolved citation from {source.source_id}. "
                "Consider ordinary search if a material gap remains."
            )
    owners = {a.source: a.round_number for a in cp.assignments}
    for p in cp.pursuits:
        if p.status == "unresolved" and p.relation != "original":
            leads.append(f"Unresolved citation from {p.parent.source_id}: {p.context[:160]}")
        if (
            used
            or p.status not in {"depth", "quota"}
            or p.depth > 2
            or owners.get(p.parent) != base.round_number
            or owners.get(p.parent) in settled
            or not p.target.location
            or p.lead.key in seen
        ):
            continue
        if any(
            other.action and set(other.target.aliases).intersection(p.target.aliases)
            for other in cp.pursuits
        ):
            continue
        kind = "trace" if p.relation == "original" else "citation"
        leads.append(
            f"Optional {kind} extension {p.lead.key} from {p.parent.source_id} "
            f"to {p.target.aliases[0][:150]}. Use override_id and justification."
        )
        seen.add(p.lead.key)
        signals = PrioritySignals(
            usefulness=PrioritySignal(value=100 * p.score, scale="0-100")
            if p.score is not None
            else None
        )
        options.append(PriorityAction(action_id=p.lead.key, signals=signals))
    return base.model_copy(update={"options": tuple(options), "leads": tuple(dict.fromkeys(leads))})
