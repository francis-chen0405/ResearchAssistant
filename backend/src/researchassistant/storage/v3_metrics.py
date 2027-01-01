"""Read-only progress derived from a replayed checkpoint and its evidence view."""

import json
from collections import Counter
from decimal import Decimal
from uuid import UUID

from researchassistant.contracts.model_contracts import RunStatus
from researchassistant.contracts.v3_actions import Gap
from researchassistant.contracts.v3_common import V3Model
from researchassistant.contracts.v3_evidence_status import EvidenceStatus
from researchassistant.contracts.v3_transition import (
    FinalSettlement,
    OpenRound,
    Stopping,
)
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_projection import Projection
from researchassistant.storage.v3_rows import V3Row, rows, screening, unusable_captures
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


class V3DiscoveryProviderMetrics(V3Model):
    provider: str
    results: int = 0
    unique_works: int = 0
    screened: int = 0
    usable_captures: int = 0
    duplicates: int = 0
    missing_excerpts: int = 0
    lower_ranked: int = 0
    zero_results: int = 0
    failures: int = 0
    quota_skips: int = 0
    late_pages: int = 0


class V3AcquisitionRouteMetrics(V3Model):
    provider: str
    route: str
    attempts: int = 0
    full_text: int = 0
    abstract_only: int = 0
    excerpt_only: int = 0
    alternate_recovered: int = 0
    unusable_content: int = 0
    access_denied: int = 0
    identifier_conflict: int = 0
    provider_failure: int = 0
    unknown_outcome: int = 0
    budget_exhausted: bool = False


class V3Metrics(V3Model):
    evidence_status: EvidenceStatus
    rounds: int
    actions: int
    logical_searches: int
    physical_attempts: int
    screened_references: int | None
    unique_works: int | None
    captures: int
    capture_attempts: int
    unusable_captures: int
    unsuccessful_source_reads: int = 0
    source_processing_issues: bool = False
    sources_with_valid_candidates: int
    analyzed_sources: int
    withheld_findings: int
    admitted_findings: int
    quotes: int
    confirmed_studies: int | None
    pending_groups: int
    gaps: tuple[Gap, ...]
    unresolved_gap_ids: tuple[str, ...] | None
    stop: Stopping | None
    budget: V3BudgetProgress
    timeline: V3Timeline | None = None
    discovery_providers: tuple[V3DiscoveryProviderMetrics, ...] = ()
    acquisition_routes: tuple[V3AcquisitionRouteMetrics, ...] = ()


def unsuccessful_source_reads(state: Checkpoint) -> int:
    """Count failed source slots once, excluding any recovered by another route."""
    slots = {
        start.physical_id: (work.owner, work.index // 16 if work.stage == "resolve" else work.index)
        for start in state.budget.starts
        if (work := start.quote.work).stage in {"capture", "resolve"}
    }
    missed: set[tuple[UUID, int]] = set()
    recovered: set[tuple[UUID, int]] = set()
    for finish in state.budget.finishes:
        slot = slots.get(finish.physical_id)
        if slot is None:
            continue
        if finish.capture:
            recovered.add(slot)
        elif finish.state in {"failed", "unknown", "pre_dispatch_failure"}:
            missed.add(slot)
    return len(missed - recovered)


def acquisition_route_metrics(state: Checkpoint) -> tuple[V3AcquisitionRouteMetrics, ...]:
    """Project settled acquisition receipts without issuing provider requests."""
    counts: dict[tuple[str, str], Counter] = {}
    finishes = {f.physical_id: f for f in state.budget.finishes}
    for start in state.budget.starts:
        work = start.quote.work
        if work.stage not in {"capture", "resolve"}:
            continue
        provider = work.bound.provider
        route = (work.bound.route or provider).removeprefix("academic_v2:")
        count = counts.setdefault((provider, route), Counter())
        count["attempts"] += 1
        finish = finishes.get(start.physical_id)
        if not finish:
            continue
        if finish.state == "unknown":
            count["unknown_outcome"] += 1
        elif finish.capture:
            doc = finish.capture.snapshot.mapping.document
            if doc:
                count[doc.access] += 1
            if work.stage == "resolve" or work.number == 2:
                count["alternate_recovered"] += 1
        elif finish.state in {"failed", "pre_dispatch_failure"}:
            code = finish.result_json or ""
            try:
                detail = json.loads(code)
                if isinstance(detail, dict):
                    code = str(detail.get("code", code))
            except (ValueError, TypeError):
                pass
            if "conflict" in code or "conflicting_" in code or code == "different_document_type":
                count["identifier_conflict"] += 1
            elif code in {"access_denied", "paywalled", "authentication_failure", "unusable_login"}:
                count["access_denied"] += 1
            elif code.startswith("unusable_") or code in {
                "unusable_content",
                "unsupported_content",
            }:
                count["unusable_content"] += 1
            else:
                count["provider_failure"] += 1
    exhausted = {
        b.resource.split("/")[1]
        for b in state.budget.balances
        if b.resource.startswith("acquisition/")
        and b.resource.endswith("/calls")
        and b.remaining == 0
    }
    configured = {
        b.provider for b in state.identity.settings.budgets.acquisition_budgets if b.max_requests
    }
    for provider in exhausted & configured:
        if not any(p == provider for p, _ in counts):
            counts[(provider, provider)] = Counter()
    return tuple(
        V3AcquisitionRouteMetrics(provider=p, route=r, budget_exhausted=p in exhausted, **dict(c))
        for (p, r), c in sorted(counts.items())
    )


def discovery_provider_metrics(
    state: Checkpoint,
) -> tuple[V3DiscoveryProviderMetrics, ...]:
    """Count each discovered work and usable capture once across provider origins."""
    from researchassistant.contracts.v3_transition import ActionDone
    from researchassistant.storage.v3_rows import screening

    if not state.windows:
        return ()
    counts: dict[str, Counter[str]] = {}

    def tally(provider: str) -> Counter[str]:
        return counts.setdefault(provider, Counter())

    searches = {
        s.action.action_id: s
        for opened in state.rounds
        if isinstance(opened, OpenRound)
        for s in opened.searches
    }
    for page in state.pages:
        if page.owner in searches:
            p = searches[page.owner].compiled.conceptual_query.provider.value
            tally(p)["results"] += len(page.results)
            if not page.results:
                tally(p)["zero_results"] += 1
    for event in state.rounds:
        if isinstance(event, OpenRound):
            for skip in event.quota_skips:
                tally(skip.provider.value)["quota_skips"] += 1
        if isinstance(event, ActionDone) and event.action_id in searches:
            p = searches[event.action_id].compiled.conceptual_query.provider.value
            if event.outcome == "failure":
                tally(p)["failures"] += 1
            elif event.outcome == "empty" and not any(
                page.owner == event.action_id for page in state.pages
            ):
                tally(p)["zero_results"] += 1
            elif event.outcome == "quota":
                tally(p)["quota_skips"] += 1
    for window in state.windows:
        for owner in window.late:
            if owner in searches:
                tally(searches[owner].compiled.conceptual_query.provider.value)["late_pages"] += 1

    decisions = screening(state)
    aliases: dict[str, str] = {}
    credited: dict[str, str] = {}
    for plan in sorted(state.discovery, key=lambda p: (p.round_number, str(p.owner))):
        targets = dict(plan.targets)
        sent = {i for batch in plan.batches for i in batch}
        votes = {v.item_id: v for v in plan.votes}
        for rank in plan.ranks:
            p = rank.lane_provider.value
            t = tally(p)
            target = targets.get(rank.item_id)
            if not target or not target.aliases:
                continue
            work = next((aliases[a] for a in target.aliases if a in aliases), target.aliases[0])
            for alias in target.aliases:
                aliases[alias] = work
            if work in credited:
                t["duplicates"] += 1
            else:
                credited[work] = p
                t["unique_works"] += 1
            if rank.item_id in decisions and decisions[rank.item_id] != "screening_failed":
                t["screened"] += 1
            if votes[rank.item_id].state in {"missing", "metadata_only"}:
                t["missing_excerpts"] += 1
            if rank.item_id not in sent:
                t["lower_ranked"] += 1
    captured = set()
    for assignment in state.assignments:
        work = aliases.get(assignment.source.work_id)
        if work and work not in captured and work in credited:
            tally(credited[work])["usable_captures"] += 1
            captured.add(work)
    return tuple(
        V3DiscoveryProviderMetrics(provider=p, **dict(t)) for p, t in sorted(counts.items())
    )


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
    study_count = len(studies) if studies and None not in studies else None
    if any(r.stage == "reviewer" for r in state.identity.settings.routes):
        from researchassistant.evidence.shared_data import source_family_key
        from researchassistant.evidence.v3_study_lineage import (
            confirmed_study_count,
            registered_study,
        )

        snapshots = {a.source.source_id: a.snapshot for a in state.assignments}
        identified = {
            f.source.source_id: (
                f.source.work_id,
                f.item.study_id
                or registered_study(
                    snapshots[f.source.source_id],
                    primary_outcome=bool(
                        f.item.assessment.review and f.item.assessment.review.basis == "outcome"
                    ),
                ),
            )
            for f in view.evidence
        }
        study_count = confirmed_study_count(
            identified,
            snapshots,
            {sid: source_family_key(snapshots[sid], track_shared_data=True) for sid in identified},
        )
    if inventory is None:
        inventory = rows(state, view)
    failed = {f.physical_id for f in state.budget.finishes if f.state == "pre_dispatch_failure"}
    capture_ids = {
        s.physical_id for s in state.budget.starts if s.quote.work.stage in {"capture", "resolve"}
    } - failed
    from researchassistant.contracts.v3_transition import ActionDone

    return V3Metrics(
        source_processing_issues=(
            any(isinstance(e, ActionDone) and e.source_issue for e in state.rounds)
            or any(p.reason == "alias_conflict" for p in state.pursuits)
            or any(r.reason == "capture_conflict" for r in state.budget.no_passage_releases)
            or any(getattr(e, "status", None) == "alias_conflict" for e in state.lookups)
        ),
        evidence_status=view.evidence_status,
        discovery_providers=discovery_provider_metrics(state),
        acquisition_routes=acquisition_route_metrics(state),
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
        unique_works=len({r.work_id for r in inventory if r.section != "trail" or not r.audit_id}),
        captures=len(
            {a.source.snapshot_id for a in state.assignments}
            | {f.capture.snapshot.snapshot_id for f in state.budget.finishes if f.capture}
        ),
        capture_attempts=len(capture_ids),
        unsuccessful_source_reads=unsuccessful_source_reads(state),
        unusable_captures=len(unusable_captures(state)),
        sources_with_valid_candidates=len(
            {e.source.source_id for e in state.extractions if e.candidates}
        ),
        analyzed_sources=len(
            {
                settlement.group.source.work_id
                for settlement in state.settlements
                if any(item.assessment is not None for item in settlement.items)
            }
        ),
        withheld_findings=len(view.withheld),
        admitted_findings=len(view.evidence),
        quotes=sum(len(row.candidate.quotes) for row in view.evidence),
        confirmed_studies=study_count,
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
