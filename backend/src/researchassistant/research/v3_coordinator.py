"""Round coordination inside the locked production run, driven by worker completions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from time import monotonic
from uuid import UUID

import httpx

from researchassistant.agents.v3_director import Director, open_gaps
from researchassistant.agents.v3_discovery import ScoutWork, prepare_page_scout
from researchassistant.agents.v3_recovery import bind_replacement, recover_capture
from researchassistant.agents.v3_search import (
    Capacity,
    Unavailable,
    page_request,
    transition,
)
from researchassistant.agents.v3_selection import SelectionBatch, select_v3_sources
from researchassistant.agents.v3_strategy_attempt import StrategyFailure
from researchassistant.contracts.discovery_v2 import V3CompiledQueryAction
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.research_planning import V2RoundOneSearchQuery
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment, SourceRef
from researchassistant.contracts.v3_common import IncompatibleRun, fingerprint
from researchassistant.contracts.v3_director import (
    Opportunities,
    ReviewIntent,
    ReviewResult,
)
from researchassistant.contracts.v3_discovery import DiscoveryWindow, V3PageQuery
from researchassistant.contracts.v3_evidence import FinalOrder
from researchassistant.contracts.v3_lookup import Method
from researchassistant.contracts.v3_pursuit import Lead, Pursuit
from researchassistant.contracts.v3_recovery import RecoveryBinding, RecoveryPlan
from researchassistant.contracts.v3_transition import (
    ActionDone,
    FinalSettlement,
    OpenRound,
    RoundSettled,
    SearchAction,
    Stopping,
    StopReason,
)
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.llm import LLMProvider, V2CancellationRequested
from researchassistant.providers.search import SearchFailureCode, SearchProviderError
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    RunBudget,
    ServiceResult,
)
from researchassistant.providers.v3_budget import BudgetRelease, Work
from researchassistant.research.v3_link_flow import (
    LinkedSources,
    consume_extension,
    extension_pending,
)
from researchassistant.research.v3_lookups import expand
from researchassistant.research.v3_pages import PageAdapter, PageResult, execute_page
from researchassistant.research.v3_pursuits import freeze, investigate
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_progress import round_progress
from researchassistant.storage.v3_transitions import two_misses

DISCOVERY_COLLECTION_SECONDS = 8.0


class RoundCoordinator:
    def __init__(
        self,
        budget: RunBudget,
        planner: LLMProvider,
        director: LLMProvider,
        search: LLMProvider,
        opportunities: Callable[[Checkpoint], Opportunities],
    ) -> None:
        self.budget = budget
        from researchassistant.research.v3_pursuits import expansion_options

        self.director = Director(
            budget, director, lambda cp: expansion_options(cp, opportunities(cp))
        )
        self.planner = planner
        self.search = search
        self.workers = ThreadPoolExecutor(max_workers=7, thread_name_prefix="discovery")
        self.pages: dict[UUID, Future[PageResult]] = {}
        self.planning: Future[OpenRound | None] | None = None
        self.deferred_budget = False

    def close(self) -> None:
        self.workers.shutdown(wait=True)
        self.director.close()
        # All source, planning and Director workers have joined. Cancellation
        # blocks new starts, but unused envelopes still need a terminal release.
        if self.budget.scheduler.stopped.is_set():
            b = self.budget
            with journal.budget_transaction(b.path, b.run) as (conn, replay):
                stop = replay.events.get("Stopping")
                if not isinstance(stop, Stopping) or stop.reason != "cancelled":
                    return
                if replay.budget.inflight or replay.budget.blocking_unknown:
                    return
                for hold in replay.checkpoint().budget.holds:
                    journal.publish(
                        conn,
                        replay,
                        BudgetRelease(
                            run=b.run.ref,
                            plan_id=hold.plan_id,
                            keys=tuple(q.work.key for q in hold.quotes),
                            reason="cancelled",
                            evidence_sha256=fingerprint(replay.budget.plans[hold.plan_id]),
                        ),
                        b.clock(),
                    )

    def stop(self, reason: StopReason, detail: str) -> Stopping:
        b = self.budget
        with journal.budget_transaction(b.path, b.run) as (conn, replay):
            prior = replay.events.get("Stopping")
            if isinstance(prior, Stopping):
                return prior
            stop = Stopping(run=b.run.ref, reason=reason, detail=detail)
            journal.publish(conn, replay, stop, b.clock())
            return stop

    def _plan(self, capacity: Capacity, first: bool) -> OpenRound | None:
        try:
            cp = self.director.checkpoint()
            auth = None if first else self.director.current(cp)
            return transition(self.director, self.planner if first else self.search, capacity, auth)
        except V2CancellationRequested:
            self.stop("cancelled", "Cancelled during planning")
            raise
        except IncompatibleRun:
            raise
        except StrategyFailure as exc:
            if (
                exc.reason == "budget"
                and isinstance(exc.__cause__, AdmissionDenied)
                and self.director.opportunities(self.director.checkpoint()).pending
            ):
                self.deferred_budget = True
                return None
            from researchassistant.providers.v3_budget import optional_followup

            cp = self.director.checkpoint()
            starts = {s.physical_id: s for s in cp.budget.starts}
            lost_followup = any(
                f.state == "unknown" and optional_followup(starts[f.physical_id].quote.work)
                for f in cp.budget.finishes
            )
            critical_unknown = any(
                f.state == "unknown" and f.physical_id in cp.budget.blocking_unresolved
                for f in cp.budget.finishes
            )
            if not first and (
                exc.reason == "invalid"
                or exc.reason == "unknown"
                and lost_followup
                and not critical_unknown
            ):
                # An exhausted follow-up cannot authorize more searches.
                # Existing work can still settle and release verified evidence.
                self.stop("no_path", "Search Agent could not produce an executable query")
                return None
            self.stop(
                exc.reason,
                f"Planning blocked by {exc.__cause__.reason.resource}"
                if isinstance(exc.__cause__, AdmissionDenied)
                else "Planning attempt did not produce an executable decision",
            )
        except Unavailable as exc:
            if (
                str(exc) == "budget"
                and self.director.opportunities(self.director.checkpoint()).pending
            ):
                # Pending work may release held reservations. Retry after it drains.
                self.deferred_budget = True
                return None
            if str(exc) == "stale":
                # The frontier changed while planning waited for a model slot.
                # Let the next advance reassess it under the normal Director
                # trigger and remaining budget, while existing evidence drains.
                return None
            else:
                self.stop(
                    str(exc),
                    f"Planning blocked by {exc.resource}"
                    if exc.resource
                    else "No eligible follow-up path",
                )
        return None

    def advance(
        self, capacity: Capacity | Callable[[Checkpoint], Capacity]
    ) -> Future[OpenRound | None] | Future[ReviewResult] | None:
        """Call on a change, including completion of the returned future."""
        if self.planning and not self.planning.done():
            return self.planning
        if self.planning:
            self.planning.result()
            self.planning = None
        cp = self.director.checkpoint()
        if any(isinstance(e, Stopping) for e in cp.rounds):
            return None
        if any(
            f.state == "unknown" and f.physical_id in cp.budget.blocking_unresolved
            for f in cp.budget.finishes
        ):
            self.stop("unknown", "Unresolved physical request")
            return None
        from researchassistant.providers.v3_budget import lost_planning

        starts = {start.physical_id: start for start in cp.budget.starts}
        if any(
            finish.state == "unknown" and lost_planning(starts[finish.physical_id].quote.work)
            for finish in cp.budget.finishes
        ):
            # Drain already authorized pages and source work. A lost decision
            # cannot authorize another round or substitute for final review.
            self.stop("no_path", "Planning response was lost")
            return None
        try:
            self.budget.scheduler.check_cancelled()
        except V2CancellationRequested:
            self.stop("cancelled", "Run cancelled")
            raise
        count = sum(isinstance(e, OpenRound) for e in cp.rounds)
        if two_misses(cp.rounds):
            self.stop(
                "diminished_returns",
                "Two consecutive rounds settled without improvement",
            )
            return None
        if count == 6:
            self.stop("six_rounds", "Reached the search round limit")
            return None
        if count:
            current = self.director.opportunities(cp)
            if self.deferred_budget:
                if current.pending:
                    return None
                self.deferred_budget = False
            if current.round_number != count:
                raise ValueError("opportunity round differs from current frontier")
            if not current.affordable:
                self.stop(
                    "budget",
                    f"Follow-up blocked by {current.blocked_resource}"
                    if current.blocked_resource
                    else "No affordable path",
                )
                return None
            if not current.productive:
                if not current.pending and not cp.budget.blocking_unresolved:
                    outcomes = {e.outcome for e in cp.rounds if isinstance(e, ActionDone)}
                    inaccessible = "access" in outcomes and outcomes <= {
                        "empty",
                        "access",
                    }
                    self.stop(
                        "access"
                        if inaccessible
                        else "failure"
                        if outcomes == {"failure"} and not cp.completed_sources
                        else "no_path",
                        "No readable approved source remains. Try another search provider."
                        if inaccessible
                        else "No productive action remains",
                    )
                return None
            review = self.director.update()
            if review:
                return review
            cp = self.director.checkpoint()
            auth = self.director.current(cp)
            if not auth:
                last = next(
                    (e for e in reversed(cp.reviews) if isinstance(e, ReviewResult)),
                    None,
                )
                if last and last.rejected and last.rejected != "stale":
                    if last.rejected in {"budget", "invalid", "failure"} and current.pending:
                        # Independent pages can still produce evidence or free
                        # reservations. Revisit strategy at the settled frontier.
                        return None
                    if last.rejected in {"invalid", "failure"}:
                        # Exhausted model validation cannot authorize new work.
                        # A settled evidence frontier can still be released.
                        self.stop(
                            "no_path",
                            "Research Director could not produce a valid decision",
                        )
                        return None
                    resource = self.director.blocked_resource
                    self.stop(
                        last.rejected,
                        f"Director blocked by {resource}"
                        if last.rejected == "budget" and resource
                        else "Director review unsuccessful",
                    )
                return None
            if auth.decision.intent == "stop":
                self.stop("strategy", auth.decision.stop_reason)
                return None
            if auth.decision.extension and auth.decision.override_id:
                # The linked-source owner consumes this before any new search.
                return None
            if auth.decision.intent == "continue":
                if not (current.pending or current.promising):
                    self.stop("no_path", "No independent action remains")
                return None
            if current.pending:
                # A search decision can be prepared while evidence is being
                # processed. Consume it only after the relevant frontier drains.
                return None
        # Building the bounded path serializes large model templates. Do it
        # only when a planner or search agent can actually use it.
        capacity = capacity(cp) if callable(capacity) else capacity
        if (
            not capacity.available
            or capacity.scout.size > capacity.available
            or len(cp.assignments) >= cp.identity.settings.round_limits.survivors_per_run
        ):
            self.stop("capacity", "No downstream Scout capacity")
            return None
        self.planning = self.workers.submit(self._plan, capacity, count == 0)
        self.planning.add_done_callback(lambda _: self.budget.scheduler.notify())
        return self.planning

    def page(self, search: SearchAction, adapter: PageAdapter) -> Future[PageResult]:
        cp = self.director.checkpoint()
        if not any(isinstance(o, OpenRound) and search in o.searches for o in cp.rounds):
            raise ValueError("unowned page")
        key = search.action.action_id
        if key not in self.pages:

            def guard() -> None:
                latest = self.director.checkpoint()
                current = self.director.opportunities(latest)
                if set(search.action.proposal.gap_ids).intersection(current.closed) or any(
                    isinstance(e, Stopping) and e.reason in {"cancelled", "unknown"}
                    for e in latest.rounds
                ):
                    raise Unavailable("stale")

            job = self.workers.submit(
                execute_page,
                self.budget,
                search.action,
                page_request(search),
                adapter,
                guard=guard,
            )
            self.pages[key] = job
            job.add_done_callback(lambda _: self.budget.scheduler.notify())
        return self.pages[key]

    def drive(
        self,
        capacity: Callable[[Checkpoint], Capacity],
        adapters: Mapping[DiscoveryProvider, PageAdapter],
        process_page: Callable[[SearchAction, PageResult], ActionDone],
        *,
        linked_sources: LinkedSources | None = None,
        process_pages: Callable[[tuple[tuple[SearchAction, PageResult], ...]], ActionDone]
        | None = None,
    ) -> FinalSettlement | None:
        """Drive one journal-owned frontier, including after an exact restart.

        Only this coordinator schedules pages and marks their frontier complete.
        The downstream owner receives each available page on a separate worker;
        its callback must finish all registered children before returning. The
        existing Director and planning workers can overlap that downstream work.
        A saved ActionDone is the restart boundary, not an in-memory future.
        """
        active: tuple[tuple[SearchAction, ...], Future[ActionDone]] | None = None
        extension: Future[tuple[UUID, ...]] | None = None
        handed: set[UUID] = set()
        window_started: dict[tuple[int, object], float] = {}
        scheduler = self.budget.scheduler
        enabled = {
            DiscoveryProvider(p.provider) for p in self.budget.run.settings.providers if p.enabled
        }
        if not enabled <= adapters.keys():
            raise ValueError("missing adapter for enabled discovery provider")
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="source-frontier") as worker:
            try:
                while True:
                    scheduler.check_cancelled()
                    settled = self.reconcile()
                    if settled is not None:
                        return settled
                    cp = self.director.checkpoint()
                    done = {e.action_id for e in cp.rounds if isinstance(e, ActionDone)}
                    searches = tuple(
                        search
                        for opened in cp.rounds
                        if isinstance(opened, OpenRound)
                        for search in opened.searches
                        if search.action.action_id not in done
                    )
                    stopping = next((e for e in cp.rounds if isinstance(e, Stopping)), None)
                    if stopping and stopping.reason in {
                        "unknown",
                        "cancelled",
                        "invalid",
                    }:
                        return None

                    # Issue only the actions already published by the planning
                    # transaction. Each adapter must account for its physical calls.
                    collected = process_pages is not None and any(
                        s.name == "discovery.collection_v1" and s.value is True
                        for s in cp.identity.settings.ranking
                    )
                    windows = {(w.round_number, w.direction): w for w in cp.windows}
                    for search in searches:
                        key = search.action.action_id
                        window = windows.get((search.action.round_number, search.action.direction))
                        if collected and window and key not in window.included:
                            continue
                        if key not in self.pages:
                            adapter = adapters[search.compiled.conceptual_query.provider]
                            self.page(search, adapter)
                    if active and active[1].done():
                        # Keep the owning search open until a concurrent review
                        # and any explicitly granted linked work have drained.
                        if self.director.running and not self.director.running.done():
                            scheduler.wait_for_change()
                            continue
                        if extension:
                            if not extension.done():
                                scheduler.wait_for_change()
                                continue
                            extension.result()
                            extension = None
                        if extension_pending(self):
                            if linked_sources is None:
                                raise ValueError("Director extension has no linked source owner")
                            extension = worker.submit(consume_extension, self, linked_sources)
                            extension.add_done_callback(lambda _: scheduler.notify())
                            continue
                        group, result = active
                        try:
                            receipt = result.result()
                        except IncompatibleRun:
                            raise
                        except (
                            ValueError,
                            LookupError,
                            ArithmeticError,
                            TimeoutError,
                            SearchProviderError,
                            httpx.HTTPError,
                        ) as exc:
                            receipt = self._recover_source_batch(group, exc)
                        if receipt.action_id != group[0].action.action_id:
                            raise ValueError("downstream completed a different action")
                        with journal.budget_transaction(self.budget.path, self.budget.run) as (
                            conn,
                            replay,
                        ):
                            for search in group:
                                journal.publish(
                                    conn,
                                    replay,
                                    receipt.model_copy(
                                        update={"action_id": search.action.action_id}
                                    ),
                                    self.budget.clock(),
                                )
                        self.reconcile()
                        active = None
                        continue
                    if active is None and collected:
                        group, changed = self._collect_ready(searches, windows, window_started)
                        if group:
                            assert process_pages is not None
                            job = worker.submit(process_pages, group)
                            job.add_done_callback(lambda _: scheduler.notify())
                            active = (tuple(s for s, _ in group), job)
                        elif changed:
                            continue
                    if active is None and not collected:
                        for search in searches:
                            key = search.action.action_id
                            page = self.pages[key]
                            if key in handed or not page.done():
                                continue
                            handed.add(key)
                            try:
                                result = page.result()
                            except Unavailable:
                                self.complete(ActionDone(action_id=key, outcome="stale"))
                                break
                            except AdmissionDenied as exc:
                                if exc.reason.reason == "unknown_outcome":
                                    self.stop("unknown", "Unresolved physical request")
                                    return None
                                if exc.reason.reason == "wait_for_settlement":
                                    handed.remove(key)
                                    del self.pages[key]
                                    break
                                self.complete(ActionDone(action_id=key, outcome="budget"))
                                break
                            except SearchProviderError as exc:
                                # A search failure does not imply absence of evidence.
                                # A request whose receipt is unknown must stay unsettled.
                                latest = self.director.checkpoint()
                                unresolved = set(latest.budget.blocking_unresolved)
                                if any(
                                    s.physical_id in unresolved and s.quote.work.owner == key
                                    for s in latest.budget.starts
                                ):
                                    self.stop("unknown", "Unresolved discovery request")
                                    return None
                                self.complete(
                                    ActionDone(
                                        action_id=key,
                                        outcome="empty"
                                        if exc.code == SearchFailureCode.EMPTY_RESULTS
                                        else "failure",
                                    )
                                )
                                break
                            job = worker.submit(process_page, search, result)
                            job.add_done_callback(lambda _: scheduler.notify())
                            active = ((search,), job)
                            break
                        if active is None and any(s.action.action_id in handed for s in searches):
                            continue

                    # At six, let existing work drain before final reconciliation;
                    # starting a seventh round is never permissible.
                    planning = None
                    if not stopping and sum(isinstance(e, OpenRound) for e in cp.rounds) < 6:
                        planning = self.advance(capacity)
                    if planning and planning.done():
                        continue
                    if not searches and active is None and planning is None:
                        latest = self.director.checkpoint()
                        if latest.live.revision != cp.live.revision:
                            continue
                        # No worker, actionable page, or pending decision remains.
                        # A non-search authorization needs to be consumed by its
                        # existing expansion owner, not silently ignored here.
                        auth = self.director.current(latest)
                        if auth and auth.decision.extension and auth.decision.override_id:
                            raise ValueError("unconsumed Director action")
                        if not stopping:
                            self.stop("no_path", "No executable action remains")
                            continue
                        return self.reconcile()
                    scheduler.wait_for_change()
            except V2CancellationRequested:
                # A cancelled physical intent may still finish; the worker and
                # coordinator executors join before the enclosing run lock drops.
                scheduler.stop_admission()
                self.stop("cancelled", "Run cancelled")
                raise

    def _recover_source_batch(self, group: tuple[SearchAction, ...], exc: Exception) -> ActionDone:
        """Recover a joined source worker. Journal writes and review stay outside this catch."""
        from researchassistant.agents.v3_group_workers import analyze
        from researchassistant.research.v3_failure import failure_detail
        from researchassistant.storage import store

        b = self.budget
        b.scheduler.check_cancelled()
        # Revalidate the durable journal and all indexes independently of the
        # worker cache. A damaged journal or uncertain model call must still stop.
        with store.open_read_only_store(b.path) as reader:
            snapshot = journal.detach(reader.connection, b.run)
        saved = journal.replay_snapshot(snapshot).checkpoint()
        if saved.budget.blocking_unresolved or saved.release:
            raise exc
        owners = {s.action.action_id for s in group}
        for action in saved.history.actions:
            if action.parent_id in owners:
                owners.add(action.action_id)
        pending = tuple(
            a
            for a in saved.assignments
            if a.source.source_id not in saved.completed_sources
            and owners.intersection(a.origin_ids)
        )
        if pending:
            saved = analyze(b, pending, lambda: self.director.provider)
            if any(a.source.source_id not in saved.completed_sources for a in pending):
                raise exc
        done = {e.action_id for e in saved.rounds if isinstance(e, ActionDone)}
        for action in saved.history.actions:
            if action.kind != "search" and action.action_id in owners - done:
                self.complete(ActionDone(action_id=action.action_id, outcome="failure"))
        return ActionDone(
            action_id=group[0].action.action_id, outcome="failure", source_issue=failure_detail(exc)
        )

    def _collect_ready(
        self,
        searches: tuple[SearchAction, ...],
        windows: Mapping[tuple[int, object], DiscoveryWindow],
        started: dict[tuple[int, object], float],
    ) -> tuple[tuple[tuple[SearchAction, PageResult], ...], bool]:
        """Freeze a bounded window, then replay its membership in planned order."""
        groups: dict[tuple[int, object], list[SearchAction]] = {}
        for search in searches:
            groups.setdefault((search.action.round_number, search.action.direction), []).append(
                search
            )
        for key, group in groups.items():
            window = windows.get(key)
            if window is None:
                since = started.setdefault(key, monotonic())
                futures = [(s, self.pages[s.action.action_id]) for s in group]
                if (
                    not all(f.done() for _, f in futures)
                    and monotonic() - since < DISCOVERY_COLLECTION_SECONDS
                ):
                    continue
                included = tuple(
                    s.action.action_id for s, f in futures if f.done() and f.exception() is None
                )
                late = tuple(s.action.action_id for s, f in futures if not f.done())
                window = DiscoveryWindow(
                    run=self.budget.run.ref,
                    round_number=key[0],
                    direction=group[0].action.direction,
                    included=included,
                    late=late,
                )
                journal.append(self.budget.path, self.budget.run, window, self.budget.clock())
                return (), True
            ready: list[tuple[SearchAction, PageResult]] = []
            for search in group:
                action_id = search.action.action_id
                future = self.pages.get(action_id)
                if action_id in window.included:
                    if future is not None and future.done():
                        # A frozen successful page must replay successfully.
                        ready.append((search, future.result()))
                    continue
                if future is not None and not future.done():
                    continue
                cp = self.director.checkpoint()
                unresolved = set(cp.budget.blocking_unresolved)
                if any(
                    s.physical_id in unresolved and s.quote.work.owner == action_id
                    for s in cp.budget.starts
                ):
                    self.stop("unknown", "Unresolved discovery request")
                    return (), True
                outcome = "stale" if action_id in window.late else "failure"
                if future is not None:
                    exc = future.exception()
                    if isinstance(exc, Unavailable):
                        outcome = "stale"
                    elif isinstance(exc, AdmissionDenied):
                        outcome = "budget"
                    elif isinstance(exc, SearchProviderError):
                        outcome = (
                            "empty" if exc.code == SearchFailureCode.EMPTY_RESULTS else "failure"
                        )
                    elif exc is not None:
                        raise exc
                self.complete(ActionDone(action_id=action_id, outcome=outcome))
                return (), True
            if ready and len(ready) == len(window.included):
                return tuple(ready), False
        return (), False

    def prepare_scout(self, search: SearchAction, page: PageResult, *, capacity: int) -> ScoutWork:
        return self.prepare_scout_pages(((search, page),), capacity=capacity)

    def prepare_scout_pages(
        self, pages: tuple[tuple[SearchAction, PageResult], ...], *, capacity: int
    ) -> ScoutWork:
        """Bind a frozen collection to its first planned search action."""
        if not pages:
            raise ValueError("empty discovery collection")
        queries = tuple((self._page_query(search, page), page) for search, page in pages)
        return prepare_page_scout(
            self.budget, pages[0][0].action.action_id, queries, capacity=capacity
        )

    def _page_query(
        self, search: SearchAction, page: PageResult
    ) -> V3PageQuery | V2RoundOneSearchQuery:
        if page.action != search.action:
            raise ValueError("page belongs to a different action")
        c = search.compiled
        key = search.action.action_id
        query = (
            V2RoundOneSearchQuery(
                run_id=c.run_id,
                query_id=key,
                direction=search.action.direction,
                provider=c.conceptual_query.provider,
                strategy=search.action.proposal.rationale,
                query_text=c.query_text,
                compiled_query=c,
                created_at=self.budget.clock(),
            )
            if not isinstance(c, V3CompiledQueryAction)
            else V3PageQuery(query_id=key, compiled_query=c)
        )
        return query

    def refill(
        self,
        *,
        plan_id: UUID,
        ordered: tuple[tuple[Assignment, Work, Work], ...],
        selector: Work,
        early: bool = False,
        priority_pending: tuple[UUID, ...] = (),
    ) -> SelectionBatch:
        return select_v3_sources(
            self.budget,
            plan_id=plan_id,
            ordered=ordered,
            selector=selector,
            early=early,
            priority_pending=priority_pending,
        )

    def recover(
        self,
        plan: RecoveryPlan,
        action: Action,
        work: Work,
        adapter: WigoloAcquisitionAdapter,
        request: ScrapeRequest,
    ) -> ServiceResult:
        """Use the shared transport lease and bind fuller text before returning to selection."""
        result = recover_capture(self.budget, plan, action, work, adapter, request)
        if result.capture:
            cp = self.director.checkpoint()
            previous = next(
                (
                    e.replacement_snapshot_id
                    for e in reversed(cp.recoveries)
                    if isinstance(e, RecoveryBinding) and e.work_id == plan.work_id
                ),
                None,
            )
            old = next(
                (
                    f.capture.snapshot
                    for f in cp.budget.finishes
                    if f.capture
                    and (
                        f.capture.snapshot.snapshot_id == previous
                        if previous
                        else f.capture.work_key == plan.initial_work_key
                    )
                ),
                None,
            )
            new = result.capture.snapshot
            if old and new.word_count > old.word_count:
                bind_replacement(
                    self.budget,
                    RecoveryBinding(
                        run=plan.run,
                        work_id=plan.work_id,
                        recovery_action_id=action.action_id,
                        previous_snapshot_id=old.snapshot_id,
                        replacement_snapshot_id=new.snapshot_id,
                    ),
                )
        return result

    def investigate(self, source_id: UUID) -> tuple[Pursuit, ...]:
        return investigate(self.budget, source_id)

    def expand(
        self,
        parent: SourceRef,
        relation: Method,
        credentials: Mapping[str, str],
        *,
        client: httpx.Client | None = None,
    ) -> Future[tuple[Pursuit, ...]]:
        from types import MappingProxyType

        keys = MappingProxyType(
            {k: credentials[k] for k in ("OPENALEX_API_KEY", "PUBMED_API_KEY") if k in credentials}
        )
        job = self.workers.submit(expand, self.budget, parent, relation, keys, client=client)
        job.add_done_callback(lambda _: self.budget.scheduler.notify())
        return job

    def register_link(self, lead: Lead) -> Pursuit:
        cp = self.director.checkpoint()
        auth = self.director.current(cp)
        kind = "trace" if lead.relation == "original" else "citation"
        if not auth or auth.decision.override_id != lead.key or auth.decision.extension != kind:
            raise ValueError("explicit Director target required")
        return freeze(self.budget, lead, review=auth.review_id)

    def complete(self, done: ActionDone) -> None:
        """Called by the owning worker after its last possible child has been assigned."""
        b = self.budget
        journal.append(b.path, b.run, done, b.clock())
        self.reconcile()

    def reconcile(self) -> FinalSettlement | None:
        b = self.budget
        with journal.budget_transaction(b.path, b.run) as (conn, replay):
            saved = replay.events.get("FinalSettlement")
            if isinstance(saved, FinalSettlement):
                return saved

            def publish(
                event: RoundSettled | BudgetRelease | Stopping | FinalSettlement,
            ) -> None:
                journal.publish(conn, replay, event, b.clock())

            for opened in tuple(e for e in replay.events.values() if isinstance(e, OpenRound)):
                n = opened.number
                if f"settled/{n}" in replay.events:
                    continue
                frontier = tuple(a.action_id for a in replay.history.actions if a.round_number == n)
                if (
                    any(f"done/{a}" not in replay.events for a in frontier)
                    or any(
                        a.round_number == n and sid not in replay.completed
                        for sid, a in replay.assigned.items()
                    )
                    or any(
                        replay.budget.starts[p].quote.work.round_number == n
                        and replay.budget.starts[p].quote.work.stage != "research_director"
                        for p in replay.budget.inflight | replay.budget.blocking_unknown
                    )
                ):
                    continue
                publish(
                    RoundSettled(
                        progress=round_progress(replay.checkpoint(), n, opened.baseline),
                        frontier=frontier,
                    )
                )
                keys = tuple(
                    k for k, (pid, _) in replay.budget.holds.items() if pid == opened.plan_id
                )
                if keys:
                    publish(
                        BudgetRelease(
                            run=b.run.ref,
                            plan_id=opened.plan_id,
                            keys=keys,
                            reason="round_drained",
                            evidence_sha256=fingerprint(replay.budget.plans[opened.plan_id]),
                        )
                    )
            cp = replay.checkpoint()
            if "Stopping" not in replay.events:
                if two_misses(cp.rounds):
                    publish(
                        Stopping(
                            run=b.run.ref,
                            reason="diminished_returns",
                            detail="Two consecutive settled misses",
                        )
                    )
                elif all(f"settled/{n}" in replay.events for n in range(1, 7)):
                    publish(
                        Stopping(
                            run=b.run.ref,
                            reason="six_rounds",
                            detail="Reached the sixth round",
                        )
                    )
            stop = replay.events.get("Stopping")
            if (
                not isinstance(stop, Stopping)
                or cp.budget.blocking_unresolved
                or cp.live.analysis_pending
                or len(cp.completed_sources) != len(cp.assignments)
                or any(
                    isinstance(o, OpenRound) and f"settled/{o.number}" not in replay.events
                    for o in cp.rounds
                )
                or any(
                    isinstance(e, ReviewIntent)
                    and f"director/{e.review_id}/ReviewResult" not in replay.events
                    for e in cp.reviews
                )
            ):
                return None
            # Any remaining planning slots are unused once all action frontiers close.
            for hold in cp.budget.holds:
                publish(
                    BudgetRelease(
                        run=b.run.ref,
                        plan_id=hold.plan_id,
                        keys=tuple(q.work.key for q in hold.quotes),
                        reason="unused_at_stop",
                        evidence_sha256=fingerprint(replay.budget.plans[hold.plan_id]),
                    )
                )
            from researchassistant.providers.v3_budget import optional_followup

            lost_followup = any(
                optional_followup(replay.budget.starts[pid].quote.work)
                for pid in replay.budget.unknown
            )
            final = FinalSettlement(
                run=b.run.ref,
                reason=(
                    "no_path"
                    if stop.reason == "unknown"
                    and stop.detail == "Planning attempt did not produce an executable decision"
                    and lost_followup
                    else stop.reason
                ),
                unresolved_gaps=open_gaps(cp),
                completed_sources=cp.completed_sources,
                revision=replay.revision,
            )
            publish(final)
            return final

    def release(self) -> FinalOrder:
        """Publish only after the entire asynchronous frontier has drained."""
        from researchassistant.agents.v3_final_run import run_final_stages
        from researchassistant.storage.v3_release import compile_release

        b = self.budget
        b.scheduler.check_cancelled()
        if self.reconcile() is None:
            raise ValueError("research has not settled")
        run_final_stages(b, self.director.provider, self.director.checkpoint)
        order = compile_release(self.director.checkpoint())
        with journal.budget_transaction(b.path, b.run) as (conn, replay):
            b.scheduler.check_cancelled()
            journal.publish(conn, replay, order, b.clock())
            b.scheduler.check_cancelled()
        return order
