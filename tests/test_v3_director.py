from datetime import timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from test_v3_budget import Adapter, owner, usage
from test_v3_handoffs import NOW

from researchassistant.agents.v3_director import Director, trigger
from researchassistant.contracts.model_contracts import ModelUsageMetadata
from researchassistant.contracts.research_coverage import V2ClaimCoverageDimension
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_actions import Gap
from researchassistant.contracts.v3_director import (
    DirectorDecision,
    Invocation,
    Objective,
    Opportunities,
    ReviewIntent,
)
from researchassistant.providers.llm import LLMRequest
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.storage.v3_transactions import append


def gap(b: RunBudget) -> Gap:
    g = Gap(
        run=b.run.ref,
        direction=ResearchDirection.SUPPORT,
        dimension=V2ClaimCoverageDimension.EFFECT_OR_ASSOCIATION,
        unsupported_component="A measured comparison",
    )
    append(b.path, b.run, g, NOW)
    return g


def decision(g: Gap) -> DirectorDecision:
    return DirectorDecision(
        sufficient=True,
        priorities=(
            Objective(
                gap_id=g.gap_id, importance=5, missing="comparison", requirement="Matched controls"
            ),
        ),
        strategy="Find a stronger comparison",
        intent="targeted",
        stop_reason=None,
        override_id=None,
        justification=None,
        extension=None,
    )


class Slow(Adapter):
    def __init__(self, b: RunBudget, g: Gap) -> None:
        super().__init__(b)
        self.g = g
        self.enter = Event()
        self.resume = Event()

    def generate(self, r: LLMRequest) -> DirectorDecision:
        self.sends += 1
        self.enter.set()
        assert self.resume.wait(10)
        return decision(self.g)


@pytest.mark.parametrize("change", ["closed", "disabled", "budget", "unchanged"])
def test_single_flight_and_recheck(tmp_path: Path, change: str) -> None:
    path = tmp_path / "one.db"
    with owner(path) as b:
        g = gap(b)
        current = Opportunities(round_number=1, promising=2, started=True, productive=True)
        adapter = Slow(b, g)
        d = Director(b, adapter, lambda _: current)
        job = d.update()
        assert job and adapter.enter.wait(4)
        for _ in range(20):
            assert d.update() is job
        assert d.pending
        if change == "closed":
            current = current.model_copy(update={"closed": (g.gap_id,)})
        if change == "disabled":
            current = current.model_copy(update={"productive": False})
        if change == "budget":
            current = current.model_copy(update={"affordable": False})
        adapter.resume.set()
        result = job.result(5)
        assert bool(result.authorization) == (change == "unchanged")
        assert d.update() is None
        assert adapter.sends == 1
        cp = d.checkpoint()
        intent, invocation, _ = cp.reviews
        assert isinstance(intent, ReviewIntent) and isinstance(invocation, Invocation)
        print("review", intent.input_bound, invocation.queue_seconds, result.elapsed_seconds)
        ids = tuple(uuid4() for _ in range(13))
        routine = current.model_copy(
            update={"promising": 4, "productive": True, "affordable": True}
        )
        assert trigger(NOW, routine, ids[:4], "a", None, None, False) is None
        assert trigger(NOW, routine, ids[:5], "a", None, None, False) == "five"
        assert (
            trigger(NOW, routine.model_copy(update={"ambiguous": True}), (), "a", None, None, False)
            == "ambiguity"
        )
        assert (
            trigger(NOW, current.model_copy(update={"started": False}), (), "a", None, None, False)
            is None
        )
        prior = intent.model_copy(update={"sources": ids[:5]})
        for seconds, material, expected in [
            (19, "b", None),
            (20, intent.material, None),
            (20, "b", "eight_material"),
        ]:
            assert (
                trigger(NOW + timedelta(seconds=seconds), routine, ids, material, prior, NOW, True)
                == expected
            )
        d.close()
    with owner(path, run_id=b.run.run_id) as resumed:
        d = Director(resumed, adapter, lambda _: current)
        assert d.update() is None
        assert adapter.sends == 1
        d.close()


def test_twenty_settlements_coalesce_and_restart_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.agents import v3_director as module
    from researchassistant.contracts.v3_common import digest

    ids = [uuid4() for _ in range(5)]
    monkeypatch.setattr(module, "assessed_sources", lambda _: tuple(ids))
    monkeypatch.setattr(module, "material_key", lambda _: digest(str(len(ids))))
    current = Opportunities(round_number=1, started=True, productive=True, promising=6)
    path = tmp_path / "clock.db"
    with owner(path) as b:
        adapter = Slow(b, gap(b))
        d = Director(b, adapter, lambda _: current)
        job = d.update()
        assert job and adapter.enter.wait(5)
        for _ in range(20):
            ids.append(uuid4())
            assert d.update() is job
        adapter.resume.set()
        assert job.result().authorization
        d.close()
    with owner(path, run_id=b.run.run_id) as resumed:
        adapter.b = resumed
        d = Director(resumed, adapter, lambda _: current)
        resumed.clock = lambda: NOW + timedelta(seconds=19)
        assert d.update() is None
        resumed.clock = lambda: NOW + timedelta(seconds=20)
        assert d.update().result().authorization
        assert d.update() is None and adapter.sends == 2
        assert [
            e.briefing.reason for e in d.checkpoint().reviews if isinstance(e, ReviewIntent)
        ] == ["five", "eight_material"]
        d.close()


def test_cancel_waiting_for_ten_slots(tmp_path: Path) -> None:
    from contextlib import ExitStack

    with owner(tmp_path / "wait.db") as b, ExitStack() as stack:
        adapter = Slow(b, gap(b))
        for i in range(10):
            stack.enter_context(b.scheduler.model_slot("analyst", str(i)))
        d = Director(
            b,
            adapter,
            lambda _: Opportunities(round_number=1, started=True, productive=True, promising=1),
        )
        job = d.update()
        with b.scheduler.condition:
            assert b.scheduler.condition.wait_for(
                lambda: b.scheduler.model_waiting("research_director") == 1, timeout=5
            )
        b.scheduler.stop_admission()
        assert job.result(5).rejected == "cancelled"
        assert not d.checkpoint().budget.starts
        assert not adapter.sends
        d.close()


@pytest.mark.parametrize("boundary", ["queued", "outcome", "unknown"])
def test_director_restart_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    from researchassistant.contracts.v3_common import IncompatibleRun
    from researchassistant.contracts.v3_director import ReviewResult
    from researchassistant.providers.v3_budget import BudgetFinish
    from researchassistant.storage.v3_checkpoint import ReviewEvent

    path = tmp_path / "break.db"
    current = Opportunities(round_number=1, started=True, productive=True, promising=1)
    with owner(path) as b:
        adapter = Slow(b, gap(b))
        adapter.resume.set()
        d = Director(b, adapter, lambda _: current)
        original = d.save

        def save(e: ReviewEvent) -> None:
            if isinstance(e, ReviewResult) and boundary == "outcome":
                raise KeyboardInterrupt
            original(e)
            if isinstance(e, ReviewIntent) and boundary == "queued":
                raise KeyboardInterrupt

        def cut(f: BudgetFinish) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(d, "save", save)
        if boundary == "unknown":
            monkeypatch.setattr(b, "reconcile", cut)
        with pytest.raises(KeyboardInterrupt):
            d.update().result()
        d.worker.shutdown()
    if boundary == "unknown":
        with pytest.raises(IncompatibleRun), owner(path, run_id=b.run.run_id):
            pytest.fail("unknown response cannot be resent")
        assert adapter.sends == 1
        return
    with owner(path, run_id=b.run.run_id) as resumed:
        adapter.b = resumed
        d = Director(resumed, adapter, lambda _: current)
        assert d.update().result().authorization
        assert adapter.sends == 1
        d.close()


def test_director_waits_for_scout_reservations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from decimal import Decimal

    with owner(tmp_path / "pending.db") as b:
        adapter = Slow(b, gap(b))
        adapter.resume.set()
        current = Opportunities(
            round_number=1, promising=0, started=True, productive=True, pending=("action/page",)
        )
        d = Director(b, adapter, lambda _: current)
        cp = d.checkpoint()
        balances = tuple(
            row.model_copy(
                update=dict(
                    limit=Decimal(1000000),
                    spent=Decimal(7661),
                    held=Decimal(978294),
                    remaining=Decimal(14045),
                )
            )
            if row.resource == "model/tokens"
            else row
            for row in cp.budget.balances
        )
        reserved = cp.model_copy(
            update={"budget": cp.budget.model_copy(update={"balances": balances})}
        )
        try:
            with monkeypatch.context() as m:
                m.setattr(d, "checkpoint", lambda: reserved)
                assert d.update() is None
            assert not d.checkpoint().reviews and not adapter.sends
            current = current.model_copy(update={"pending": (), "transition": True})
            assert d.update().result(5).authorization
            assert adapter.sends == 1
        finally:
            d.close()


@pytest.mark.parametrize("mode", ["repair", "twice", "unmeasured", "unknown", "schema"])
def test_director_repairs_only_measured_invalid_output(tmp_path: Path, mode: str) -> None:
    from researchassistant.contracts.v3_common import digest
    from researchassistant.providers.mimo import MimoFailureCode, MimoProviderError

    with owner(tmp_path / "repair.db") as b:
        g = gap(b)

        class Repair(Adapter):
            def generate(self, r: LLMRequest) -> DirectorDecision:
                self.sends += 1
                if mode == "unknown":
                    raise RuntimeError("connection lost")
                if mode == "schema" and self.sends == 1:
                    raise MimoProviderError(MimoFailureCode.SCHEMA, "invalid", retryable=True)
                result = decision(g)
                if (self.sends == 1 and mode != "schema") or mode == "twice":
                    bad = result.priorities[0].model_copy(update={"gap_id": digest("foreign")})
                    return result.model_copy(update={"priorities": (bad,)})
                return result

            def failure_usage_for(self) -> ModelUsageMetadata | None:
                return usage() if mode == "schema" else None

        adapter = Repair(b, missing=mode == "unmeasured")
        d = Director(
            b,
            adapter,
            lambda _: Opportunities(round_number=1, promising=1, started=True, productive=True),
        )
        try:
            result = d.update().result(5)
            assert adapter.sends == (2 if mode in {"repair", "twice", "schema"} else 1)
            assert bool(result.authorization) == (mode in {"repair", "schema"})
            assert (
                result.rejected
                == {
                    "repair": None,
                    "twice": "invalid",
                    "unmeasured": "invalid",
                    "unknown": "unknown",
                    "schema": None,
                }[mode]
            )
            state = d.checkpoint().budget
            assert [s.quote.work.number for s in state.starts] == (
                [1, 2] if mode in {"repair", "twice", "schema"} else [1]
            )
            assert state.finishes[0].validation_code == (
                "schema_validation_failure"
                if mode == "schema"
                else None
                if mode == "unknown"
                else "semantic_validation"
            )
        finally:
            d.close()


def test_director_replays_measured_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from researchassistant.contracts.v3_common import digest
    from researchassistant.contracts.v3_director import ReviewResult

    path = tmp_path / "repair-replay.db"
    current = Opportunities(round_number=1, promising=1, started=True, productive=True)
    with owner(path) as b:
        g = gap(b)

        class Repair(Adapter):
            def generate(self, r: LLMRequest) -> DirectorDecision:
                self.sends += 1
                result = decision(g)
                if self.sends == 1:
                    bad = result.priorities[0].model_copy(update={"gap_id": digest("foreign")})
                    return result.model_copy(update={"priorities": (bad,)})
                return result

        adapter = Repair(b)
        d = Director(b, adapter, lambda _: current)
        original = d.save

        def interrupt(e: object) -> None:
            if isinstance(e, ReviewResult):
                raise KeyboardInterrupt
            original(e)

        monkeypatch.setattr(d, "save", interrupt)
        with pytest.raises(KeyboardInterrupt):
            d.update().result(5)
        d.worker.shutdown()
        assert adapter.sends == 2
    with owner(path, run_id=b.run.run_id) as resumed:
        d = Director(resumed, adapter, lambda _: current)
        try:
            assert d.update().result(5).authorization
            assert adapter.sends == 2
        finally:
            d.close()


def test_initial_planner_repairs_wrong_lane_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.agents import v3_search
    from researchassistant.agents.v3_search import initial
    from researchassistant.contracts.model_contracts import DiscoveryProvider
    from researchassistant.contracts.query_planning import (
        V2InitialPlannerConceptsOutput,
        V2QueryConceptGroup,
        V2QueryConcepts,
    )
    from researchassistant.storage.v3_transactions import read_checkpoint

    original_mode = v3_search.mode
    monkeypatch.setattr(
        v3_search,
        "mode",
        lambda b, p: "provider_default" if p == DiscoveryProvider.EXA else original_mode(b, p),
    )
    with owner(tmp_path / "planner-repair.db") as b:

        class Planner(Adapter):
            def generate(self, request: LLMRequest) -> V2InitialPlannerConceptsOutput:
                self.sends += 1
                lanes = request.input_artifact.search_lanes
                assert len(lanes) > 1
                if self.sends == 1:
                    lanes = lanes[:1]
                return V2InitialPlannerConceptsOutput(
                    scope_interpretations=(
                        {
                            "description": "Direct evidence for the exact claim",
                            "impact": "An adjacent topic alone is insufficient",
                        },
                    ),
                    queries=tuple(
                        V2QueryConcepts(
                            purpose="broad",
                            required_concepts=(V2QueryConceptGroup(concept=lane.strategy),),
                        )
                        for lane in lanes
                    ),
                )

        adapter = Planner(b)
        assert initial(b, adapter, read_checkpoint(b.path, b.run.run_id))
        assert adapter.sends == 2
        state = read_checkpoint(b.path, b.run.run_id).budget
        assert state.finishes[0].validation_code == "semantic_validation"


def test_director_retries_extension_without_linked_candidate(tmp_path: Path) -> None:
    from researchassistant.contracts.v3_priority import PriorityAction, PrioritySignals

    with owner(tmp_path / "extension.db") as b:
        g = gap(b)
        option = PriorityAction(action_id="ordinary", signals=PrioritySignals())

        class RepairExtension(Adapter):
            def generate(self, r: LLMRequest) -> DirectorDecision:
                self.sends += 1
                result = decision(g)
                if self.sends == 1:
                    return result.model_copy(
                        update={
                            "override_id": option.action_id,
                            "justification": "Inspect the selected source",
                            "extension": "citation",
                        }
                    )
                return result

        adapter = RepairExtension(b)
        d = Director(
            b,
            adapter,
            lambda _: Opportunities(
                round_number=1, promising=1, started=True, productive=True, options=(option,)
            ),
        )
        try:
            result = d.update().result(5)
            assert result.authorization
            assert adapter.sends == 2
            assert d.checkpoint().budget.finishes[0].validation_code == "semantic_validation"
        finally:
            d.close()
