"""Disposable V3 journal workloads for offline measurements."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from time import perf_counter_ns
from typing import Any

from test_v3_budget import followup, owner, snapshot
from test_v3_handoffs import NOW
from test_v3_restart import prepare

from researchassistant.api.application_services.live_sources import read_live_sources
from researchassistant.api.live_service import LiveResearchController
from researchassistant.contracts.v3_actions import Gap
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_run import V3Run
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import BudgetRelease
from researchassistant.storage import v3_transactions as journal


def make_active(path: Path, depth: int) -> V3Run:
    """Create a real journal with synthetic distinct gaps after an owned extraction."""
    if depth < 6:
        raise ValueError("depth must be at least six")
    identity, _, _ = prepare(path)
    # Setup is outside measurements. Each event is validated and persisted by the
    # same publisher used by ordinary writes, in one transaction for faster setup.
    with journal._write(path) as conn:
        replay = journal._restore(conn, identity)
        template = replay.history.gaps[0]
        while replay.revision < depth:
            gap = Gap(
                run=identity.ref,
                direction=template.direction,
                dimension=template.dimension,
                unsupported_component=f"synthetic benchmark gap {replay.revision}",
            )
            journal.publish(conn, replay, gap, NOW)
    assert journal.read_checkpoint(path, identity.run_id).live.revision == depth
    return identity


def budget_cycle(path: Path) -> dict[str, str]:
    """Exercise real budget admission, physical start, settlement and release."""
    with owner(path) as budget:
        return exercise_budget(budget)


def exercise_budget(budget: RunBudget) -> dict[str, str]:
    decision = followup(budget, extra=False)
    assert decision.hold is not None
    page = decision.hold.quotes[0].work
    budget.dispatch_service(
        page,
        concrete=lambda: page.bound,
        send=lambda _: ServiceResult(
            state="completed", cost_usd=Decimal("0.0005"), usable_results=0
        ),
    )
    state = snapshot(budget)
    assert state.finishes
    budget.release(
        BudgetRelease(
            run=budget.run.ref,
            plan_id=decision.hold.plan_id,
            keys=tuple(q.work.key for q in decision.hold.quotes[1:]),
            reason="empty_page",
            evidence_sha256=fingerprint(state.finishes[0]),
        )
    )
    final = snapshot(budget)
    assert not final.holds
    return {"spent": str(final.balance("provider/openalex/usd").spent)}


def poll_concurrently(path: Path, identity: V3Run, workers: int, visible: bool) -> dict[str, Any]:
    """Run bounded real readers concurrently, including optional visible polling."""
    if workers not in (1, 3, 6, 10):
        raise ValueError("unsupported worker count")
    controller = LiveResearchController(environment={})
    first = read_live_sources(str(path), identity.run_id, scope="all", limit=25)
    assert first is not None

    def read(_: int) -> int:
        return journal.read_checkpoint(path, identity.run_id).live.revision

    def poll(_: int) -> int:
        status = controller.snapshot(path, identity.run_id)
        page = read_live_sources(
            str(path), identity.run_id, scope="all", limit=25, known=first.revision
        )
        assert status.v3_metrics is not None and page is not None and page.unchanged
        return page.total

    start = perf_counter_ns()
    try:
        with ThreadPoolExecutor(max_workers=workers + int(visible)) as pool:
            polling = pool.submit(poll, 0) if visible else None
            revisions = list(pool.map(read, range(workers)))
            if polling is not None:
                polling.result(timeout=60)
        assert len(set(revisions)) == 1
        return {"revision": revisions[0], "elapsed_ms": (perf_counter_ns() - start) / 1e6}
    finally:
        controller.shutdown(timeout=10)


def write_concurrently(path: Path, identity: V3Run, workers: int, visible: bool) -> dict[str, Any]:
    """Append one owned synthetic gap per worker while optionally polling status."""
    if workers not in (1, 3, 6, 10):
        raise ValueError("unsupported worker count")
    from threading import Event

    done = Event()
    controller = LiveResearchController(environment={})
    initial = journal.read_checkpoint(path, identity.run_id)
    template = initial.history.gaps[0]
    revision = initial.live.revision

    def write(index: int) -> bool:
        event = Gap(
            run=identity.ref,
            direction=template.direction,
            dimension=template.dimension,
            unsupported_component=f"concurrent benchmark gap {revision} {index}",
        )
        return journal.append(path, identity, event, NOW).inserted

    def poll() -> int:
        count = 0
        while True:
            controller.snapshot(path, identity.run_id)
            read_live_sources(str(path), identity.run_id, scope="all", limit=25)
            count += 1
            if done.wait(0.01):
                return count

    start = perf_counter_ns()
    try:
        with ThreadPoolExecutor(max_workers=workers + int(visible)) as pool:
            polling = pool.submit(poll) if visible else None
            try:
                inserted = list(pool.map(write, range(workers)))
            finally:
                done.set()
            polls = polling.result(timeout=60) if polling else 0
        final = journal.read_checkpoint(path, identity.run_id)
        assert all(inserted) and final.live.revision == revision + workers
        return {
            "revision": final.live.revision,
            "polls": polls,
            "elapsed_ms": (perf_counter_ns() - start) / 1e6,
        }
    finally:
        controller.shutdown(timeout=10)
