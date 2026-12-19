"""Route remaining V3 source work through the shared budget owner."""

from dataclasses import dataclass
from uuid import UUID

from researchassistant.agents.v2_source_selection import protect_v3_source_queue
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.evidence.report_identity import same_captured_body
from researchassistant.providers.v3_admission import Decision, RunBudget
from researchassistant.providers.v3_budget import Work
from researchassistant.storage.v3_transactions import read_checkpoint


@dataclass(frozen=True)
class SelectionBatch:
    decision: Decision
    eligible: tuple[UUID, ...]
    already_owned: tuple[UUID, ...]
    mirrors: tuple[UUID, ...]


def select_v3_sources(
    budget: RunBudget,
    *,
    plan_id: UUID,
    ordered: tuple[tuple[Assignment, Work, Work], ...],
    selector: Work,
    early: bool = False,
    priority_pending: tuple[UUID, ...] = (),
) -> SelectionBatch:
    """Protect an ordered batch; callers refill using a fresh plan after settlement.

    Existing holds and started work keep their resource obligations. Selection
    does not dispatch work; the caller must journal its queue and honor the
    order of the returned held quotes. Never resend an uncertain attempt.
    """
    state = read_checkpoint(budget.path, budget.run.run_id)
    assigned = {a.source.source_id: a for a in state.assignments}
    if len({a.source.source_id for a, _, _ in ordered}) != len(ordered):
        raise ValueError("duplicate source queue")
    for a, extract, analyst in ordered:
        if assigned.get(a.source.source_id) != a:
            raise ValueError("source assignment is not the saved assignment")
        if (
            extract.owner != a.source.source_id
            or analyst.owner != a.source.source_id
            or extract.round_number != a.round_number
            or analyst.round_number != a.round_number
        ):
            raise ValueError("work does not belong to its assignment")
    if (
        len(set(priority_pending)) != len(priority_pending)
        or not set(priority_pending) <= assigned.keys()
    ):
        raise ValueError("unknown or duplicate priority source")
    priorities = {sid: i for i, sid in enumerate(priority_pending)}
    ordered = tuple(
        sorted(
            ordered, key=lambda entry: priorities.get(entry[0].source.source_id, len(priorities))
        )
    )
    saved = next((h for h in state.budget.holds if h.plan_id == plan_id), None)
    if saved:
        supplied = {w.key: w for _, e, a in ordered for w in (e, a)}
        supplied[selector.key] = selector
        if any(supplied.get(q.work.key) != q.work for q in saved.quotes):
            raise ValueError("saved selection differs from supplied queue")
        requested = [w.key for _, e, a in ordered for w in (e, a)]
        retained = [q.work.key for q in saved.quotes if q.work.stage != "source_selection"]
        if retained != [key for key in requested if key in set(retained)]:
            raise ValueError("saved selection priority differs from supplied queue")
        ids = tuple(
            dict.fromkeys(q.work.owner for q in saved.quotes if q.work.stage == "extractor")
        )
        return SelectionBatch(
            decision=Decision(hold=saved, rejected=(), replayed=True),
            eligible=ids,
            already_owned=ids,
            mirrors=(),
        )
    owned = set(state.completed_sources)
    owned.update(a.source.source_id for a in state.attempts)
    owned.update(
        q.work.owner
        for h in state.budget.holds
        for q in h.quotes
        if q.work.stage in {"extractor", "analyst"}
    )
    owned.update(
        s.quote.work.owner
        for s in state.budget.starts
        if s.quote.work.stage in {"extractor", "analyst"}
    )
    occupied = [a for sid, a in assigned.items() if sid in owned]
    eligible = []
    mirrors = []
    already = []
    for a, extract, analyst in ordered:
        sid = a.source.source_id
        if sid in owned:
            already.append(sid)
        elif any(same_captured_body(a.snapshot, other.snapshot) for other in occupied):
            mirrors.append(sid)
        else:
            occupied.append(a)
            eligible.append((a, extract, analyst))
    if early:
        # A still-unavailable higher-priority source keeps its place in the early four.
        reserved = set(priority_pending) - owned - {a.source.source_id for a, _, _ in eligible}
        eligible = eligible[: max(0, 4 - len(owned & assigned.keys()) - len(reserved))]
    decision = (
        protect_v3_source_queue(
            budget,
            plan_id=plan_id,
            ordered=tuple((e, a) for _, e, a in eligible),
            selector=selector,
        )
        if eligible
        else Decision(hold=None, rejected=())
    )
    return SelectionBatch(
        decision=decision,
        eligible=tuple(q.work.owner for q in decision.hold.quotes if q.work.stage == "extractor")
        if decision.hold
        else (),
        already_owned=tuple(already),
        mirrors=tuple(mirrors),
    )
