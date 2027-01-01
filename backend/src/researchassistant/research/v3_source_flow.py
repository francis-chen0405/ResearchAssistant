"""Bridge a validated discovery page to the existing V3 source workers.

The caller supplies the capture quote policy; every physical dispatch remains owned
by RunBudget. A frozen Scout plan and its completed responses form the replayable
queue, in rank order. Uncertain requests are deliberately propagated to the owner.
"""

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
from researchassistant.agents.v3_selection import (
    EARLY_INDEX,
    early_read_eligible,
    frontier_capacity,
    prioritize_frontier,
)
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_discovery import ScoutBatch, ScoutCandidate, ScoutDecision
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment, SourceRef
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_discovery import V3ScoutItem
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
from researchassistant.storage.v3_pursuits import AliasConflict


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
        """Overlap one protected read with screening of the frozen collection."""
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
        approved: dict[UUID, ScoutCandidate] = {}
        assessments: dict[UUID, V3ScoutItem] = {}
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
        pending: dict[UUID, Assignment] = {}
        had_failure = False
        budget_blocked = False
        policy = search.compiled.policy
        direction_limit = getattr(policy, "sources_per_direction_per_round", None)
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        quota_skipped = bool(
            direction_limit is not None
            and usable_source_count(state, search.action.round_number, search.action.direction)
            >= direction_limit
        )
        targets = dict(work.plan.targets)

        actions = {s.action.action_id: s.action for s, _ in pages}
        parallel = any(
            setting.name == "source.parallel_v1" and setting.value is True
            for setting in budget.run.settings.ranking
        )
        origins = (
            {item: actions[ctx.query_id] for item, ctx in work.plan.query_context}
            if parallel
            else {}
        )
        candidates = {c.item_id: c for req in work.requests for c in req.input_artifact.candidates}
        early_indices = {r.item_id: EARLY_INDEX + r.rank for r in work.plan.ranks}
        # Dedicated indices bind the choice to a frozen rank even before transport.
        # A round's provisional capture/0 stays available to the ordinary frontier.
        with budget._transaction() as (_, replay):
            saved = [
                item
                for item, idx in early_indices.items()
                if uuid5(origins.get(item, search.action).action_id, f"capture/{idx}")
                in replay.budget.plans
            ]
            ordinary_reserved = any(
                plan.priority == "capture"
                and any(
                    q.work.owner in actions
                    and q.work.stage == "capture"
                    and q.work.index < EARLY_INDEX
                    for q in plan.quotes
                )
                for plan in replay.budget.plans.values()
            )
        if len(saved) > 1:
            raise ValueError("multiple early captures for one collection")
        saved_early = saved[0] if saved else None
        replaying = ordinary_reserved or any(
            s.quote.work.owner in actions
            and s.quote.work.stage in {"capture", "resolve"}
            or s.quote.work.owner == uuid5(search.action.action_id, "source-selection-frontier-v1")
            for s in state.budget.starts
        )
        early: UUID | None = None
        ordered: dict[int, UUID] = {}
        captures: dict[Future[ServiceResult], tuple[int, Work, Target]] = {}

        def quote_for(item: UUID, index: int, request: ScrapeRequest) -> Work:
            action = origins.get(item, search.action)
            quote = self.capture_work(action, index, request)
            if (quote.owner, quote.index, quote.round_number) != (
                action.action_id,
                index,
                action.round_number,
            ):
                raise ValueError("capture quote belongs to a different source")
            return quote

        with (
            scheduler.stage_scope("capture"),
            ThreadPoolExecutor(max_workers=POLICY.capture.maximum) as pool,
            RollingAnalysis(budget, self.model_factory) as rolling,
        ):

            def start_early() -> UUID | None:
                nonlocal had_failure
                scheduler.check_cancelled()
                if not saved_early:
                    if (
                        capacity < 2
                        or len(state.assignments) + 2
                        > budget.run.settings.round_limits.survivors_per_run
                    ):
                        return None
                    if (
                        direction_limit is not None
                        and usable_source_count(
                            state, search.action.round_number, search.action.direction
                        )
                        + 2
                        > direction_limit
                    ):
                        return None
                for rank in work.plan.ranks:
                    item = rank.item_id
                    if item not in assessments or (saved_early and item != saved_early):
                        continue
                    target = targets[item]
                    if not early_read_eligible(
                        approved[item], assessments[item], already_owned=False
                    ):
                        continue
                    try:
                        existing = self._existing_source(target, settle=False)
                    except AliasConflict:
                        had_failure = True
                        if not saved_early:
                            continue
                        existing = None
                    if existing and not saved_early:
                        continue
                    request = ScrapeRequest(url=approved[item].source_url, timeout_seconds=10)
                    quote = quote_for(item, early_indices[item], request)
                    if not saved_early:
                        # Do not take the last physical or downstream slot. Count a
                        # still-protected round minimum only for its actual owner.
                        others = [
                            key
                            for key in candidates
                            if key != item
                            and not set(target.aliases).intersection(targets[key].aliases)
                        ]
                        # A later provider may not own the first action's provisional
                        # envelope. Price that case whenever the collection includes it.
                        other = next(
                            (
                                key
                                for key in others
                                if origins.get(key, search.action) != search.action
                            ),
                            others[0] if others else None,
                        )
                        if other is None:
                            continue
                        spare = quote_for(
                            other,
                            0,
                            ScrapeRequest(url=candidates[other].source_url, timeout_seconds=10),
                        )
                        groups = (self._capture_steps(quote, target.aliases[0]),)
                        if not any(
                            q.work.key == spare.key for h in state.budget.holds for q in h.quotes
                        ):
                            groups += (self._capture_steps(spare, targets[other].aliases[0]),)
                        outstanding = tuple(
                            budget.model_work(
                                work.requests[i],
                                owner=work.plan.owner,
                                round_number=search.action.round_number,
                                index=i,
                                size=len(work.plan.batches[i]),
                            )
                            for i in range(next_index, len(work.requests))
                        )
                        if outstanding:
                            groups += (outstanding,)
                        if frontier_capacity(budget, groups) < len(groups):
                            continue
                    try:
                        self._reserve_capture(quote, target.aliases[0])
                    except AdmissionDenied as exc:
                        if exc.reason.reason == "unknown_outcome":
                            raise
                        return None
                    if existing:
                        ordered[-1] = existing.source.source_id
                        pending[existing.source.source_id] = existing
                        rolling.submit(existing)
                    else:
                        scheduler.check_cancelled()
                        captures[pool.submit(self._capture, quote, request, target)] = (
                            -1,
                            quote,
                            target,
                        )
                    return item
                return None

            def finish_capture(*, ready: int = 0, refill: bool = False) -> None:
                nonlocal had_failure, budget_blocked
                while True:
                    scheduler.check_cancelled()
                    blocked = set()
                    for future, (_, _, target) in captures.items():
                        if future.done():
                            result = future.result()
                            if not result.capture:
                                break
                            aliases = set(captured_target(result.capture.snapshot).aliases)
                            # A redirect or a newly discovered identifier can join two
                            # previously independent claims. Serialize only that case.
                            if aliases <= set(target.aliases) and aliases.isdisjoint(blocked):
                                break
                            # A redirect onto another claimed URL defers to
                            # the direct capture, whichever transport returns first.
                            if not blocked and not any(
                                other is not future
                                and aliases.intersection(claim.aliases)
                                and (
                                    not other.done()
                                    or (
                                        other.result().capture
                                        and set(
                                            captured_target(other.result().capture.snapshot).aliases
                                        )
                                        <= set(claim.aliases)
                                    )
                                )
                                for other, (_, _, claim) in captures.items()
                            ):
                                break
                        blocked.update(target.aliases)
                    else:
                        active = [f for f in captures if not f.done()]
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
                        wait(active, timeout=POLICY.tick_seconds, return_when=FIRST_COMPLETED)
                        continue
                    position, quote, target = captures.pop(future)
                    break
                if not result.capture:
                    self._release_failed_capture(quote)
                    had_failure = True
                    return
                try:
                    existing = self._existing_source(
                        captured_target(result.capture.snapshot),
                        settle=False,
                        captured=result.capture.snapshot,
                    )
                except AliasConflict:
                    self._release_unused_capture(quote, result, reason="capture_conflict")
                    had_failure = True
                    return
                if existing is not None:
                    self._release_unused_capture(quote, result, reason="duplicate_capture")
                    ordered[position] = existing.source.source_id
                    if existing.source.source_id not in pending:
                        pending[existing.source.source_id] = existing
                        rolling.submit(existing)
                    return
                try:
                    assignment = self._prepare(actions[quote.owner], target.aliases[0], result)
                except AliasConflict:
                    self._release_unused_capture(quote, result, reason="capture_conflict")
                    had_failure = True
                    return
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

            # Slot zero converts the protected Scout minimum before the remaining
            # independent batches compete for additional budget.
            with (
                scheduler.stage_scope("scout"),
                ThreadPoolExecutor(max_workers=POLICY.scout.maximum) as scouts,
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
                        running[scouts.submit(scout, next_index, admitted)] = next_index
                        next_index += 1
                    if admitted and not admitted.wait(0.1):
                        if any(f.done() for f in captures):
                            finish_capture()
                        continue
                    if (
                        next_index < len(work.requests)
                        and len(running) < limit
                        and 0 not in running.values()
                    ):
                        continue
                    if (
                        parallel
                        and assessments
                        and early is None
                        and (saved_early or not replaying)
                    ):
                        early = start_early()
                    done, _ = wait(
                        (*running, *captures),
                        timeout=POLICY.tick_seconds,
                        return_when=FIRST_COMPLETED,
                    )
                    if done.intersection(captures):
                        finish_capture()
                    done.intersection_update(running)
                    for future in sorted(done, key=running.__getitem__):
                        running.pop(future)
                        response = future.result()
                        if response is False:
                            scout_blocked = True
                            continue
                        if response is None:
                            scout_failed = True
                            continue
                        for item in response.items:
                            if item.decision.permits_capture:
                                approved[item.item_id] = candidates[item.item_id]
                                if isinstance(item, V3ScoutItem):
                                    assessments[item.item_id] = item
                                if item.decision == ScoutDecision.RETRIEVE:
                                    retrieved.add(item.item_id)

            if saved_early and early is None:
                early = start_early()
            if saved_early and early != saved_early:
                raise ValueError("saved early capture lacks its Scout decision")
            budget_blocked |= scout_blocked
            # Freeze transport indices before claim-aware ordering. Completion order
            # must never assign a different quote or reservation to a source.
            ranks = sorted(
                work.plan.ranks, key=lambda item: (item.item_id not in retrieved, item.rank)
            )
            selected = [
                rank for rank in ranks if rank.item_id in approved and rank.item_id != early
            ]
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
                    request = ScrapeRequest(
                        url=approved[rank.item_id].source_url, timeout_seconds=10
                    )
                    quote = quote_for(rank.item_id, index, request)
                    groups.append(
                        self._capture_steps_with_templates(quote, target.aliases[0], templates)
                    )
                state = journal.read_checkpoint(budget.path, budget.run.run_id)
                remaining = (
                    max(
                        0,
                        direction_limit
                        - len(captures)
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
                    assessments={
                        c.item_id: assessments[c.item_id]
                        for c in frontier
                        if c.item_id in assessments
                    },
                    collection_owners=tuple(actions),
                    after_early=early is not None,
                    ordinary_reserved=ordinary_reserved,
                    gaps=gaps,
                    steps=tuple(groups),
                    provider=self.model_factory(),
                    limit=remaining,
                    legacy_ids=tuple(r.item_id for r in selected if r.item_id in retrieved),
                )
                selected = [indexed[item_id][1] for item_id in order]
            # A saved selector fixes the ordinary queue before dispatch. Number
            # each action separately so its first winner owns its protected slot.
            next_slot: dict[UUID, int] = {}
            for position, rank in enumerate(selected):
                origin = origins.get(rank.item_id, search.action).action_id
                index = next_slot.get(origin, 0) if parallel else indexed[rank.item_id][0]
                next_slot[origin] = index + 1
                request = ScrapeRequest(url=approved[rank.item_id].source_url, timeout_seconds=10)
                quote = quote_for(rank.item_id, index, request)
                target = targets.get(rank.item_id)
                if not target or not target.aliases:
                    raise ValueError("Scout result lacks a frozen work identity")
                # Resolve aliases only after earlier claims have been published.
                while any(set(target.aliases) & set(t.aliases) for _, _, t in captures.values()):
                    finish_capture()
                while True:
                    scheduler.check_cancelled()
                    # A preceding result drained for quota or admission can
                    # have revealed this alias since the initial ownership check.
                    try:
                        existing = self._existing_source(target, settle=False)
                    except AliasConflict:
                        had_failure = True
                        break
                    if existing is not None:
                        ordered[position] = existing.source.source_id
                        if existing.source.source_id not in pending:
                            pending[existing.source.source_id] = existing
                            rolling.submit(existing)
                        break
                    limit = scheduler.update_stage(
                        "capture",
                        ready=len(selected) - position,
                        running=sum(not f.done() for f in captures),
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
                    active = sum(not f.done() for f in captures)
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
                    scheduler.check_cancelled()
                    captures[pool.submit(self._capture, quote, request, target)] = (
                        position,
                        quote,
                        target,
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
        self,
        target: Target,
        *,
        settle: bool = True,
        captured: MappedSnapshot | None = None,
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
            raise AliasConflict("target aliases identify multiple assigned sources")
        if matches:
            assignment = matches[0]
            if settle and assignment.source.source_id not in completed:
                analyze(self.owner.budget, (assignment,), self.model_factory)
            return assignment
        return None

    def _reserve_capture(self, quote: Work, work_id: str) -> None:
        budget = self.owner.budget
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        for start in state.budget.starts:
            if start.quote.work.key == quote.key:
                if start.quote.work != quote:
                    raise ValueError("changed saved capture request")
                return
        for hold in state.budget.holds:
            for q in hold.quotes:
                if q.work.key == quote.key:
                    if hold.priority == "capture" and q.work != quote:
                        raise ValueError("changed reserved capture request")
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
            if not finish or finish.state not in {"failed", "unknown", "pre_dispatch_failure"}:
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
        reason: Literal["no_passage", "duplicate_capture", "capture_conflict"],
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
        state = journal.read_checkpoint(budget.path, budget.run.run_id)
        contexts = tuple(
            context
            for plan in state.discovery
            for item_id, context in plan.query_context
            if plan.owner == action.action_id or context.query_id == action.action_id
            if any(
                item_id == target_id and work_id in target.aliases
                for target_id, target in plan.targets
            )
        )

        def collect(name: str, limit: int) -> tuple:
            return tuple(
                dict.fromkeys(value for context in contexts for value in getattr(context, name))
            )[:limit]

        return prepare_source(
            budget,
            source,
            (action.action_id,),
            analyst_template(budget, source, action.round_number),
            preview=preview,
            terms=collect("terms", 24),
            comparisons=collect("comparisons", 12),
            measurements=collect("measurements", 12),
            query_ids=tuple(dict.fromkeys(c.query_id for c in contexts))[:24],
            conceptual_query_ids=tuple(dict.fromkeys(c.conceptual_query_id for c in contexts))[:24],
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
            if done.outcome != "settled":
                return ()
            existing = self._existing_source(pursuit.target)
            return (existing.source.source_id,) if existing else ()
        try:
            existing = self._existing_source(pursuit.target)
        except AliasConflict:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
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
        try:
            existing = self._existing_source(pursuit.target)
        except AliasConflict:
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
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
        try:
            existing = self._existing_source(
                captured_target(result.capture.snapshot),
                settle=False,
                captured=result.capture.snapshot,
            )
        except AliasConflict:
            self._release_unused_capture(quote, result, reason="capture_conflict")
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
        if existing is not None:
            self._release_unused_capture(quote, result, reason="duplicate_capture")
            if existing.source.source_id not in self.owner.director.checkpoint().completed_sources:
                analyze(budget, (existing,), self.model_factory)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
            return (existing.source.source_id,)
        try:
            assignment = self._prepare(action, pursuit.work_id, result)
        except AliasConflict:
            self._release_unused_capture(quote, result, reason="capture_conflict")
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
        except NoUsefulPassage as exc:
            self._release_no_passage(quote, result, detail=exc.detail)
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="failure"))
            return ()
        except AdmissionDenied as exc:
            self._raise_if_unsettled(exc)
            self._release_no_passage(quote, result, detail="budget_blocked")
            self.owner.complete(ActionDone(action_id=action.action_id, outcome="budget"))
            return ()
        analyze(budget, (assignment,), self.model_factory)
        self.owner.complete(ActionDone(action_id=action.action_id, outcome="settled"))
        return (assignment.source.source_id,)
