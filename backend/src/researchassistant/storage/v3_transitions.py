"""Check owner, frontier and decision invariants on write and on replay."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from researchassistant.contracts.query_compiler import validate_compiled_action
from researchassistant.contracts.v3_actions import Action, Assignment
from researchassistant.contracts.v3_director import (
    Authorization,
    Invalidation,
    ReviewIntent,
    ReviewResult,
)
from researchassistant.contracts.v3_evidence import Admission, FinalOrder
from researchassistant.contracts.v3_pursuit import Pursuit
from researchassistant.contracts.v3_transition import (
    ActionDone,
    ExpansionGrant,
    FinalSettlement,
    OpenRound,
    RoundSettled,
    SearchIntentRecord,
    Stopping,
)
from researchassistant.providers.v3_budget import (
    BudgetFinish,
    BudgetRelease,
    BudgetStart,
    lost_planning,
    optional_followup,
)

if TYPE_CHECKING:
    from researchassistant.storage.v3_checkpoint import Checkpoint, Event, Replay


def remaining_gaps(cp: Checkpoint) -> tuple[str, ...]:
    if not any(r.stage == "reviewer" for r in cp.identity.settings.routes):
        addressed = {
            gid
            for s in cp.settlements
            for i in s.items
            if isinstance(i, Admission)
            for gid in i.assessment.addressed_gap_ids
        }
        return tuple(g.gap_id for g in cp.history.gaps if g.gap_id not in addressed)
    from researchassistant.storage.v3_evidence_status import evidence_status

    return evidence_status(cp).unresolved_gap_ids


def _legacy_two_misses(rounds: tuple[object, ...]) -> bool:
    misses = {
        s.progress.round_number
        for s in rounds
        if isinstance(s, RoundSettled) and not s.progress.improved
    }
    return any(n + 1 in misses for n in misses)


def two_misses(rounds: tuple[object, ...]) -> bool:
    # An empty start provides no evidence of diminishing returns. Allow the
    # remaining bounded rounds to seek a usable finding first.
    progress = [s.progress for s in rounds if isinstance(s, RoundSettled)]
    improved = {p.round_number for p in progress if p.improved}
    misses = {p.round_number for p in progress if not p.improved}
    return any(n + 1 in misses and any(i < n for i in improved) for n in misses)


def validate_transition(replay: Replay, event: Event) -> None:
    from researchassistant.storage.v3_progress import freeze_progress, round_progress

    events = replay.events
    opens = [e for e in events.values() if isinstance(e, OpenRound)]
    if "FinalSettlement" in events and not isinstance(event, FinalOrder):
        if isinstance(event, BudgetStart) and event.quote.work.stage in {"synthesizer", "reviewer"}:
            from researchassistant.providers.llm import LLMStage
            from researchassistant.providers.v3_final_binding import expected_final_bound
            from researchassistant.storage.v3_finalization import final_spec

            work = event.quote.work
            stage = LLMStage(work.stage)
            spec = final_spec(replay.checkpoint(), stage, work.owner)
            route = next(r for r in replay.identity.settings.routes if r.stage == work.stage)
            last_round = max((o.number for o in opens), default=1)
            if (
                work.prompt_sha256 != spec.binding
                or work.round_number != last_round
                or work.index != 0
                or work.size != 1
                or event.attempt is not None
                or work.bound
                != expected_final_bound(
                    replay.identity.run_id, work.owner, stage, spec.artifact, spec.output, route
                )
            ):
                raise ValueError("final dispatch differs from its bound evidence")
        elif isinstance(event, BudgetFinish):
            start = replay.budget.starts.get(event.physical_id)
            if not start or start.quote.work.stage not in {"synthesizer", "reviewer"}:
                raise ValueError("foreign final-stage receipt")
        else:
            raise ValueError("research already settled")
    elif isinstance(event, BudgetStart) and event.quote.work.stage in {"synthesizer", "reviewer"}:
        raise ValueError("final stages require a settled frontier")
    lost_followup = any(
        optional_followup(replay.budget.starts[pid].quote.work) for pid in replay.budget.unknown
    )
    if any(
        lost_planning(replay.budget.starts[pid].quote.work) for pid in replay.budget.unknown
    ) and (
        isinstance(event, (OpenRound, SearchIntentRecord, ReviewIntent, ExpansionGrant))
        or isinstance(event, BudgetStart)
        and event.quote.work.stage in {"search_agent", "research_director"}
    ):
        raise ValueError("lost follow-up cannot authorize further planning")
    if "Stopping" in events and isinstance(
        event, (OpenRound, SearchIntentRecord, ReviewIntent, Action, ExpansionGrant)
    ):
        raise ValueError("new work after stop")

    def authority() -> Authorization:
        last = next(
            (e for e in reversed(events.values()) if isinstance(e, (ReviewResult, ReviewIntent))),
            None,
        )
        if (
            not isinstance(last, ReviewResult)
            or not last.authorization
            or last.review_id != event.review_id
            or last.authorization.origin_round != len(opens)
            or any(
                isinstance(e, Invalidation) and e.review_id == last.review_id
                for e in events.values()
            )
        ):
            raise ValueError("missing or invalidated Director authorization")
        return last.authorization

    if (
        isinstance(event, BudgetRelease)
        and event.reason == "unused_at_stop"
        and ("Stopping" not in events or any(f"settled/{o.number}" not in events for o in opens))
    ):
        raise ValueError("cannot release active obligations")
    if isinstance(event, BudgetRelease) and event.reason == "round_drained":
        if not any(o.plan_id == event.plan_id and f"settled/{o.number}" in events for o in opens):
            raise ValueError("cannot retire unsettled round")
    if isinstance(event, (OpenRound, SearchIntentRecord)):
        if two_misses(tuple(events.values())):
            raise ValueError("consecutive settled misses")
        if isinstance(event, SearchIntentRecord):
            auth = authority()
            if (
                event.brief.round_number != len(opens) + 1
                or auth.decision.intent not in {"targeted", "broad"}
                or event.brief.gap_ids != tuple(g.gap_id for g in event.brief.view.gaps)
                or event.brief.view.run != replay.ref
                or event.brief.view.exact_claim != replay.identity.raw_claim
                or event.brief.priorities != auth.decision.priorities
                or event.brief.strategy != auth.decision.strategy
            ):
                raise ValueError("invalid search briefing")
            return
        if event.number != len(opens) + 1 or event.baseline != freeze_progress(replay.checkpoint()):
            raise ValueError("changed starting evidence or round")
        plan = replay.budget.plans.get(event.plan_id)
        if not plan or {q.work.owner for q in plan.quotes if q.work.stage == "page"} != {
            s.action.action_id for s in event.searches
        }:
            raise ValueError("unprotected web search")
        if not opens and not any(
            s.quote.work.stage == "planner"
            and s.quote.work.owner == replay.identity.run_id
            and (f := replay.budget.finishes.get(s.physical_id))
            and f.state == "completed"
            for s in replay.budget.starts.values()
        ):
            raise ValueError("missing initial Planner")
        limits = replay.identity.settings.round_limits
        if (
            sum(s.limit for s in event.searches) > limits.raw_per_round
            or sum(s.limit for o in [*opens, event] for s in o.searches) > limits.raw_per_run
        ):
            raise ValueError("raw result capacity exceeded")
        if opens:
            auth = authority()
            intent = events.get(f"search-intent/{event.review_id}")
            if (
                not isinstance(intent, SearchIntentRecord)
                or intent.review_id != auth.review_id
                or not any(
                    s.quote.work.owner == intent.owner
                    and s.quote.work.stage == "search_agent"
                    and (f := replay.budget.finishes.get(s.physical_id))
                    and f.state == "completed"
                    for s in replay.budget.starts.values()
                )
            ):
                raise ValueError("unsettled Search Agent")
            allowed = {p.gap_id for p in auth.decision.priorities} & set(
                remaining_gaps(replay.checkpoint())
            )
        seen = {
            (s.compiled.conceptual_query.provider, s.compiled.query_text.casefold())
            for o in opens
            for s in o.searches
        }
        lanes = Counter()
        for s in event.searches:
            validate_compiled_action(s.compiled)
            q = s.compiled.conceptual_query
            if not any(
                p.enabled and p.provider == q.provider.value and p.mode == s.compiled.mode
                for p in replay.identity.settings.providers
            ):
                raise ValueError("disabled query mode")
            key = q.provider, s.compiled.query_text.casefold()
            if key in seen or (
                opens and (not q.target_gap_ids or not set(q.target_gap_ids) <= allowed)
            ):
                raise ValueError("duplicate or stale search")
            seen.add(key)
            lanes[q.direction, q.provider] += 1
            if event.number >= 4 and (
                lanes[q.direction, q.provider] > 2 or sum(d == q.direction for d, _ in lanes) > 2
            ):
                raise ValueError("late search lane limit")
    if isinstance(event, ExpansionGrant):
        auth = authority()
        if (
            auth.decision.extension != event.kind
            or auth.decision.override_id != event.target_sha256
            or not any(
                a.action_id == event.parent_id
                and a.direction == event.direction
                and a.kind in {"search", "trace", "citation"}
                for a in replay.history.actions
            )
        ):
            raise ValueError("invalid expansion")
    if isinstance(event, Stopping) and (
        event.reason == "six_rounds"
        and len(opens) != 6
        or event.reason == "diminished_returns"
        # Older journals could stop after two empty rounds. Preserve replay.
        and not _legacy_two_misses(tuple(events.values()))
    ):
        raise ValueError("unsupported stopping reason")
    if isinstance(event, Stopping) and event.run != replay.ref:
        raise ValueError("foreign stop")
    if isinstance(event, FinalSettlement):
        stop = events.get("Stopping")
        cp = replay.checkpoint()
        if (
            not isinstance(stop, Stopping)
            or (
                stop.reason != event.reason
                and not (
                    stop.reason == "unknown"
                    and stop.detail == "Planning attempt did not produce an executable decision"
                    and event.reason == "no_path"
                    and lost_followup
                )
            )
            or event.run != replay.ref
            or event.revision != replay.revision
            or event.completed_sources != cp.completed_sources
            or event.unresolved_gaps
            != (
                remaining_gaps(cp)
                if any(r.stage == "reviewer" for r in cp.identity.settings.routes)
                else tuple(
                    g.gap_id
                    for g in cp.history.gaps
                    if g.gap_id
                    not in {
                        gid
                        for s in cp.settlements
                        for i in s.items
                        if isinstance(i, Admission)
                        for gid in i.assessment.addressed_gap_ids
                    }
                )
            )
            or cp.budget.blocking_unresolved
            or cp.budget.holds
            or cp.live.analysis_pending
            or len(cp.assignments) != len(cp.completed_sources)
            or any(f"settled/{o.number}" not in events for o in opens)
        ):
            raise ValueError("unfinished or inconsistent final settlement")
    if (
        isinstance(event, FinalOrder)
        and any(r.stage == "reviewer" for r in replay.identity.settings.routes)
        and (not event.publication or event.publication.policy != "researchassistant-v3-release-v2")
    ):
        if not event.publication:
            replay._legacy_ranks(event)
        raise ValueError("current publications require final review status")
    if isinstance(event, FinalOrder) and event.publication:
        from researchassistant.storage.v3_release import compile_release

        if event.publication.policy == "researchassistant-v3-release-v1" and not any(
            r.stage == "reviewer" for r in replay.identity.settings.routes
        ):
            from researchassistant.storage.v3_release_legacy import (
                compile_release as legacy_release,
            )

            if event != legacy_release(replay.checkpoint()):
                raise ValueError("historical publication differs from settled evidence")
        elif event != compile_release(replay.checkpoint()):
            raise ValueError("V3 publication differs from settled evidence")
    if isinstance(event, FinalOrder) and opens and "FinalSettlement" not in events:
        raise ValueError("release requires reconciled rounds")
    if not opens:
        if isinstance(event, (ActionDone, RoundSettled)):
            raise ValueError("no open round")
        return
    if isinstance(event, Action):
        if event.kind in {"citation", "trace"}:
            parent = next(
                (a for a in replay.history.actions if a.action_id == event.parent_id), None
            )
            if not any(isinstance(p, Pursuit) and p.action == event for p in events.values()):
                raise ValueError("missing frozen pursuit")
            if parent and parent.kind in {"citation", "trace"}:
                grant = events.get("ExpansionGrant")
                if (
                    not isinstance(grant, ExpansionGrant)
                    or grant.parent_id != parent.action_id
                    or grant.kind != event.kind
                    or any(
                        a.parent_id == parent.action_id and a.kind in {"citation", "trace"}
                        for a in replay.history.actions
                    )
                ):
                    raise ValueError("missing or consumed expansion grant")
        if f"settled/{event.round_number}" in events or (
            event.kind == "search" and not any(s.action == event for o in opens for s in o.searches)
        ):
            raise ValueError("action outside round authority")
    if isinstance(event, Assignment) and (
        f"settled/{event.round_number}" in events or f"done/{event.origin_ids[0]}" in events
    ):
        raise ValueError("late assignment after frontier")
    if isinstance(event, BudgetStart):
        w = event.quote.work
        if (
            f"settled/{w.round_number}" in events
            and w.stage not in {"research_director", "search_agent", "synthesizer", "reviewer"}
            or f"done/{w.owner}" in events
        ):
            raise ValueError("dispatch after settlement")
        if w.stage == "search_agent":
            intent = next(
                (
                    e
                    for e in events.values()
                    if isinstance(e, SearchIntentRecord)
                    and e.owner == w.owner
                    and e.brief.round_number == w.round_number
                ),
                None,
            )
            if (
                not isinstance(intent, SearchIntentRecord)
                or w.owner != intent.owner
                or "Stopping" in events
                or not {o.gap_id for o in intent.brief.priorities}
                <= set(remaining_gaps(replay.checkpoint()))
                or any(
                    isinstance(i, Invalidation) and i.review_id == intent.review_id
                    for i in events.values()
                )
            ):
                raise ValueError("stale Search Agent dispatch")
        if w.stage == "capture":
            owners = {
                a.action_id: a.direction
                for a in replay.history.actions
                if a.round_number == w.round_number and a.kind != "recovery"
            }
            if (
                w.owner in owners
                and sum(
                    1
                    for s in replay.budget.starts.values()
                    if s.quote.work.stage == "capture"
                    and owners.get(s.quote.work.owner) == owners[w.owner]
                )
                >= 30
            ):
                raise ValueError("directional capture capacity exceeded")
        if w.stage == "page":
            match = next(
                (s for o in opens for s in o.searches if s.action.action_id == w.owner), None
            )
            if (
                not match
                or match.action.round_number != w.round_number
                or match.compiled.conceptual_query.provider.value != w.bound.provider
                or w.bound.depth > match.limit
                or not set(match.action.proposal.gap_ids)
                <= set(remaining_gaps(replay.checkpoint()))
            ):
                raise ValueError("stale web dispatch")
    if isinstance(event, ActionDone):
        if not any(a.action_id == event.action_id for a in replay.history.actions) or any(
            replay.budget.starts[pid].quote.work.owner == event.action_id
            for pid in replay.budget.inflight | replay.budget.blocking_unknown
        ):
            raise ValueError("unknown or unsettled action")
    if isinstance(event, RoundSettled):
        n = event.progress.round_number
        frontier = tuple(a.action_id for a in replay.history.actions if a.round_number == n)
        if (
            n > len(opens)
            or event.frontier != frontier
            or any(f"done/{a}" not in events for a in frontier)
            or any(
                a.round_number == n and sid not in replay.completed
                for sid, a in replay.assigned.items()
            )
            or any(
                replay.budget.starts[p].quote.work.round_number == n
                and replay.budget.starts[p].quote.work.stage != "research_director"
                for p in replay.budget.inflight | replay.budget.blocking_unknown
            )
            or event.progress != round_progress(replay.checkpoint(), n, opens[n - 1].baseline)
        ):
            raise ValueError("unsettled frontier or inconsistent progress")
