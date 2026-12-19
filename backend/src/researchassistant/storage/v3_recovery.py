"""Replay-time recovery authority; all checks use the durable journal."""

from typing import TYPE_CHECKING

from researchassistant.contracts.v3_actions import Action, Assignment
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_recovery import RecoveryBinding, RecoveryPlan
from researchassistant.providers.v3_budget import BudgetFinish, BudgetStart

if TYPE_CHECKING:
    from researchassistant.storage.v3_checkpoint import Event, Replay


def _contains_url(value: object, url: str) -> bool:
    if isinstance(value, str):
        return value == url
    if isinstance(value, dict):
        return any(_contains_url(v, url) for v in value.values())
    if isinstance(value, (tuple, list)):
        return any(_contains_url(v, url) for v in value)
    return False


def validate_recovery(replay: "Replay", event: "Event") -> None:
    events = tuple(replay.events.values())
    plans = [e for e in events if isinstance(e, RecoveryPlan)]
    bindings = [e for e in events if isinstance(e, RecoveryBinding)]
    actions = [e for e in events if isinstance(e, Action)]
    starts = [e for e in events if isinstance(e, BudgetStart)]
    finishes = [e for e in events if isinstance(e, BudgetFinish)]
    assignments = [e for e in events if isinstance(e, Assignment)]
    if isinstance(event, RecoveryPlan):
        if event.run != replay.ref or sum(p.work_id == event.work_id for p in plans) != 1:
            raise ValueError("foreign or duplicate recovery plan")
        for loc in event.alternatives:
            if not any(
                fingerprint(e) == loc.observation_sha256
                and _contains_url(e.model_dump(mode="json"), loc.request.url)
                for e in events
                if e is not event
            ):
                raise ValueError("alternative lacks a saved observation")
        if any(
            p is not event
            and p.parent_id == event.parent_id
            and {fingerprint(x.request) for x in p.alternatives}
            & {fingerprint(x.request) for x in event.alternatives}
            for p in plans
        ):
            raise ValueError("ambiguous recovery location")
        parent = next((a for a in replay.history.actions if a.action_id == event.parent_id), None)
        start = next((s for s in starts if s.quote.work.key == event.initial_work_key), None)
        if (
            not parent
            or not start
            or start.quote.work.owner != parent.action_id
            or start.quote.work.stage != "capture"
            or not any(
                f.physical_id == start.physical_id and f.state in {"completed", "failed"}
                for f in finishes
            )
        ):
            raise ValueError("recovery requires settled initial capture")
        finished = next(f for f in finishes if f.physical_id == start.physical_id)
        if finished.capture and finished.capture.request.url != event.initial_url:
            raise ValueError("initial location differs from capture")
        if any(a.source.work_id == event.work_id for a in assignments):
            raise ValueError("work already assigned")
    if isinstance(event, Action) and event.kind == "recovery":
        if not any(p.parent_id == event.parent_id for p in plans):
            raise ValueError("recovery action lacks plan")
    if isinstance(event, BudgetStart) and event.quote.work.stage == "capture":
        action = next(
            (a for a in actions if a.action_id == event.quote.work.owner and a.kind == "recovery"),
            None,
        )
        if action:
            candidates = [p for p in plans if p.parent_id == action.parent_id]
            matched = [
                p
                for p in candidates
                if action.input_sha256 == event.quote.work.bound.request_sha256
                and any(fingerprint(x.request) == action.input_sha256 for x in p.alternatives)
            ]
            if len(matched) != 1:
                raise ValueError("ambiguous or changed recovery request")
            plan = matched[0]
            sibling_ids = {
                a.action_id
                for a in actions
                if a.kind == "recovery"
                and a.parent_id == plan.parent_id
                and any(fingerprint(x.request) == a.input_sha256 for x in plan.alternatives)
            }
            siblings = [
                s
                for s in starts
                if s.quote.work.stage == "capture" and s.quote.work.owner in sibling_ids
            ]
            if len(siblings) > 2 or len(
                {s.quote.work.bound.request_sha256 for s in siblings}
            ) != len(siblings):
                raise ValueError("recovery quota or duplicate request")
    if isinstance(event, BudgetFinish) and event.capture:
        start = next((s for s in starts if s.physical_id == event.physical_id), None)
        action = next(
            (
                a
                for a in actions
                if start and a.action_id == start.quote.work.owner and a.kind == "recovery"
            ),
            None,
        )
        if action:
            plan = next(
                p
                for p in plans
                if p.parent_id == action.parent_id
                and any(fingerprint(x.request) == action.input_sha256 for x in p.alternatives)
            )
            if event.capture.request.url not in {x.request.url for x in plan.alternatives}:
                raise ValueError("capture location not authorized for recovery")
    if isinstance(event, RecoveryBinding):
        plan = next((p for p in plans if p.work_id == event.work_id), None)
        action = next(
            (
                a
                for a in actions
                if a.action_id == event.recovery_action_id and a.kind == "recovery"
            ),
            None,
        )
        old = replay.captures.get(event.previous_snapshot_id)
        new = replay.captures.get(event.replacement_snapshot_id)
        previous_bindings = [b for b in bindings if b.work_id == event.work_id and b is not event]
        initial = next(
            (
                f
                for f in finishes
                if f.capture and plan and f.capture.work_key == plan.initial_work_key
            ),
            None,
        )
        expected_previous = (
            previous_bindings[-1].replacement_snapshot_id
            if previous_bindings
            else (initial.capture.snapshot.snapshot_id if initial else None)
        )
        if (
            event.run != replay.ref
            or not plan
            or not action
            or action.parent_id != plan.parent_id
            or not old
            or not new
            or new[0] != action.action_id
            or event.previous_snapshot_id != expected_previous
            or new[1].word_count <= old[1].word_count
            or any(a.source.work_id == event.work_id for a in assignments)
        ):
            raise ValueError("invalid or late fuller replacement")
    if isinstance(event, Assignment):
        plan = next((p for p in plans if p.work_id == event.source.work_id), None)
        related = [b for b in bindings if b.work_id == event.source.work_id]
        if plan:
            initial = next(
                (
                    f.capture.snapshot
                    for f in finishes
                    if f.capture and f.capture.work_key == plan.initial_work_key
                ),
                None,
            )
            recovery_ids = {
                a.action_id
                for a in actions
                if a.kind == "recovery"
                and a.parent_id == plan.parent_id
                and any(fingerprint(x.request) == a.input_sha256 for x in plan.alternatives)
            }
            candidates = [snap for owner, snap in replay.captures.values() if owner in recovery_ids]
            current = (
                replay.captures.get(related[-1].replacement_snapshot_id)[1] if related else initial
            )
            if current and any(snap.word_count > current.word_count for snap in candidates):
                raise ValueError("fuller capture must be bound before assignment")
        if plan and related and event.source.snapshot_id != related[-1].replacement_snapshot_id:
            raise ValueError("assignment must use bound replacement")
