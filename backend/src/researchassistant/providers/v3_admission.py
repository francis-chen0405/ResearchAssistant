"""One admission owner for a locked V3 run. No transport in a database transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock, Semaphore
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

from researchassistant.common.money import ExactUSD
from researchassistant.common.retrieval import LocalSearch
from researchassistant.contracts.v3_capture import CaptureReceipt
from researchassistant.contracts.v3_common import IncompatibleRun, V3Model, digest
from researchassistant.contracts.v3_evidence import Attempt, Outcome
from researchassistant.contracts.v3_run import V3Run
from researchassistant.providers.acquisition import CaptureControls, capture_controls
from researchassistant.providers.llm import LLMProvider, LLMRequest, LLMStage
from researchassistant.providers.mimo import MimoFailureCode, MimoProviderError
from researchassistant.providers.model_choices import v3_option_for, v3_stage_key
from researchassistant.providers.run_scheduler import RunScheduler
from researchassistant.providers.v2_budget import _completed_usage, _failure_usage
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_budget import (
    PRIORITIES,
    BudgetFinish,
    BudgetHold,
    BudgetRelease,
    BudgetStart,
    Plan,
    Quote,
    ServiceBound,
    Shortfall,
    Work,
)
from researchassistant.providers.v3_final_binding import request_final_binding
from researchassistant.providers.v3_forecast import (
    ForecastIdentity,
    ForecastObservation,
    RequestBound,
    forecast_stage,
    request_bound,
)
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.model_accounting_store import v3_observations
from researchassistant.storage.v3_checkpoint import Replay


class Decision(V3Model):
    hold: BudgetHold | None
    rejected: tuple[Shortfall, ...]
    additional: tuple[Quote, ...] = ()
    replayed: bool = False


class ServiceResult(V3Model):
    state: Literal["completed", "failed", "pre_dispatch_failure", "unknown"]
    cost_usd: ExactUSD | None = None
    unusable_results: int = Field(default=0, ge=0)
    usable_results: int | None = Field(default=None, ge=0)
    result_json: str | None = None
    capture: CaptureReceipt | None = Field(default=None, exclude_if=lambda v: v is None)


class ReplayFailure(RuntimeError):
    def __init__(self, reason: str, *, measured_invalid: bool = False) -> None:
        self.reason = reason
        self.measured_invalid = measured_invalid
        super().__init__(reason)


class AdmissionDenied(RuntimeError):
    def __init__(self, reason: Shortfall) -> None:
        self.reason = reason
        super().__init__(
            f"{reason.reason} {reason.resource} requires {reason.required}, "
            f"{reason.available} available after {reason.held} held and "
            f"{reason.committed} committed"
        )


def _explicit_rejection(exc: Exception) -> bool:
    return isinstance(exc, MimoProviderError) and (
        (exc.code == MimoFailureCode.RATE_LIMIT and exc.http_status == 429)
        or (exc.code == MimoFailureCode.AUTHENTICATION and exc.http_status in {401, 403})
    )


def _failure_state(
    exc: Exception, has_usage: bool
) -> Literal["invalid_output", "pre_dispatch_failure", "unknown"]:
    # An explicit rejection is terminal, but its full reservation is retained.
    # It must never be treated as proof of an unbilled transport.
    if _explicit_rejection(exc):
        return "pre_dispatch_failure"
    # Only a measured, repairable response can open an identical-input retry.
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)) or (
        isinstance(exc, MimoProviderError)
        and (
            isinstance(
                exc.__cause__,
                (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout),
            )
            or exc.pre_dispatch
        )
    ):
        return "pre_dispatch_failure"
    if (
        isinstance(exc, MimoProviderError)
        and exc.retryable
        and exc.code
        in {
            MimoFailureCode.MALFORMED_JSON,
            MimoFailureCode.SCHEMA,
            MimoFailureCode.TRUNCATED,
        }
    ):
        return "invalid_output"
    return "unknown"


def _validation_field(exc: BaseException | None, request: LLMRequest) -> str | None:
    """Return only a field declared by the local contract, never a model-supplied key."""
    if isinstance(exc, ValidationError):
        fields = request.requested_output_type.model_fields
        for error in exc.errors(include_input=False, include_context=False, include_url=False):
            loc = error["loc"]
            if loc and loc[0] in fields and error["type"] != "extra_forbidden":
                return loc[0]
    return None


class Estimates:
    """One history lookup per comparable family per decision."""

    def __init__(self, conn: sqlite3.Connection | journal.Transaction) -> None:
        self.conn = conn
        self.cache: dict[ForecastIdentity, tuple[ForecastObservation, ...]] = {}

    def quote(self, w: Work) -> Quote:
        identity = w.identity
        if not identity or not isinstance(w.bound, RequestBound):
            return Quote(work=w)
        if identity not in self.cache:
            self.cache[identity] = (
                self.conn.call(lambda db: v3_observations(db, identity, indexed=True))
                if isinstance(self.conn, journal.Transaction)
                else v3_observations(self.conn, identity)
            )
        return Quote(work=w, forecast=forecast_stage(identity, w.bound, self.cache[identity]))


class RunBudget:
    def __init__(
        self,
        path: Path,
        run: V3Run,
        routing: V2RoutingConfig,
        scheduler: RunScheduler,
        clock: Callable[[], datetime],
    ) -> None:
        self.path = path
        self.run = run
        self.routing = routing
        self.scheduler = scheduler
        self.retrieval = LocalSearch(run.settings.local_retrieval, scheduler.check_cancelled)
        self.clock = clock
        self._active: set[UUID] = set()
        self._browser_slots = Semaphore(1)
        self._lock = Lock()

    def model_work(
        self,
        request: LLMRequest,
        *,
        owner: UUID,
        round_number: int,
        size: int = 1,
        index: int = 0,
        number: int = 1,
    ) -> Work:
        """Use the same builder for complete planning templates and the concrete send."""
        stage = v3_stage_key(request.stage)
        if request.run_id != self.run.run_id or request.source_id != (
            owner if stage in {"analyst", "extractor"} else None
        ):
            raise ValueError("foreign run or source")
        route = next(r for r in self.run.settings.routes if r.stage == stage)
        bound = request_bound(
            request,
            self.routing.configuration_for_stage(request.stage).config,
            v3_option_for(request.model_alias),
            route,
        )
        return Work(
            owner=owner,
            round_number=round_number,
            index=index,
            number=number,
            prompt_sha256=request_final_binding(request)
            if request.stage in {LLMStage.SYNTHESIZER, LLMStage.REVIEWER}
            else digest(
                f"{request.prompt.version}/{request.prompt.sha256}/"
                f"{request.requested_output_type.__name__}"
            ),
            stage=stage,
            bound=bound,
            size=size,
            source_tokens=request.source_token_cap or 60000,
            source_calls=request.source_physical_call_cap or 3,
        )

    @contextmanager
    def _transaction(
        self,
    ) -> Iterator[tuple[sqlite3.Connection | journal.Transaction, Replay]]:
        self.scheduler.check_cancelled()
        with (
            self._lock,
            journal.budget_transaction(self.path, self.run) as (conn, replay),
        ):
            self.scheduler.check_cancelled()
            ledger = replay.budget
            if ledger.blocking_unknown or ledger.inflight - self._active:
                raise AdmissionDenied(
                    Shortfall(
                        reason="unknown_outcome",
                        resource="transport",
                        required=Decimal(1),
                        available=Decimal(0),
                        held=Decimal(0),
                        committed=Decimal(1),
                    )
                )
            yield conn, replay

    def choose(self, plans: tuple[Plan, ...], *, plan_id: UUID) -> Decision:
        """Try useful options in value order. Ties retain the caller's query/prefix order."""
        if not plans:
            raise ValueError("no actionable work")
        with self._transaction() as (conn, replay):
            ledger = replay.budget
            prior = ledger.plans.get(plan_id)
            if prior:
                if not any(
                    p.priority == prior.priority and p.steps == tuple(q.work for q in prior.quotes)
                    for p in plans
                ):
                    raise ValueError("changed saved plan")
                return Decision(hold=prior, rejected=(), replayed=True)
            estimates = Estimates(conn)
            rejected = []
            for plan in sorted(plans, key=lambda p: PRIORITIES.index(p.priority)):
                plan = Plan.model_validate(plan)
                for w in (*plan.steps, *plan.additional):
                    ledger.validate(w)
                if any(w.key in ledger.holds for w in plan.steps):
                    raise ValueError("duplicate hold owner")
                scout = sum(w.size for w in plan.steps if w.stage == "scout")
                if scout > plan.scout_capacity:
                    rejected.append(
                        Shortfall(
                            resource="scout",
                            reason="scout_capacity",
                            required=Decimal(scout),
                            available=Decimal(plan.scout_capacity),
                            held=Decimal(0),
                            committed=Decimal(0),
                        )
                    )
                    continue
                quotes = tuple(estimates.quote(w) for w in plan.steps)
                additional = tuple(estimates.quote(w) for w in plan.additional)
                blocked = ledger.check(quotes, additional=additional)
                if blocked:
                    rejected.append(blocked)
                    continue
                hold = BudgetHold(
                    run=self.run.ref,
                    plan_id=plan_id,
                    priority=plan.priority,
                    quotes=quotes,
                )
                journal.publish(conn, replay, hold, self.clock())
                return Decision(hold=hold, rejected=tuple(rejected), additional=additional)
            return Decision(hold=None, rejected=tuple(rejected))

    def protect_sources(
        self, pairs: tuple[tuple[Work, Work], ...], *, selector: Work, plan_id: UUID
    ) -> Decision:
        """A failing prefix rules out every longer prefix. Price each pair at most once."""
        if not pairs or len({e.owner for e, _ in pairs}) != len(pairs):
            raise ValueError("empty or duplicate source queue")
        with self._transaction() as (conn, replay):
            ledger = replay.budget
            prior = ledger.plans.get(plan_id)
            if prior:
                original = tuple(q.work for q in prior.quotes)
                candidates = tuple(w for pair in pairs for w in pair)
                if original != candidates and original != (
                    selector,
                    *candidates[: len(original) - 1],
                ):
                    raise ValueError("changed saved queue")
                return Decision(hold=prior, rejected=(), replayed=True)
            estimates = Estimates(conn)
            prefix: tuple[Quote, ...] = ()
            rejected = []
            for pair in pairs:
                for w in pair:
                    if w.key in ledger.holds:
                        raise ValueError("duplicate hold owner")
                    ledger.validate(w)
                trial = (*prefix, *(estimates.quote(w) for w in pair))
                blocked = ledger.check(trial)
                if blocked:
                    rejected.append(blocked)
                    break
                prefix = trial
            if prefix and rejected:
                ledger.validate(selector)
                selection = estimates.quote(selector)
                while prefix:
                    blocked = ledger.check((selection, *prefix))
                    if not blocked:
                        prefix = (selection, *prefix)
                        break
                    rejected.append(blocked)
                    prefix = prefix[:-2]
            if not prefix:
                return Decision(hold=None, rejected=tuple(rejected))
            hold = BudgetHold(
                run=self.run.ref, plan_id=plan_id, priority="extraction", quotes=prefix
            )
            journal.publish(conn, replay, hold, self.clock())
            return Decision(hold=hold, rejected=tuple(rejected))

    def release(self, event: BudgetRelease) -> None:
        """Only unconverted slots in the named plan can be retired."""
        journal.append(self.path, self.run, event, self.clock())
        self.scheduler.notify()

    def _reserve(self, work: Work, attempt: Attempt | None, physical_id: UUID) -> BudgetStart:
        with self._transaction() as (conn, replay):
            if work.key in replay.budget.by_work or work.key in replay.budget.closed:
                raise ValueError("work already started or closed")
            quote = Estimates(conn).quote(work)
            reason = replay.budget.check((quote,), converting=work.key)
            if not reason:
                start = BudgetStart(
                    run=self.run.ref,
                    physical_id=physical_id,
                    quote=quote,
                    attempt=attempt,
                )
                if not journal.publish(conn, replay, start, self.clock()).inserted:
                    raise ValueError("previously dispatched")
        # A rejected check has not mutated the journal or its replay. Exit the
        # transaction normally so the worker can keep its validated cache.
        if reason:
            raise AdmissionDenied(reason)
        return start

    def reconcile(self, finish: BudgetFinish) -> None:
        """A verified known response can be published again, never transported again."""
        journal.append(self.path, self.run, finish, self.clock())
        self.scheduler.notify()

    @contextmanager
    def _started(self, work: Work, attempt: Attempt | None) -> Iterator[BudgetStart]:
        physical_id = attempt.physical_id if attempt else uuid4()
        with self._lock:
            if physical_id in self._active:
                raise ValueError("attempt already active")
            self._active.add(physical_id)
        try:
            yield self._reserve(work, attempt, physical_id)
        finally:
            with self._lock:
                self._active.discard(physical_id)

    def replay_model(
        self,
        request: LLMRequest,
        *,
        owner: UUID,
        round_number: int,
        size: int = 1,
        index: int = 0,
        number: int = 1,
    ) -> BaseModel | None:
        """Return a saved response; a started call is never sent again."""
        work = self.model_work(
            request,
            owner=owner,
            round_number=round_number,
            size=size,
            index=index,
            number=number,
        )
        self.scheduler.check_cancelled()
        with self._lock, journal.budget_transaction(self.path, self.run) as (_, replay):
            start = replay.budget.by_work.get(work.key)
            if start is None:
                return None
            if start.quote.work != work:
                raise IncompatibleRun("changed saved model request")
            finish = replay.budget.finishes.get(start.physical_id)
            if finish is None or finish.state == "unknown":
                raise ReplayFailure("unknown")
            if finish.state != "completed" or finish.result_json is None:
                invalid = finish.state == "invalid_output"
                raise ReplayFailure(
                    "invalid" if invalid else "failure",
                    measured_invalid=invalid and start.physical_id not in replay.budget.unmeasured,
                )
            return request.requested_output_type.model_validate_json(finish.result_json)

    def dispatch_model(
        self,
        request: LLMRequest,
        *,
        owner: UUID,
        round_number: int,
        provider: LLMProvider,
        size: int = 1,
        index: int = 0,
        number: int = 1,
        attempt: Attempt | None = None,
        assess: Callable[[BaseModel], Outcome] | None = None,
        reserved: Callable[[], None] | None = None,
        count_usable: Callable[[BaseModel], int] | None = None,
        validate_output: Callable[[BaseModel], BaseModel] | None = None,
        transform_output: Callable[[BaseModel], BaseModel] | None = None,
        pre_dispatch: Callable[[], None] | None = None,
    ) -> BaseModel:
        """Supply the raw routed adapter, never a second budgeted provider."""
        if getattr(provider, "defers_dispatch_intents", False):
            raise ValueError("run already owns physical accounting")
        if (attempt is None) != (assess is None):
            raise ValueError("source calls need a typed outcome builder")
        stage = v3_stage_key(request.stage)
        key = v3_option_for(request.model_alias).base_url
        with self.scheduler.model_slot(stage, key) as free:
            if pre_dispatch:
                pre_dispatch()
            work = self.model_work(
                request,
                owner=owner,
                round_number=round_number,
                size=size,
                index=index,
                number=number,
            )
            with self._started(work, attempt) as start:
                if reserved:
                    reserved()
                try:
                    with self.scheduler.physical_request(stage):
                        output = provider.generate(request)
                except Exception as exc:
                    free()
                    if getattr(exc, "capacity_overload", False):
                        self.scheduler.overload(key, getattr(exc, "retry_after_seconds", 0) or 0)
                    else:
                        self.scheduler.failure(key)
                    usage = _failure_usage(provider)
                    state = _failure_state(exc, usage is not None)
                    self.reconcile(
                        BudgetFinish(
                            run=self.run.ref,
                            physical_id=start.physical_id,
                            state=state,
                            validation_code=exc.code.value
                            if state == "invalid_output" and isinstance(exc, MimoProviderError)
                            else None,
                            validation_field=_validation_field(exc.__cause__, request)
                            if state == "invalid_output"
                            else None,
                            no_dispatch_charge=True
                            if state == "pre_dispatch_failure"
                            and usage is None
                            and not _explicit_rejection(exc)
                            else None,
                            usage=usage,
                            outcome=Outcome(attempt=attempt, state=state) if attempt else None,
                        )
                    )
                    raise
                free()
                self.scheduler.success(key)
                raw_output = output
                if validate_output:
                    try:
                        if transform_output:
                            output = transform_output(output)
                        validate_output(output)
                    except ValueError as exc:
                        self.reconcile(
                            BudgetFinish(
                                run=self.run.ref,
                                physical_id=start.physical_id,
                                state="invalid_output",
                                validation_code="semantic_validation",
                                validation_field=_validation_field(exc, request),
                                usage=_completed_usage(provider, request, raw_output),
                            )
                        )
                        raise
                outcome = assess(output) if assess else None
                self.reconcile(
                    BudgetFinish(
                        run=self.run.ref,
                        physical_id=start.physical_id,
                        state=outcome.state if outcome else "completed",
                        outcome=outcome,
                        usage=_completed_usage(provider, request, raw_output),
                        result_json=None if outcome else output.model_dump_json(),
                        usable_results=count_usable(output) if count_usable else None,
                    )
                )
                return output

    def dispatch_service(
        self,
        work: Work,
        *,
        concrete: Callable[[], ServiceBound],
        send: Callable[[ServiceBound], ServiceResult],
    ) -> ServiceResult:
        """Reprice one actual request after service and transport capacity are available."""
        if not isinstance(work.bound, ServiceBound):
            raise ValueError("expected service request")
        prefix = "capture" if work.stage in {"capture", "resolve"} else "provider"
        key = f"{prefix}:{work.bound.provider}"
        with self.scheduler.service_slot(key, lambda: None):
            # Explicit acquisition is important: Semaphore.__enter__ bypasses
            # TransportSlots.acquire and would decrement an uncounted lease.
            controls = CaptureControls(
                accept_verified_html=lambda _: False,
                transport_slots=self.scheduler.transport_slots,
                browser_slots=self._browser_slots,
                check_cancelled=self.scheduler.check_cancelled,
                browser_waiting=self.scheduler.browser_waiting,
            )
            with (
                capture_controls(controls)
                if work.stage in {"capture", "resolve"}
                else controls.transport_slot()
            ):
                self.scheduler.check_cancelled()
                bound = ServiceBound.model_validate(concrete())
                if bound.provider != work.bound.provider:
                    raise ValueError("service route changed")
                actual = Work.model_validate(work.model_copy(update={"bound": bound}))
                with self._started(actual, None) as start:
                    result = ServiceResult.model_validate(send(bound))
                    self.reconcile(
                        BudgetFinish(
                            run=self.run.ref,
                            physical_id=start.physical_id,
                            state=result.state,
                            no_dispatch_charge=True
                            if result.state == "pre_dispatch_failure" and result.cost_usd == 0
                            else None,
                            service_cost_usd=result.cost_usd,
                            unusable_results=result.unusable_results,
                            usable_results=result.usable_results,
                            result_json=result.result_json,
                            capture=result.capture,
                        )
                    )
                    return result
