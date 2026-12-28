"""Bridge a validated discovery page to the existing V3 source workers.

The caller supplies the capture quote policy; every physical dispatch remains owned
by RunBudget. A frozen Scout plan and its completed responses form the replayable
queue, in rank order. Uncertain requests are deliberately propagated to the owner.
"""

from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import Event
from typing import Literal
from uuid import UUID, uuid5

from researchassistant.agents.v3_analysis import analyst_template
from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_discovery import scout_batch_for_source
from researchassistant.agents.v3_group_workers import RollingAnalysis, analyze
from researchassistant.agents.v3_link_scout import prepare_link_scout
from researchassistant.agents.v3_passages import NoUsefulPassage, prepare_source
from researchassistant.agents.v3_selection import prioritize_frontier
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_discovery import ScoutBatch, ScoutDecision
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment, SourceRef
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_pursuit import Pursuit, Target
from researchassistant.contracts.v3_transition import (
    ActionDone,
    OpenRound,
    SearchAction,
)
from researchassistant.evidence.v3_document import captured_target
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.run_scheduler import POLICY
from researchassistant.providers.v3_admission import AdmissionDenied, ServiceResult
from researchassistant.providers.v3_budget import BudgetRelease, Plan, Work
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.research.source_preview import build_claim_preview
from researchassistant.research.v3_capacity import bounded_model_template
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.research.v3_pages import PageResult
from researchassistant.storage import store
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint


@dataclass(frozen=True)
class PageFlowResult:
    source_ids: tuple[UUID, ...]
    outcome: Literal["settled", "access", "empty", "budget", "failure", "quota"]


def usable_source_count(state: Checkpoint, number: int, direction: ResearchDirection) -> int:
    """Assignments exist only after a usable passage is selected. Failed captures
    and no-passage releases never enter this count, including linked captures.
    """
    return len(
        {
            a.source.source_id
            for a in state.assignments
            if a.round_number == number and a.direction == direction
        }
    )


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
        academic_credentials: Mapping[str, str] | None = None,
    ) -> None:
        self.owner = owner
        self.scout = scout
        self.model_factory = model_factory
        self.acquisition = acquisition
        self.capture_work = capture_work
        self.fallback = fallback
        self.academic_credentials = academic_credentials or {}

    def _capture(self, quote: Work, request: ScrapeRequest, target: Target) -> ServiceResult:
        budget = self.owner.budget
        if any(b.provider == "ncbi" for b in budget.run.settings.budgets.acquisition_budgets):
            from researchassistant.research.v3_academic_flow import AcademicFlow

            flow = AcademicFlow(self.acquisition, credentials=self.academic_credentials)
            try:
                return flow.capture(budget, quote, request, target, fallback=self.fallback)
            finally:
                flow.close()
        return capture_source(budget, quote, self.acquisition, request, fallback=self.fallback)

    def process_page(
        self, search: SearchAction, page: PageResult, *, capacity: int
    ) -> PageFlowResult:
        return self.process_pages(((search, page),), capacity=capacity)

    def process_pages(
        self, pages: tuple[tuple[SearchAction, PageResult], ...], *, capacity: int
    ) -> PageFlowResult:
        """Screen a frozen collection before consuming the direction's source target."""
        if not pages:
            raise ValueError("empty discovery collection")
        search = pages[0][0]
        if any(
            s.action.direction != search.action.direction
            or s.action.round_number != search.action.round_number
            or p.action != s.action
            for s, p in pages
        ):
            raise ValueError("discovery collection mixes owners or directions")
        if len({s.action.action_id for s, _ in pages}) != len(pages):
            raise ValueError("duplicate discovery owner")
        budget = self.owner.budget
        work = self.owner.prepare_scout_pages(pages, capacity=capacity)
        approved = {}
        retrieved = set()
        scout_blocked = False
        scout_failed = False

        def scout(index: int, admitted: Event) -> ScoutBatch | None | bool:
            try:
                while True:
                    try:
                        return scout_batch_for_source(
                            budget, work, index, self.scout, reserved=admitted.set
                        )
                    except AdmissionDenied as exc:
                        if exc.reason.reason == "wait_for_settlement":
                            budget.scheduler.wait_for_change()
                            continue
                        self._raise_if_unsettled(exc)
                        return False
            finally:
                admitted.set()

        scheduler = budget.scheduler
        # Slot zero converts the protected Scout minimum before the remaining
        # independent batches compete for additional budget.
        with (
            scheduler.stage_scope("scout"),
            ThreadPoolExecutor(max_workers=POLICY.scout.maximum) as pool,
        ):
            running: dict[Future, int] = {}
            next_index = 0
            admitted: Event | None = None
            while next_index < len(work.requests) or running:
                scheduler.check_cancelled()
                limit = scheduler.update_stage(
                    "scout", ready=len(work.requests) - next_index, running=len(running)
                )
                while next_index < len(work.requests) and len(running) < limit:
                    if next_index and 0 in running.values():
                        break
                    # Reserve first attempts in frontier order before allowing
                    # the next batch to compete for the remaining budget.
                    if admitted and not admitted.is_set():
                        break
                    admitted = Event()
                    running[pool.submit(scout, next_index, admitted)] = next_index
                    next_index += 1
                if admitted and not admitted.wait(0.1):
                    continue
                done, _ = wait(running, timeout=POLICY.tick_seconds, return_when=FIRST_COMPLETED)
                for future in sorted(done, key=running.__getitem__):
                    index = running.pop(future)
                    response = future.result()
                    if response is False:
                        scout_blocked = True
                        continue
                    if response is None:
                        scout_failed = True
                        continue
                    request = work.requests[index]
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
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        quota_skipped = bool(
            direction_limit is not None
            and usable_source_count(state, search.action.round_number, search.action.direction)
            >= direction_limit
        )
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
                    - usable_source_count(
                        state, search.action.round_number, search.action.direction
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
        # The coordinator alone claims identities and reserves envelopes. Results
        # are published in frontier order even when transports finish out of order.
        ordered: dict[int, UUID] = {}
        captures: deque[tuple[int, Work, Target, Future[ServiceResult]]] = deque()
        with (
            scheduler.stage_scope("capture"),
            ThreadPoolExecutor(max_workers=POLICY.capture.maximum) as pool,
            RollingAnalysis(budget, self.model_factory) as rolling,
        ):

            def finish_capture(*, ready: int = 0, refill: bool = False) -> None:
                nonlocal had_failure, budget_blocked
                position, quote, target, future = captures[0]
                while not future.done():
                    scheduler.check_cancelled()
                    active = [f for _, _, _, f in captures if not f.done()]
                    limit = scheduler.update_stage(
                        "capture",
                        ready=ready,
                        running=len(active),
                        downstream=rolling.incoming.qsize(),
                        capacity=scheduler.capture_growth_available(),
                    )
                    if (
                        refill
                        and len(active) < limit
                        and len(captures) < 2 * POLICY.capture.maximum
                    ):
                        return
                    if active:
                        wait(
                            active,
                            timeout=POLICY.tick_seconds,
                            return_when=FIRST_COMPLETED,
                        )
                result = future.result()
                captures.popleft()
                if not result.capture:
                    self._release_failed_capture(quote)
                    had_failure = True
                    return
                existing = self._existing_source(
                    captured_target(result.capture.snapshot),
                    settle=False,
                    captured=result.capture.snapshot,
                )
                if existing is not None:
                    self._release_unused_capture(quote, result, reason="duplicate_capture")
                    ordered[position] = existing.source.source_id
                    if existing.source.source_id not in pending:
                        pending[existing.source.source_id] = existing
                        rolling.submit(existing)
                    return
                try:
                    assignment = self._prepare(search.action, target.aliases[0], result)
                except NoUsefulPassage as exc:
                    self._release_no_passage(quote, result, detail=exc.detail)
                    had_failure = True
                    return
                except AdmissionDenied as exc:
                    self._raise_if_unsettled(exc)
                    self._release_no_passage(quote, result, detail="budget_blocked")
                    budget_blocked = True
                    return
                ordered[position] = assignment.source.source_id
                pending[assignment.source.source_id] = assignment
                rolling.submit(assignment)

            for position, rank in enumerate(selected):
                index = indexed[rank.item_id][0]
                request = ScrapeRequest(url=approved[rank.item_id].source_url, timeout_seconds=10)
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
                # Resolve aliases only after earlier claims have been published.
                while any(set(target.aliases) & set(t.aliases) for _, _, t, _ in captures):
                    finish_capture()
                existing = self._existing_source(target, settle=False)
                if existing is not None:
                    ordered[position] = existing.source.source_id
                    if existing.source.source_id not in pending:
                        pending[existing.source.source_id] = existing
                        rolling.submit(existing)
                    continue
                while True:
                    limit = scheduler.update_stage(
                        "capture",
                        ready=len(selected) - position,
                        running=sum(not f.done() for _, _, _, f in captures),
                        downstream=rolling.incoming.qsize(),
                        capacity=scheduler.capture_growth_available(),
                    )
                    state = journal.read_checkpoint(budget.path, budget.run.run_id)
                    count = usable_source_count(
                        state, search.action.round_number, search.action.direction
                    )
                    provisional_full = (
                        direction_limit is not None and count + len(captures) >= direction_limit
                    ) or (
                        len(state.assignments) + len(captures)
                        >= budget.run.settings.round_limits.survivors_per_run
                    )
                    active = sum(not f.done() for _, _, _, f in captures)
                    if captures and (
                        active >= limit
                        or len(captures) >= 2 * POLICY.capture.maximum
                        or provisional_full
                    ):
                        finish_capture(ready=len(selected) - position, refill=not provisional_full)
                        continue
                    if direction_limit is not None and count >= direction_limit:
                        quota_skipped = True
                        break
                    if len(state.assignments) >= budget.run.settings.round_limits.survivors_per_run:
                        budget_blocked = True
                        break
                    try:
                        self._reserve_capture(quote, target.aliases[0])
                    except AdmissionDenied as exc:
                        if exc.reason.reason == "wait_for_settlement":
                            if captures:
                                finish_capture()
                            else:
                                scheduler.wait_for_change()
                            continue
                        self._raise_if_unsettled(exc)
                        if captures:
                            finish_capture()
                            continue
                        budget_blocked = True
                        break
                    captures.append(
                        (
                            position,
                            quote,
                            target,
                            pool.submit(self._capture, quote, request, target),
                        )
                    )
                    break
            while captures:
                finish_capture()
        completed = list(dict.fromkeys(ordered[k] for k in sorted(ordered)))
        outcome = (
            "settled"
            if completed
            else "budget"
            if budget_blocked
            else "failure"
            if scout_failed
            else "quota"
            if quota_skipped
            else "access"
            if had_failure
            else "empty"
        )
        return PageFlowResult(source_ids=tuple(completed), outcome=outcome)

    @staticmethod
    def _raise_if_unsettled(exc: AdmissionDenied) -> None:
        if exc.reason.reason in {"unknown_outcome", "wait_for_settlement"}:
            raise exc

    def _existing_source(
        self, target: Target, *, settle: bool = True, captured: MappedSnapshot | None = None
    ) -> Assignment | None:
        """Resolve only journal-owned aliases across the entire run, independent of lane."""
        budget = self.owner.budget
        active = journal.active_snapshot(budget.path, budget.run.run_id)
        if active is not None:
            state = active[1].state
            if state.identity != budget.run:
                raise ValueError("replaced source journal")
            matches = active[1].capture_matches(captured) if captured else active[1].matches(target)
            completed = state.completed_sources
        else:
            with store.open_read_only_store(budget.path) as reader:
                snapshot = journal.optional_snapshot(reader, budget.run.run_id)
            if snapshot is None or snapshot.identity != budget.run:
                raise ValueError("missing or replaced source journal")
            saved = journal.ActiveSnapshot(journal.replay_snapshot(snapshot))
            matches = saved.capture_matches(captured) if captured else saved.matches(target)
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
        # An academic capture can retire the original hold. Its frozen plan
        # continues to own downstream work during replay.
        with budget._transaction() as (_, replay):
            prior = replay.budget.plans.get(uuid5(quote.owner, f"capture/{quote.index}"))
            if prior:
                if not any(q.work == quote for q in prior.quotes):
                    raise ValueError("changed saved capture plan")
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
            if not start:
                journal.publish(
                    conn,
                    replay,
                    BudgetRelease(
                        run=budget.run.ref,
                        plan_id=plan_id,
                        keys=keys,
                        reason="capture_unavailable",
                        evidence_sha256=fingerprint(replay.budget.plans[plan_id]),
                    ),
                    budget.clock(),
                )
                budget.scheduler.notify()
                return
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

    def _release_no_passage(
        self,
        quote: Work,
        result: ServiceResult,
        *,
        detail: Literal[
            "no_useful_passage", "no_complete_passage_fits", "budget_blocked"
        ] = "no_useful_passage",
    ) -> None:
        self._release_unused_capture(quote, result, reason="no_passage", detail=detail)

    def _release_unused_capture(
        self,
        quote: Work,
        result: ServiceResult,
        *,
        reason: Literal["no_passage", "duplicate_capture"],
        detail: Literal["no_useful_passage", "no_complete_passage_fits", "budget_blocked"]
        | None = None,
    ) -> None:
        """Release the downstream pair against its owned, settled capture."""
        budget = self.owner.budget
        if result.capture is None:
            raise ValueError("no-passage release requires a captured source")
        with budget._transaction() as (conn, replay):
            ledger = replay.budget
            plan_id = next(
                (
                    pid
                    for pid, plan in ledger.plans.items()
                    if any(q.work.key == quote.key for q in plan.quotes)
                    and any(owner == pid for owner, _ in ledger.holds.values())
                ),
                None,
            )
            if plan_id is None:
                return
            keys = tuple(k for k, (pid, _) in ledger.holds.items() if pid == plan_id)
            start = ledger.by_work.get(result.capture.work_key)
            finish = ledger.finishes.get(start.physical_id) if start else None
            if not finish or finish.state != "completed" or finish.capture != result.capture:
                raise ValueError("no-passage release lacks the owned capture receipt")
            journal.publish(
                conn,
                replay,
                BudgetRelease(
                    run=budget.run.ref,
                    plan_id=plan_id,
                    keys=keys,
                    reason=reason,
                    detail=detail,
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
        if (
            pursuit not in state.pursuits
            or pursuit.status != "accepted"
            or not action
            or action not in state.history.actions
        ):
            raise ValueError("unowned linked source")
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
        existing = self._existing_source(pursuit.target)
        if existing is not None:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
            return (existing.source.source_id,)
        if action:
            limit = next(
                (
                    t.value
                    for t in budget.run.settings.thresholds
                    if t.name == "policy.sources_per_direction_per_round"
                ),
                20,
            )
            if usable_source_count(state, action.round_number, action.direction) >= limit:
                self.owner.complete(ActionDone(action_id=action.action_id, outcome="quota"))
                return ()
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
            result = self._capture(quote, request, pursuit.target)
        except AdmissionDenied as exc:
            self._raise_if_unsettled(exc)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="budget"))
            return ()
        if not result.capture:
            self._release_failed_capture(quote)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="access"))
            return ()
        existing = self._existing_source(
            captured_target(result.capture.snapshot), settle=False, captured=result.capture.snapshot
        )
        if existing is not None:
            self._release_unused_capture(quote, result, reason="duplicate_capture")
            if existing.source.source_id not in self.owner.director.checkpoint().completed_sources:
                analyze(budget, (existing,), self.model_factory)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
            return (existing.source.source_id,)
        try:
            source_id = self._analyze(action, pursuit.work_id, result)
        except NoUsefulPassage as exc:
            self._release_no_passage(quote, result, detail=exc.detail)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
        except AdmissionDenied as exc:
            self._raise_if_unsettled(exc)
            self._release_no_passage(quote, result, detail="budget_blocked")
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="budget"))
            return ()
        self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
        return (source_id,)
