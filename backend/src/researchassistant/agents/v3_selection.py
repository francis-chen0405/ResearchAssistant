"""Route remaining V3 source work through the shared budget owner."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from pydantic import BaseModel

from researchassistant.agents.v2_source_selection import protect_v3_source_queue
from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.research_discovery import ScoutCandidate
from researchassistant.contracts.research_selection import V2SourceSelectionModelOutput
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import V3Model
from researchassistant.evidence.report_identity import same_captured_body
from researchassistant.providers.llm import (
    GenerationSettings,
    LLMProvider,
    LLMRequest,
    LLMStage,
    load_prompt_file,
    render_stage_prompt,
)
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    Decision,
    RunBudget,
)
from researchassistant.providers.v3_budget import Work
from researchassistant.storage.v3_transactions import read_checkpoint


def frontier_capacity(budget: RunBudget, steps: tuple[tuple[Work, ...], ...]) -> int:
    """Estimate the affordable prefix without reserving or dispatching work.

    Actual capture and downstream reservations still pass through the budget owner.
    """
    from researchassistant.providers.v3_admission import Estimates

    with budget._transaction() as (conn, replay):
        estimates = Estimates(conn)
        quotes = ()
        count = 0
        for group in steps:
            trial = (*quotes, *(estimates.quote(w) for w in group))
            if replay.budget.check(trial):
                break
            quotes = trial
            count += 1
        return count


class FrontierInput(V3Model):
    claim: str
    candidates: tuple[ScoutCandidate, ...]
    gaps: tuple[tuple[str, str], ...]


def prioritize_frontier(
    budget: RunBudget,
    *,
    action_id: UUID,
    round_number: int,
    candidates: tuple[ScoutCandidate, ...],
    gaps: tuple[tuple[str, str], ...],
    steps: tuple[tuple[Work, ...], ...],
    provider: LLMProvider,
    limit: int | None = None,
    legacy_ids: tuple[UUID, ...] = (),
) -> tuple[UUID, ...]:
    """One bounded selection at the capture frontier when full protection cannot fit.

    The saved physical result fixes the order on replay. Captured or protected work
    is never reassigned by this advisory decision.
    """
    ids = tuple(c.item_id for c in candidates)
    if len(ids) != len(steps) or len(set(ids)) != len(ids):
        raise ValueError("invalid frontier")
    if len(ids) < 2:
        return ids
    stage = LLMStage.SOURCE_SELECTION
    prompt = load_prompt_file(prompt_resource("v3_source_selection_v1.md"), expected_stage=stage)
    # Discovery metadata may be large. Keep whole candidate records within the
    # input budget and leave the remaining candidates in their original order.
    compact = []
    for candidate in candidates:
        item = candidate.model_copy(
            update={
                "title": candidate.title[:200] if candidate.title else None,
                "snippet": candidate.snippet[:300] if candidate.snippet else None,
                "abstract": candidate.abstract[:500] if candidate.abstract else None,
                "authors": tuple(a[:80] for a in candidate.authors[:3]),
            }
        )
        trial = FrontierInput(claim=budget.run.raw_claim, candidates=(*compact, item), gaps=gaps)
        if len(trial.model_dump_json().encode()) > 24000:
            break
        compact.append(item)
    if len(compact) < 2:
        return ids
    shown = tuple(c.item_id for c in compact)
    data = FrontierInput(claim=budget.run.raw_claim, candidates=tuple(compact), gaps=gaps)
    request = LLMRequest(
        run_id=budget.run.run_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=render_stage_prompt(prompt, data, V2SourceSelectionModelOutput),
        input_artifact=data,
        input_artifact_ids=shown,
        requested_output_type=V2SourceSelectionModelOutput,
        model_alias=budget.routing.preflight().for_stage(stage).logical_alias,
        generation=GenerationSettings(temperature=None),
    )
    owner = uuid5(action_id, "source-selection-frontier-v1")
    selector = budget.model_work(request, owner=owner, round_number=round_number)
    state = read_checkpoint(budget.path, budget.run.run_id)
    start = next((s for s in state.budget.starts if s.quote.work.key == selector.key), None)
    finish = next(
        (f for f in state.budget.finishes if start and f.physical_id == start.physical_id),
        None,
    )
    if start:
        if start.quote.work != selector:
            # Older runs selected from Retrieve decisions only. Reconstruct that
            # frontier when its physical selector already owns the request.
            if len(legacy_ids) >= 2 and set(legacy_ids) < set(ids):
                by_id = dict(zip(ids, zip(candidates, steps, strict=True), strict=True))
                return prioritize_frontier(
                    budget,
                    action_id=action_id,
                    round_number=round_number,
                    candidates=tuple(by_id[sid][0] for sid in legacy_ids),
                    gaps=gaps,
                    steps=tuple(by_id[sid][1] for sid in legacy_ids),
                    provider=provider,
                    limit=limit,
                )
            raise ValueError("changed frontier selection input")
        if not finish or finish.state == "unknown":
            raise RuntimeError("frontier selection outcome is unknown")
    else:
        # A replay of an all-fit page must not introduce a new selector call.
        if any(
            s.quote.work.stage == "capture" and s.quote.work.owner == action_id
            for s in state.budget.starts
        ):
            return ids
        count = frontier_capacity(budget, steps)
        if limit is not None:
            count = min(count, limit)
        if count == 0 or count == len(ids):
            return ids
        # Only select if the selector and at least one useful source can fit.
        if not any(frontier_capacity(budget, ((selector, *step),)) for step in steps):
            return ids

        def validate(output: BaseModel) -> BaseModel:
            if not isinstance(output, V2SourceSelectionModelOutput) or any(
                r.source_id not in shown or not set(r.gap_ids) <= {g[0] for g in gaps}
                for r in output.recommendations
            ):
                raise ValueError("invalid frontier recommendations")
            directions = {c.item_id: c.direction for c in candidates}
            # Gap IDs are supplied in the same action direction as the candidates.
            if len(directions) != len(ids):
                raise ValueError("duplicate frontier candidates")
            return output

        try:
            budget.dispatch_model(
                request,
                owner=owner,
                round_number=round_number,
                provider=provider,
                validate_output=validate,
            )
        except Exception as exc:
            state = read_checkpoint(budget.path, budget.run.run_id)
            start = next(
                (s for s in state.budget.starts if s.quote.work.key == selector.key),
                None,
            )
            finish = next(
                (f for f in state.budget.finishes if start and f.physical_id == start.physical_id),
                None,
            )
            if start and (not finish or finish.state == "unknown"):
                raise
            if isinstance(exc, AdmissionDenied) and exc.reason.reason in {
                "unknown_outcome",
                "wait_for_settlement",
            }:
                raise
            if not start and not isinstance(exc, AdmissionDenied):
                raise
            return ids
        state = read_checkpoint(budget.path, budget.run.run_id)
        start = next(s for s in state.budget.starts if s.quote.work.key == selector.key)
        finish = next(f for f in state.budget.finishes if f.physical_id == start.physical_id)
    if not finish or finish.state != "completed" or not finish.result_json:
        return ids
    output = V2SourceSelectionModelOutput.model_validate_json(finish.result_json)
    recommended = tuple(r.source_id for r in output.recommendations)
    if not set(recommended) <= set(shown) or any(
        not set(r.gap_ids) <= {g[0] for g in gaps} for r in output.recommendations
    ):
        raise ValueError("invalid saved frontier recommendations")
    return (*recommended, *(sid for sid in ids if sid not in recommended))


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
            ordered,
            key=lambda entry: priorities.get(entry[0].source.source_id, len(priorities)),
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
