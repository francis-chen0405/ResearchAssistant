"""Read-only progress derived from a replayed checkpoint and its evidence view."""

from decimal import Decimal
from uuid import UUID

from researchassistant.contracts.model_contracts import RunStatus
from researchassistant.contracts.v3_actions import Gap
from researchassistant.contracts.v3_common import V3Model
from researchassistant.contracts.v3_transition import (
    FinalSettlement,
    OpenRound,
    Stopping,
)
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_projection import Projection
from researchassistant.storage.v3_rows import V3Row, rows, screening
from researchassistant.storage.v3_timeline import V3Timeline, timeline


class V3Balance(V3Model):
    resource: str
    limit: Decimal
    spent: Decimal
    committed: Decimal
    held: Decimal
    forecast: Decimal
    remaining: Decimal


class V3BudgetProgress(V3Model):
    balances: tuple[V3Balance, ...]
    unresolved: tuple[UUID, ...]
    unmeasured: tuple[UUID, ...]
    unusable_results: int
    forecast_errors: tuple[tuple[UUID, Decimal, int], ...]


class V3Metrics(V3Model):
    rounds: int
    actions: int
    logical_searches: int
    physical_attempts: int
    screened_references: int | None
    unique_works: int | None
    captures: int
    analyzed_sources: int
    admitted_findings: int
    quotes: int
    confirmed_studies: int | None
    pending_groups: int
    gaps: tuple[Gap, ...]
    unresolved_gap_ids: tuple[str, ...] | None
    stop: Stopping | None
    budget: V3BudgetProgress
    timeline: V3Timeline | None = None


def terminal_status(state: Checkpoint, saved: RunStatus, view: Projection) -> RunStatus:
    """Preserve the manifest while identifying settled runs without a publishable brief."""
    if saved == RunStatus.COMPLETED and not (state.release and state.release.publication):
        return RunStatus.BLOCKED
    final = state.rounds[-1] if state.rounds else None
    if saved in (RunStatus.PLANNED, RunStatus.RUNNING) and isinstance(final, FinalSettlement):
        if final.reason == "cancelled":
            return RunStatus.CANCELLED
        if final.reason == "failure":
            return RunStatus.FAILED
        if final.reason in ("unknown", "invalid") or not view.evidence:
            return RunStatus.BLOCKED
    return saved


def metrics(
    state: Checkpoint, view: Projection, inventory: tuple[V3Row, ...] | None = None
) -> V3Metrics:
    """Count saved facts; unavailable study and screening totals stay unknown."""
    if view.revision != state.live.revision or any(
        row.source.run != state.identity.ref for row in view.evidence
    ):
        raise ValueError("projection does not belong to checkpoint")
    final = next((e for e in state.rounds if isinstance(e, FinalSettlement)), None)
    stop = next((e for e in state.rounds if isinstance(e, Stopping)), None)
    linked = {item for p in state.linked for batch in p.batches for item in batch}
    screened = screening(state)
    studies = {f.item.study_id for f in view.evidence}
    if inventory is None:
        inventory = rows(state, view)
    failed = {f.physical_id for f in state.budget.finishes if f.state == "pre_dispatch_failure"}
    return V3Metrics(
        timeline=timeline(state, evidence=bool(view.evidence)),
        rounds=sum(isinstance(e, OpenRound) for e in state.rounds),
        actions=len(state.history.actions),
        logical_searches=sum(a.kind == "search" for a in state.history.actions),
        physical_attempts=(
            sum(s.physical_id not in failed for s in state.budget.starts)
            if state.budget.starts
            else len(state.attempts)
        ),
        screened_references=sum(screened.get(i) in {"retrieve", "skip", "maybe"} for i in linked)
        if state.pursuits or linked
        else None,
        unique_works=len({r.work_id for r in inventory if not r.audit_id}),
        captures=len(
            {a.source.snapshot_id for a in state.assignments}
            | {f.capture.snapshot.snapshot_id for f in state.budget.finishes if f.capture}
        ),
        analyzed_sources=len(
            {
                settlement.group.source.work_id
                for settlement in state.settlements
                if any(item.assessment is not None for item in settlement.items)
            }
        ),
        admitted_findings=len(view.evidence),
        quotes=sum(len(row.candidate.quotes) for row in view.evidence),
        confirmed_studies=len(studies) if studies and None not in studies else None,
        pending_groups=len(state.live.analysis_pending),
        gaps=state.history.gaps,
        unresolved_gap_ids=final.unresolved_gaps if final else None,
        stop=stop,
        budget=V3BudgetProgress(
            balances=tuple(
                V3Balance(**{k: getattr(b, k) for k in V3Balance.model_fields})
                for b in state.budget.balances
            ),
            unresolved=state.budget.unresolved,
            unmeasured=state.budget.unmeasured,
            unusable_results=state.budget.unusable_results,
            forecast_errors=state.budget.forecast_errors,
        ),
    )
