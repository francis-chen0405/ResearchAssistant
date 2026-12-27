"""Bridge a validated discovery page to the existing V3 source workers.

The caller supplies the capture quote policy; every physical dispatch remains owned
by RunBudget. A frozen Scout plan and its completed responses form the replayable
queue, in rank order. Uncertain requests are deliberately propagated to the owner.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid5

from researchassistant.agents.v3_analysis import analyst_template
from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_discovery import scout_batch_for_source
from researchassistant.agents.v3_group_workers import analyze
from researchassistant.agents.v3_link_scout import capture_link, prepare_link_scout
from researchassistant.agents.v3_passages import prepare_source
from researchassistant.agents.v3_selection import prioritize_frontier
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
from researchassistant.contracts.research_discovery import ScoutDecision
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment, SourceRef
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_pursuit import Pursuit, Target
from researchassistant.contracts.v3_transition import (
    ActionDone,
    OpenRound,
    SearchAction,
)
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.v3_admission import AdmissionDenied, ServiceResult
from researchassistant.providers.v3_budget import BudgetRelease, Plan, Work
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.research.source_preview import build_claim_preview
from researchassistant.research.v3_capacity import bounded_model_template
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.research.v3_pages import PageResult
from researchassistant.storage import store
from researchassistant.storage import v3_transactions as journal


@dataclass(frozen=True)
class PageFlowResult:
    source_ids: tuple[UUID, ...]
    outcome: Literal["settled", "access", "empty", "budget", "failure"]


class SourceFlow:
    """Synchronous one-page worker; scheduling and accounting stay with the run owner."""

    def __init__(
        self,
        owner: RoundCoordinator,
        scout: LLMProvider,
        model_factory: Callable[[], LLMProvider],
        acquisition: WigoloAcquisitionAdapter,
        capture_work: Callable[[Action, int, ScrapeRequest], Work],
        fallback: V3FirecrawlAdapter | None = None,
    ) -> None:
        self.owner = owner
        self.scout = scout
        self.model_factory = model_factory
        self.acquisition = acquisition
        self.capture_work = capture_work
        self.fallback = fallback

    def process_page(
        self, search: SearchAction, page: PageResult, *, capacity: int
    ) -> PageFlowResult:
        budget = self.owner.budget
        work = self.owner.prepare_scout(search, page, capacity=capacity)
        approved = {}
        retrieved = set()
        scout_blocked = False
        scout_failed = False
        for index, request in enumerate(work.requests):
            try:
                response = scout_batch_for_source(budget, work, index, self.scout)
            except AdmissionDenied as exc:
                self._raise_if_unsettled(exc)
                scout_blocked = True
                break
            if response is None:
                scout_failed = True
                continue
            candidates = {item.item_id: item for item in request.input_artifact.candidates}
            for item in response.items:
                if item.decision.permits_capture:
                    approved[item.item_id] = candidates[item.item_id]
                    if item.decision == ScoutDecision.RETRIEVE:
                        retrieved.add(item.item_id)
        # Preserve discovery rank within each decision tier. The frontier selector
        # may refine this order when only part of the protected batch fits.
        ranks = sorted(work.plan.ranks, key=lambda item: (item.item_id not in retrieved, item.rank))
        selected = [rank for rank in ranks if rank.item_id in approved]
        completed: list[UUID] = []
        pending: dict[UUID, Assignment] = {}
        had_failure = False
        budget_blocked = scout_blocked
        policy = search.compiled.policy
        direction_limit = getattr(policy, "sources_per_direction_per_round", None)
        targets = dict(work.plan.targets)
        # Preserve rank indices as transport identities even when selection changes order.
        indexed = {rank.item_id: (index, rank) for index, rank in enumerate(selected)}
        if len(selected) > 1:
            frontier = tuple(approved[r.item_id] for r in selected)
            groups = []
            templates = self._capture_templates(search.action.round_number)
            for index, rank in enumerate(selected):
                target = targets.get(rank.item_id)
                if not target or not target.aliases:
                    raise ValueError("Scout result lacks a frozen work identity")
                request = ScrapeRequest(url=approved[rank.item_id].source_url, timeout_seconds=10)
                quote = self.capture_work(search.action, index, request)
                groups.append(
                    self._capture_steps_with_templates(quote, target.aliases[0], templates)
                )
            state = journal.read_checkpoint(budget.path, budget.run.run_id)
            remaining = (
                max(
                    0,
                    direction_limit
                    - sum(
                        a.round_number == search.action.round_number
                        and a.direction == search.action.direction
                        for a in state.assignments
                    ),
                )
                if direction_limit is not None
                else None
            )
            gaps = tuple(
                (str(g.gap_id), g.unsupported_component)
                for g in state.history.gaps
                if g.gap_id in search.action.proposal.gap_ids
            )
            order = prioritize_frontier(
                budget,
                action_id=search.action.action_id,
                round_number=search.action.round_number,
                candidates=frontier,
                gaps=gaps,
                steps=tuple(groups),
                provider=self.model_factory(),
                limit=remaining,
                legacy_ids=tuple(r.item_id for r in selected if r.item_id in retrieved),
            )
            selected = [indexed[item_id][1] for item_id in order]
        for rank in selected:
            index = indexed[rank.item_id][0]
            candidate = approved[rank.item_id]
            request = ScrapeRequest(url=candidate.source_url, timeout_seconds=10)
            quote = self.capture_work(search.action, index, request)
            if (quote.owner, quote.index, quote.round_number) != (
                search.action.action_id,
                index,
                search.action.round_number,
            ):
                raise ValueError("capture quote belongs to a different source")
            target = targets.get(rank.item_id)
            if not target or not target.aliases:
                raise ValueError("Scout result lacks a frozen work identity")
            existing = self._existing_source(target, settle=False)
            if existing is not None:
                if existing.source.source_id not in completed:
                    completed.append(existing.source.source_id)
                    pending[existing.source.source_id] = existing
                continue
            # The configured direction target applies across pages in this round.
            # Check after resolving prior ownership so replay can still drain it.
            state = journal.read_checkpoint(budget.path, budget.run.run_id)
            if (
                direction_limit is not None
                and sum(
                    a.round_number == search.action.round_number
                    and a.direction == search.action.direction
                    for a in state.assignments
                )
                >= direction_limit
            ):
                continue
            if len(state.assignments) >= budget.run.settings.round_limits.survivors_per_run:
                budget_blocked = True
                continue
            try:
                try:
                    self._reserve_capture(quote, target.aliases[0])
                except AdmissionDenied as exc:
                    self._raise_if_unsettled(exc)
                    if not pending:
                        raise
                    # A completed source may release unused retry reservations.
                    # Drain the protected batch before deciding this lead cannot fit.
                    analyze(budget, tuple(pending.values()), self.model_factory)
                    pending.clear()
                    self._reserve_capture(quote, target.aliases[0])
                result = capture_source(
                    budget, quote, self.acquisition, request, fallback=self.fallback
                )
            except AdmissionDenied as exc:
                self._raise_if_unsettled(exc)
                budget_blocked = True
                continue
            if not result.capture:
                self._release_failed_capture(quote)
                had_failure = True
                continue
            assignment = self._prepare(search.action, target.aliases[0], result)
            completed.append(assignment.source.source_id)
            pending[assignment.source.source_id] = assignment
        if pending:
            # The worker owns rolling extraction and analysis independently. Keep
            # all source envelopes protected until their dependent work settles.
            analyze(budget, tuple(pending.values()), self.model_factory)
        outcome = (
            "settled"
            if completed
            else "budget"
            if budget_blocked
            else "failure"
            if scout_failed
            else "access"
            if had_failure
            else "empty"
        )
        return PageFlowResult(source_ids=tuple(completed), outcome=outcome)

    @staticmethod
    def _raise_if_unsettled(exc: AdmissionDenied) -> None:
        if exc.reason.reason in {"unknown_outcome", "wait_for_settlement"}:
            raise exc

    def _existing_source(self, target: Target, *, settle: bool = True) -> Assignment | None:
        """Resolve only journal-owned aliases across the entire run, independent of lane."""
        budget = self.owner.budget
        active = journal.active_snapshot(budget.path, budget.run.run_id)
        if active is not None:
            state = active[1].state
            if state.identity != budget.run:
                raise ValueError("replaced source journal")
            matches = active[1].matches(target)
            completed = state.completed_sources
        else:
            with store.open_read_only_store(budget.path) as reader:
                snapshot = journal.optional_snapshot(reader, budget.run.run_id)
            if snapshot is None or snapshot.identity != budget.run:
                raise ValueError("missing or replaced source journal")
            saved = journal.ActiveSnapshot(journal.replay_snapshot(snapshot))
            matches = saved.matches(target)
            completed = saved.state.completed_sources
        if len(matches) > 1:
            raise ValueError("target aliases identify multiple assigned sources")
        if matches:
            assignment = matches[0]
            if settle and assignment.source.source_id not in completed:
                analyze(self.owner.budget, (assignment,), self.model_factory)
            return assignment
        return None

    def _reserve_capture(self, quote: Work, work_id: str) -> None:
        budget = self.owner.budget
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        if any(s.quote.work.key == quote.key for s in state.budget.starts) or any(
            q.work.key == quote.key for h in state.budget.holds for q in h.quotes
        ):
            return
        _, extraction, analyst = self._capture_steps(quote, work_id)
        decision = budget.choose(
            (Plan(priority="capture", steps=(quote, extraction, analyst)),),
            plan_id=uuid5(quote.owner, f"capture/{quote.index}"),
        )
        if not decision.hold:
            raise AdmissionDenied(decision.rejected[-1])

    def _capture_steps(self, quote: Work, work_id: str) -> tuple[Work, Work, Work]:
        return self._capture_steps_with_templates(
            quote, work_id, self._capture_templates(quote.round_number)
        )

    def _capture_templates(self, round_number: int) -> tuple[Work, Work]:
        budget = self.owner.budget
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        opened = next(
            e for e in state.rounds if isinstance(e, OpenRound) and e.number == round_number
        )
        with budget._transaction() as (_, replay):
            original = replay.budget.plans[opened.plan_id]
            extraction = next(q.work for q in original.quotes if q.work.stage == "extractor")
            analyst = next(q.work for q in original.quotes if q.work.stage == "analyst")
        return extraction, analyst

    def _capture_steps_with_templates(
        self, quote: Work, work_id: str, templates: tuple[Work, Work]
    ) -> tuple[Work, Work, Work]:
        budget = self.owner.budget
        extraction, analyst = templates
        source_id = uuid5(budget.run.run_id, f"source/{work_id}")
        extraction = extraction.model_copy(update={"owner": source_id})
        analyst = analyst.model_copy(update={"owner": source_id})
        limit = min(
            32000,
            extraction.source_tokens
            - extraction.bound.output_tokens
            - analyst.bound.input_tokens
            - analyst.bound.output_tokens,
        )
        extraction = bounded_model_template(extraction, max_serialized_input_bytes=limit)
        return quote, extraction, analyst

    def _release_failed_capture(self, quote: Work) -> None:
        """Retire the unused downstream envelope against its verified failed receipt."""
        budget = self.owner.budget
        plan_id = uuid5(quote.owner, f"capture/{quote.index}")
        with budget._transaction() as (conn, replay):
            keys = tuple(k for k, (pid, _) in replay.budget.holds.items() if pid == plan_id)
            if not keys:
                return
            start = replay.budget.by_work.get(quote.key)
            finish = replay.budget.finishes.get(start.physical_id) if start else None
            if not finish or finish.state != "failed":
                raise ValueError("capture failure lacks a terminal receipt")
            journal.publish(
                conn,
                replay,
                BudgetRelease(
                    run=budget.run.ref,
                    plan_id=plan_id,
                    keys=keys,
                    reason="capture_failed",
                    evidence_sha256=fingerprint(finish),
                ),
                budget.clock(),
            )
        budget.scheduler.notify()

    def _analyze(self, action: Action, work_id: str, result: ServiceResult) -> UUID:
        assignment = self._prepare(action, work_id, result)
        analyze(self.owner.budget, (assignment,), self.model_factory)
        return assignment.source.source_id

    def _prepare(self, action: Action, work_id: str, result: ServiceResult) -> Assignment:
        budget = self.owner.budget
        if result.capture is None:
            raise ValueError("analysis requires captured evidence")
        snapshot = result.capture.snapshot
        source = SourceRef(
            run=budget.run.ref,
            source_id=uuid5(budget.run.run_id, f"source/{work_id}"),
            work_id=work_id,
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
        )
        preview_key = f"source-preview/{source.source_id}/{snapshot.snapshot_id}"
        preview = build_claim_preview(
            V2PreviewRequest(
                run_id=budget.run.run_id,
                identity_key=preview_key,
                artifact_id=discovery_id(budget.run.run_id, "V2PreviewRequest", preview_key),
                exact_claim=budget.run.raw_claim,
                direction=action.direction,
                directions=budget.run.settings.directions,
                source_id=source.source_id,
                snapshot_id=snapshot.snapshot_id,
                snapshot_hash=snapshot.snapshot_sha256,
                preview_identity="source-claim-preview-v2",
            ),
            snapshot,
        )
        return prepare_source(
            budget,
            source,
            (action.action_id,),
            analyst_template(budget, source, action.round_number),
            preview=preview,
        )

    def process_link(self, pursuit: Pursuit) -> tuple[UUID, ...]:
        """Scout and capture an authorized link, then settle its action."""
        budget = self.owner.budget
        action = pursuit.action
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        done = (
            next(
                (
                    e
                    for e in state.rounds
                    if isinstance(e, ActionDone) and e.action_id == action.action_id
                ),
                None,
            )
            if action
            else None
        )
        if done:
            existing = self._existing_source(pursuit.target)
            return (existing.source.source_id,) if done.outcome == "settled" and existing else ()
        work = prepare_link_scout(budget, pursuit)
        try:
            response = scout_batch_for_source(budget, work, 0, self.scout)
        except AdmissionDenied as exc:
            self._raise_if_unsettled(exc)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="budget"))
            return ()
        if response is None:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
        if not action or not pursuit.target.location:
            raise ValueError("linked action has no location")
        if not response.items[0].decision.permits_capture:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="empty"))
            return ()
        request = ScrapeRequest(url=pursuit.target.location, timeout_seconds=10)
        quote = self.capture_work(action, 0, request)
        if (quote.owner, quote.index, quote.round_number) != (
            action.action_id,
            0,
            action.round_number,
        ):
            raise ValueError("capture quote belongs to a different source")
        existing = self._existing_source(pursuit.target)
        if existing is not None:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
            return (existing.source.source_id,)
        try:
            self._reserve_capture(quote, pursuit.work_id)
            result = capture_link(
                budget,
                pursuit,
                quote,
                self.acquisition,
                request,
                fallback=self.fallback,
            )
        except AdmissionDenied as exc:
            self._raise_if_unsettled(exc)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="budget"))
            return ()
        if not result.capture:
            self._release_failed_capture(quote)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="access"))
            return ()
        source_id = self._analyze(action, pursuit.work_id, result)
        self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
        return (source_id,)
