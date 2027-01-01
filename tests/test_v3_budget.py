"""Progressive admission through the locked V3 run and real SQLite journal."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Event
from time import perf_counter
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel
from test_stage_model_choices import _request
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample, settle
from test_v3_restart import intent

from researchassistant.agents.post_analysis_round import protect_v3_followup
from researchassistant.agents.v2_source_selection import protect_v3_source_queue
from researchassistant.contracts.model_contracts import ModelUsageMetadata
from researchassistant.contracts.v3_common import IncompatibleRun, digest, fingerprint
from researchassistant.contracts.v3_evidence import Outcome
from researchassistant.providers.llm import LLMRequest, LLMStage, V2CancellationRequested
from researchassistant.providers.mimo import _usage
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.pricing import v3_price_cap
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    Decision,
    RunBudget,
    ServiceResult,
)
from researchassistant.providers.v3_budget import (
    BudgetFinish,
    BudgetRelease,
    BudgetSnapshot,
    Plan,
    ServiceBound,
    Work,
)
from researchassistant.research.v2_orchestrator import _v3_budget_scope
from researchassistant.storage.v3_transactions import append, read_checkpoint
from researchassistant.storage.v3_worker import lookup

D = Decimal


@contextmanager
def owner(
    path: Path,
    cost: str = "0.20",
    calls: int = 160,
    run_id: UUID | None = None,
    tokens: int = 1_000_000,
) -> Iterator[RunBudget]:
    s = settings()
    budgets = s.budgets.model_copy(
        update=dict(
            max_model_cost_usd=D(cost),
            acquisition_budgets=(
                s.budgets.acquisition_budgets[0].model_copy(
                    update=dict(max_cost_usd=D("0.008"), max_requests=2)
                ),
            ),
        )
    )
    limits = s.round_limits.model_copy(
        update=dict(physical_calls_per_run=calls, model_tokens_per_run=tokens)
    )
    s = s.model_copy(update=dict(budgets=budgets, round_limits=limits))
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(path, run_id or uuid4(), "Exact Claim", s, lambda: NOW, routing) as b:
        yield b


def snapshot(b: RunBudget) -> BudgetSnapshot:
    return read_checkpoint(b.path, b.run.run_id).budget


def request(
    b: RunBudget, stage: LLMStage, inputs: int = 5000, source: UUID | None = None
) -> LLMRequest:
    r = _request(stage, V3StageModelSelections().for_stage(stage))
    return r.model_copy(
        update=dict(run_id=b.run.run_id, source_id=source, rendered_prompt="a" * inputs)
    )


def work(
    b: RunBudget,
    stage: LLMStage,
    inputs: int = 5000,
    source: UUID | None = None,
    size: int = 1,
    index: int = 0,
) -> Work:
    return b.model_work(
        request(b, stage, inputs, source),
        owner=source or uuid4(),
        round_number=6,
        size=size,
        index=index,
    )


def service(stage: str = "page", fee: str | None = None) -> Work:
    bound = ServiceBound(
        provider="openalex" if stage == "page" else "fixture",
        max_cost_usd=D(fee or ("0.001" if stage == "page" else "0.004")),
        request_sha256=digest("service"),
        basis="configured_upper_bound",
    )
    return Work(stage=stage, owner=uuid4(), round_number=6, bound=bound)


def pair(b: RunBudget, source: UUID | None = None) -> tuple[Work, Work]:
    sid = source or uuid4()
    return work(b, LLMStage.EXTRACTOR, source=sid), work(b, LLMStage.ANALYST, source=sid)


def followup(
    b: RunBudget,
    *,
    capacity: int = 60,
    small: str = "0.070",
    extra: bool = True,
    pending: bool = False,
) -> Decision:
    extraction, analysis = pair(b)
    base = D("0.020932") + D("0.003072") + (D("0.020932") if pending else 0)
    scout = work(b, LLMStage.SCOUT, int((D(small) - base) / D("0.00000025")))
    return protect_v3_followup(
        b,
        plan_id=uuid4(),
        director=work(b, LLMStage.GAP_ANALYSIS) if pending else None,
        search_agent=work(b, LLMStage.SEARCH_AGENT) if pending else None,
        selector=None,
        pages=(service(), service()) if extra else (service(),),
        scout_batches=(scout, work(b, LLMStage.SCOUT, 67712)) if extra else (scout,),
        capture=service("capture"),
        extraction=extraction,
        analysis=analysis,
        scout_capacity=capacity,
        targeted=True,
    )


class Adapter:
    def __init__(self, b: RunBudget, *, missing: bool = False) -> None:
        self.b = b
        self.sends = 0
        self.missing = missing

    def generate(self, r: LLMRequest) -> BaseModel:
        assert snapshot(self.b).unresolved
        self.sends += 1
        return r.input_artifact

    def usage_for(self, r: LLMRequest, out: BaseModel, record: object) -> ModelUsageMetadata | None:
        return None if self.missing else usage()


def usage() -> ModelUsageMetadata:
    return _usage(
        dict(prompt_tokens=500, completion_tokens=100, total_tokens=600), v3_price_cap("gpt-6-luna")
    )


def test_minimum_path_and_separate_provider_balances(tmp_path: Path) -> None:
    with owner(tmp_path / "path.db", "0.087128245") as b:
        assert D("0.098177") > snapshot(b).balance("model/usd").remaining
        start = perf_counter()
        d = followup(b, pending=True)
        print("two-option path seconds", perf_counter() - start)
        assert d.hold and d.rejected[0].required == D("0.090")
        snap = snapshot(b)
        assert snap.balance("model/usd").held == D("0.070")
        assert snap.balance("model/usd").remaining == D("0.017128245")
        assert snap.balance("model/calls").held == 5
        assert snap.balance("provider/openalex/usd").held == D("0.001")
        assert snap.balance("acquisition/fixture/usd").held == D("0.004")
        assert not snap.starts

    with owner(tmp_path / "low.db", "0.03603743") as b:
        denied = followup(b, small="0.040", extra=False)
        assert not denied.hold and denied.rejected[0].required == D("0.040")
        assert denied.rejected[0].resource == "model/usd"
        assert not snapshot(b).holds
    with owner(tmp_path / "scout.db") as b:
        assert followup(b, capacity=0).rejected[-1].reason == "scout_capacity"
        assert not snapshot(b).starts


def test_service_reprice_release_and_unusable(tmp_path: Path) -> None:
    with owner(tmp_path / "provider.db") as b:
        plan = followup(b, extra=False).hold
        assert plan
        page = plan.quotes[0].work
        with pytest.raises(AdmissionDenied, match="provider/openalex/usd"):
            b.dispatch_service(
                page,
                concrete=lambda: service(fee="0.011").bound,
                send=lambda _: pytest.fail("overdraft"),
            )
        assert not snapshot(b).starts
        b.dispatch_service(
            page,
            concrete=lambda: page.bound,
            send=lambda _: ServiceResult(
                state="completed", cost_usd=D("0.0005"), unusable_results=3, usable_results=0
            ),
        )
        snap = snapshot(b)
        assert snap.unusable_results == 3
        assert snap.balance("provider/openalex/usd").spent == D("0.0005")
        assert snap.balance("model/usd").spent == 0
        assert snap.balance("acquisition/fixture/usd").held == D("0.004")
        with pytest.raises(ValueError, match="unused"):
            b.release(
                BudgetRelease(
                    run=b.run.ref,
                    plan_id=plan.plan_id,
                    keys=(page.key,),
                    reason="empty_page",
                    evidence_sha256=fingerprint(snap.finishes[0]),
                )
            )
        b.release(
            BudgetRelease(
                run=b.run.ref,
                plan_id=plan.plan_id,
                keys=tuple(q.work.key for q in plan.quotes[1:]),
                reason="empty_page",
                evidence_sha256=fingerprint(snap.finishes[0]),
            )
        )
        assert not snapshot(b).holds
        assert snapshot(b).balance("provider/openalex/calls").spent == 1


def test_three_workers_last_allowance(tmp_path: Path) -> None:
    with owner(tmp_path / "race.db", calls=1) as b:
        adapter = Adapter(b)
        gate = Barrier(3)

        def send(i: int) -> bool:
            gate.wait(timeout=5)
            try:
                b.dispatch_model(
                    request(b, LLMStage.PLANNER), provider=adapter, owner=uuid4(), round_number=1
                )
            except AdmissionDenied as e:
                assert e.reason.resource == "model/calls"
                return False
            return True

        with ThreadPoolExecutor(3) as pool:
            assert sum(pool.map(send, range(3))) == 1
        assert adapter.sends == 1
        state = snapshot(b)
        assert state.balance("model/calls").remaining == 0
        assert state.balance("model/usd").spent == usage().cost_usd
        assert state.forecast_errors[0][1] < 0


def test_pending_then_settled_without_double_count(tmp_path: Path) -> None:
    entered, finish = Event(), Event()

    class Pending(Adapter):
        def generate(self, r: LLMRequest) -> BaseModel:
            entered.set()
            assert finish.wait(5)
            return super().generate(r)

    with owner(tmp_path / "wait.db", "0.071") as b, ThreadPoolExecutor(1) as pool:
        job = pool.submit(
            b.dispatch_model,
            request(b, LLMStage.PLANNER),
            owner=uuid4(),
            round_number=1,
            provider=Pending(b),
        )
        assert entered.wait(5)
        try:
            denied = followup(b, extra=False)
            assert denied.rejected[0].reason == "wait_for_settlement"
        finally:
            finish.set()
        job.result()
        assert followup(b, extra=False).hold
        state = snapshot(b)
        assert state.balance("model/usd").committed == 0
        assert state.balance("model/usd").remaining == D("0.001") - usage().cost_usd


def test_history_current_run_once_and_expensive_send(tmp_path: Path) -> None:
    path = tmp_path / "samples.db"
    for count in (6, 4):
        with owner(path, "0.08") as b:
            adapter = Adapter(b)
            for _ in range(count):
                b.dispatch_model(
                    request(b, LLMStage.SCOUT), provider=adapter, owner=uuid4(), round_number=1
                )
            if count == 4:
                hold = followup(b, extra=False).hold
                assert hold
                scout = next(q for q in hold.quotes if q.work.stage == "scout")
                assert scout.forecast.sample_size == 10 and scout.forecast.basis == "compatible_p90"
                assert scout.forecast.cost_usd < scout.work.bound.max_cost_usd
                worker = lookup(b.path, b.run.run_id)
                assert worker is not None and worker.replay is not None
                replay = worker.replay
                with pytest.raises(AdmissionDenied, match="model/usd"):
                    b.dispatch_model(
                        request(b, LLMStage.SCOUT, 300000),
                        owner=scout.work.owner,
                        round_number=6,
                        provider=adapter,
                    )
                assert worker.replay is replay
                assert adapter.sends == 4
                assert snapshot(b).balance("model/usd").held == D("0.070")


def test_selection_source_hold_and_two_groups(tmp_path: Path) -> None:
    path = tmp_path / "source.db"
    with owner(path) as b:
        history, assigned, extracted = sample(b.run)
        for item in (*history.gaps, *history.actions, assigned):
            append(path, b.run, item, NOW)
        sid = assigned.source.source_id
        first = pair(b, sid)
        selector = work(b, LLMStage.SOURCE_SELECTION)
        pid = uuid4()
        for _ in range(2):
            choice = protect_v3_source_queue(b, plan_id=pid, ordered=(first,), selector=selector)
            assert choice.hold and len(choice.hold.quotes) == 2
        with pytest.raises(ValueError, match="hold"):
            protect_v3_source_queue(b, plan_id=uuid4(), ordered=(first,), selector=selector)
        assert snapshot(b).balance("model/calls").held == 2
        adapter = Adapter(b)
        attempt = intent(assigned)
        b.dispatch_model(
            request(b, LLMStage.EXTRACTOR, source=sid),
            owner=sid,
            round_number=6,
            provider=adapter,
            attempt=attempt,
            assess=lambda _: Outcome(attempt=attempt, state="completed", result=extracted),
        )
        assert snapshot(b).balance("model/calls").held == 1
        group = extracted.groups[1]
        second = work(b, LLMStage.ANALYST, source=sid, size=len(group.members), index=1)
        assert b.choose((Plan(priority="analysis", steps=(second,)),), plan_id=uuid4()).hold
        for i, g in enumerate(extracted.groups):
            a = intent(g)
            response = Outcome(attempt=a, state="completed", result=settle(g))
            b.dispatch_model(
                request(b, LLMStage.ANALYST, source=sid),
                owner=sid,
                round_number=6,
                provider=adapter,
                attempt=a,
                index=i,
                size=len(g.members),
                assess=lambda _, saved=response: saved,
            )
        state = read_checkpoint(path, b.run.run_id)
        assert state.completed_sources == (sid,)
        assert state.budget.balance(f"source/{sid}/calls").spent == 3
        assert not state.budget.holds and not state.uncertain
        assert adapter.sends == 3
    with owner(tmp_path / "selector.db", "0.035") as b:
        result = protect_v3_source_queue(
            b,
            plan_id=uuid4(),
            ordered=(pair(b), pair(b)),
            selector=work(b, LLMStage.SOURCE_SELECTION),
        )
        assert result.hold and result.hold.quotes[0].work.stage == "source_selection"
        assert len(result.hold.quotes) == 3


def test_unsettled_restart_and_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "interrupt.db"
    saved = []

    def crash(finish: BudgetFinish) -> None:
        saved.append(finish)
        raise RuntimeError("interrupted")

    with owner(path) as b:
        rid = b.run.run_id
        monkeypatch.setattr(b, "reconcile", crash)
        key = uuid4()
        adapter = Adapter(b)
        with pytest.raises(RuntimeError, match="interrupted"):
            b.dispatch_model(
                request(b, LLMStage.PLANNER), owner=key, round_number=1, provider=adapter
            )
        assert snapshot(b).balance("model/usd").committed == D("0.007394")
        with pytest.raises(AdmissionDenied, match="unknown_outcome"):
            followup(b)
    with pytest.raises(IncompatibleRun, match="unresolved"), owner(path, run_id=rid):
        pytest.fail("cannot resume unresolved start")
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TRIGGER crash BEFORE INSERT ON v3_journal
        WHEN NEW.artifact_type='BudgetFinish' BEGIN SELECT RAISE(ABORT,'cut'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        append(path, b.run, saved[0], NOW)
    assert snapshot(b).balance("model/usd").committed > 0
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TRIGGER crash")
    assert append(path, b.run, saved[0], NOW).inserted
    assert not append(path, b.run, saved[0], NOW).inserted
    with owner(path, run_id=rid) as resumed:
        with pytest.raises(ValueError, match="already started"):
            resumed.dispatch_model(
                request(resumed, LLMStage.PLANNER), owner=key, round_number=1, provider=adapter
            )
        assert adapter.sends == 1
        assert snapshot(resumed).balance("model/usd").spent == usage().cost_usd


def test_missing_usage_cancel_and_unknown(tmp_path: Path) -> None:
    with owner(tmp_path / "uncertain.db") as b:
        adapter = Adapter(b, missing=True)
        b.dispatch_model(
            request(b, LLMStage.PLANNER), owner=uuid4(), round_number=1, provider=adapter
        )
        snap = snapshot(b)
        assert snap.balance("model/usd").committed == D("0.007394")
        assert not snap.forecast_errors
        plan = followup(b, extra=False).hold
        page = plan.quotes[0].work
        b.dispatch_service(
            page, concrete=lambda: page.bound, send=lambda _: ServiceResult(state="unknown")
        )
        assert snapshot(b).balance("provider/openalex/usd").committed == D("0.001")
        assert snapshot(b).unresolved and not snapshot(b).blocking_unresolved
        followup(b)
        b.scheduler.stop_admission()
        with pytest.raises(V2CancellationRequested):
            b.dispatch_model(
                request(b, LLMStage.PLANNER), owner=uuid4(), round_number=1, provider=adapter
            )
        assert len(snapshot(b).starts) == 2


@pytest.mark.parametrize("calls,allowed", [(2, False), (3, True)])
def test_measured_retry_never_displaces_group(tmp_path: Path, calls: int, allowed: bool) -> None:
    path = tmp_path / "retry.db"
    with owner(path, calls=calls) as b:
        history, assigned, extracted = sample(b.run)
        for item in (*history.gaps, *history.actions, assigned):
            append(path, b.run, item, NOW)
        sid = assigned.source.source_id
        assert protect_v3_source_queue(
            b, plan_id=uuid4(), ordered=(pair(b, sid),), selector=work(b, LLMStage.SOURCE_SELECTION)
        ).hold
        adapter = Adapter(b)
        r = request(b, LLMStage.EXTRACTOR, source=sid)
        first = intent(assigned)
        b.dispatch_model(
            r,
            owner=sid,
            round_number=6,
            provider=adapter,
            attempt=first,
            assess=lambda _: Outcome(attempt=first, state="invalid_output"),
        )
        assert snapshot(b).balance("model/calls").held == 1
        repair = intent(assigned, 2)

        def retry() -> None:
            b.dispatch_model(
                r,
                owner=sid,
                round_number=6,
                provider=adapter,
                attempt=repair,
                number=2,
                assess=lambda _: Outcome(attempt=repair, state="completed", result=extracted),
            )

        if not allowed:
            with pytest.raises(AdmissionDenied, match="model/calls"):
                retry()
            assert adapter.sends == 1
            return
        retry()
        with pytest.raises(ValueError, match="already started"):
            retry()
        assert adapter.sends == 2
        assert snapshot(b).balance("model/calls").remaining == 0
        second = work(b, LLMStage.ANALYST, source=sid, index=1, size=4)
        assert not b.choose((Plan(priority="analysis", steps=(second,)),), plan_id=uuid4()).hold
        assert snapshot(b).balance(f"source/{sid}/calls").held == 1


def test_stricter_source_run_and_provider_limits(tmp_path: Path) -> None:
    with owner(tmp_path / "resource.db") as b:
        e, a = pair(b)
        large = work(b, LLMStage.EXTRACTOR, 40000, e.owner)
        d = b.choose((Plan(priority="extraction", steps=(large, a)),), plan_id=uuid4())
        assert d.rejected[0].resource == f"source/{e.owner}/tokens"
        smaller = a.model_copy(update=dict(source_calls=1))
        d = b.choose((Plan(priority="extraction", steps=(e, smaller)),), plan_id=uuid4())
        assert d.rejected[0].resource == f"source/{e.owner}/calls"
        with pytest.raises(ValueError, match="underpriced"):
            b.choose(
                (
                    Plan(
                        priority="targeted",
                        steps=(
                            service(fee="0.0001"),
                            work(b, LLMStage.SCOUT),
                            service("capture"),
                            e,
                            a,
                        ),
                    ),
                ),
                plan_id=uuid4(),
            )
        capture = service("capture")
        free = capture.model_copy(
            update=dict(
                bound=capture.bound.model_copy(
                    update=dict(max_cost_usd=D(0), basis="documented_free")
                )
            )
        )
        with pytest.raises(ValueError, match="nonzero"):
            b.choose((Plan(priority="capture", steps=(free,)),), plan_id=uuid4())
        assert not snapshot(b).holds
    with owner(tmp_path / "tokens.db", tokens=28000) as b:
        blocked = b.choose((Plan(priority="extraction", steps=pair(b)),), plan_id=uuid4())
        assert blocked.rejected[0].resource == "model/tokens"


def test_interrupt_after_reserving_and_capacity_cancellation(tmp_path: Path) -> None:
    class Lost(Adapter):
        def generate(self, r: LLMRequest) -> BaseModel:
            assert snapshot(self.b).unresolved
            raise KeyboardInterrupt()

    path = tmp_path / "crash.db"
    with owner(path) as b:
        with pytest.raises(KeyboardInterrupt):
            b.dispatch_model(
                request(b, LLMStage.PLANNER), provider=Lost(b), owner=uuid4(), round_number=1
            )
        state = snapshot(b)
        assert len(state.unresolved) == 1 and len(state.starts) == 1 and not state.finishes
        assert state.balance("model/usd").committed == D("0.007394")
    with pytest.raises(IncompatibleRun, match="unresolved"), owner(path, run_id=b.run.run_id):
        pytest.fail("cannot resend")
    with owner(tmp_path / "capacity.db") as b, ThreadPoolExecutor(1) as pool:
        b.scheduler.provider("https://api.openai.com/v1").limit = 0
        task = pool.submit(
            b.dispatch_model,
            request(b, LLMStage.PLANNER),
            provider=Adapter(b),
            owner=uuid4(),
            round_number=1,
        )
        try:
            with b.scheduler.condition:
                assert b.scheduler.condition.wait_for(lambda: bool(b.scheduler.waiters), timeout=5)
            assert not snapshot(b).starts
        finally:
            b.scheduler.stop_admission()
        with pytest.raises(V2CancellationRequested):
            task.result(timeout=5)
        assert not snapshot(b).starts


def test_shorter_forecast_priority_and_decision_dependency(tmp_path: Path) -> None:
    with owner(tmp_path / "priority.db", "0.08") as b:
        e, a = pair(b)
        source = Plan(priority="extraction", steps=(e, a))
        capture = Plan(priority="capture", steps=(service("capture"),))
        page = service()
        search = Plan(
            priority="targeted",
            steps=(
                work(b, LLMStage.GAP_ANALYSIS),
                work(b, LLMStage.SEARCH_AGENT),
                page,
                work(b, LLMStage.SCOUT),
                service("capture"),
                e,
                a,
            ),
        )
        chosen = b.choose((search, capture, source), plan_id=uuid4())
        assert chosen.hold.priority == "extraction"
        assert snapshot(b).balance("model/calls").held == 2
        b.release(
            BudgetRelease(
                run=b.run.ref,
                plan_id=chosen.hold.plan_id,
                keys=(e.key, a.key),
                reason="cancelled",
                evidence_sha256=fingerprint(chosen.hold),
            )
        )
        plan = Plan(priority="targeted", steps=(*search.steps[:-2], *pair(b)))
        ambitious = plan.model_copy(update=dict(additional=(work(b, LLMStage.SCOUT, 180000),)))
        decision = b.choose((ambitious, plan), plan_id=uuid4())
        assert decision.hold and decision.rejected[0].reason == "forecast"
        with pytest.raises(ValueError, match="completed decision"):
            b.dispatch_service(
                page,
                concrete=lambda: page.bound,
                send=lambda _: pytest.fail("search before Director"),
            )
        assert not snapshot(b).starts


def test_director_slot_and_service_charge_isolation(tmp_path: Path) -> None:
    with owner(tmp_path / "decisions.db") as b:
        plan = followup(b, pending=True, extra=False).hold
        assert plan
        adapter = Adapter(b)
        for q, stage in zip(
            plan.quotes[:2], (LLMStage.GAP_ANALYSIS, LLMStage.SEARCH_AGENT), strict=True
        ):
            b.dispatch_model(
                request(b, stage), provider=adapter, owner=q.work.owner, round_number=6
            )
        page = plan.quotes[2].work
        b.dispatch_service(
            page,
            concrete=lambda: page.bound,
            send=lambda _: ServiceResult(state="completed", cost_usd=D("0.001"), usable_results=2),
        )
        scout = plan.quotes[3].work
        b.dispatch_model(
            request(b, LLMStage.SCOUT),
            owner=scout.owner,
            round_number=6,
            provider=adapter,
            count_usable=lambda _: 1,
        )
        capture = plan.quotes[4].work
        b.dispatch_service(
            capture,
            concrete=lambda: capture.bound,
            send=lambda _: ServiceResult(state="completed", cost_usd=D("0.003")),
        )
        progress = snapshot(b).progress()
        rows = {x.resource: x for x in progress.balances}
        assert rows["provider/openalex/usd"].spent == D("0.001")
        assert rows["acquisition/fixture/usd"].spent == D("0.003")
        assert rows["model/usd"].spent == usage().cost_usd * 3
        assert rows["model/calls"].held == 2
        assert "result_json" not in progress.model_dump_json()
        assert "request_sha256" not in progress.model_dump_json()


def test_240_survivors_stop_at_affordable_prefix(tmp_path: Path) -> None:
    with owner(tmp_path / "large.db") as b:
        ordered = tuple(pair(b) for _ in range(240))
        selector = work(b, LLMStage.SOURCE_SELECTION)
        start = perf_counter()
        choice = protect_v3_source_queue(b, plan_id=uuid4(), ordered=ordered, selector=selector)
        print("240-source decision seconds", perf_counter() - start)
        assert choice.hold
        assert tuple(q.work for q in choice.hold.quotes) == (
            selector,
            *(w for pair_ in ordered[:9] for w in pair_),
        )
        assert snapshot(b).balance("model/usd").held == D("0.195782")


def test_interrupted_capture_restart_retains_exposure_and_does_not_redispatch(
    tmp_path: Path,
) -> None:
    path = tmp_path / "capture-interrupted.db"
    with owner(path) as b:
        rid = b.run.run_id
        history, _, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        capture = service("capture").model_copy(update={"owner": history.actions[0].action_id})
        assert b.choose((Plan(priority="capture", steps=(capture,)),), plan_id=uuid4()).hold
        started = b._reserve(capture, None, uuid4())
        assert snapshot(b).balance("acquisition/fixture/usd").committed == D("0.004")
    with owner(path, run_id=rid) as resumed:
        saved = snapshot(resumed)
        finish = next(f for f in saved.finishes if f.physical_id == started.physical_id)
        assert finish.state == "unknown"
        assert saved.balance("acquisition/fixture/usd").committed == D("0.004")
        assert not saved.blocking_unresolved
        with pytest.raises(ValueError, match="already started"):
            resumed._reserve(capture, None, uuid4())
        other = service("capture")
        assert resumed.choose((Plan(priority="capture", steps=(other,)),), plan_id=uuid4()).hold
        over = service("capture")
        assert not resumed.choose((Plan(priority="capture", steps=(over,)),), plan_id=uuid4()).hold
