"""Rolling V3 workers. The shared run owner remains the only dispatcher."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from queue import Empty, Full, Queue
from threading import Event
from types import TracebackType
from uuid import uuid5

from pydantic import BaseModel

from researchassistant.agents.v3_analysis import GroupTask, assess_group, prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_model_attempt import dispatch_attempt
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_evidence import (
    Extraction,
    Outcome,
    Settlement,
    Withheld,
)
from researchassistant.contracts.v3_findings import Issue
from researchassistant.evidence.report_identity import captured_body_key
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.run_scheduler import POLICY
from researchassistant.providers.v3_admission import AdmissionDenied, RunBudget
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint


def run_group(
    budget: RunBudget,
    task: GroupTask,
    provider: LLMProvider,
    reserved: Callable[[], None] | None = None,
) -> Settlement:
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    existing = next(
        (s for s in state.settlements if s.group == task.group),
        None,
    )
    if existing:
        schedule = next((s for s in state.schedules if task.group in s.groups), None)
        if not schedule or task.index >= len(schedule.groups):
            raise ValueError("unowned settled group")
        work = budget.model_work(
            task.request,
            owner=task.assignment.source.source_id,
            round_number=task.assignment.round_number,
            index=task.index,
            size=len(task.group.members),
        )
        if (
            schedule.groups[task.index] != task.group
            or schedule.work[task.index] != work
            or schedule.attempts[task.index] != task.attempt
        ):
            raise ValueError("changed settled group request")
        return existing
    reason = "invalid_output"
    partial: Settlement | None = None
    for number in (1, 2):
        current = (
            task
            if number == 1
            else replace(
                task,
                attempt=task.attempt.model_copy(
                    update={
                        "number": 2,
                        "physical_id": uuid5(
                            task.assignment.source.source_id, f"{task.group.group_id}/2"
                        ),
                    }
                ),
            )
        )

        def assess(
            output: BaseModel,
            current: GroupTask = current,
            number: int = number,
            partial: Settlement | None = partial,
        ) -> Outcome:
            outcome = assess_group(current, output)
            if number == 2 and partial and isinstance(outcome.result, Settlement):
                corrected = {item.finding_id: item for item in outcome.result.items}
                items = tuple(
                    corrected[item.finding_id]
                    if isinstance(item, Withheld) and item.reason == "invalid_assessment"
                    else item
                    for item in partial.items
                )
                settlement = partial.model_copy(update={"items": items})
                return outcome.model_copy(update={"result": settlement})
            return outcome

        while True:
            try:
                finish = dispatch_attempt(
                    budget,
                    current.request,
                    current.attempt,
                    current.assignment.round_number,
                    provider,
                    assess,
                    index=current.index,
                    size=len(current.group.members),
                    reserved=reserved,
                )
                break
            except AdmissionDenied as exc:
                if exc.reason.reason == "unknown_outcome":
                    raise
                if exc.reason.reason == "wait_for_settlement":
                    budget.scheduler.wait_for_change()
                    continue
                reason = f"budget_blocked/{exc.reason.resource}"
                break
        if reason.startswith("budget_blocked"):
            break
        if finish.state == "completed":
            return finish.outcome.result
        if finish.state == "unknown":
            raise RuntimeError("unresolved analysis")
        reason = finish.state
        if number == 1 and finish.outcome and finish.outcome.partial_settlement:
            partial = finish.outcome.partial_settlement
            state = journal.read_checkpoint(budget.path, budget.run.run_id)
            if current.attempt.physical_id not in state.budget.unmeasured:
                continue
        break
    if partial:
        journal.append(budget.path, budget.run, partial, budget.clock())
        return partial
    result = Settlement(
        group=task.group,
        items=tuple(
            Withheld(
                finding_id=fid,
                state="budget_blocked" if reason.startswith("budget_blocked") else "unavailable",
                reason=reason,
            )
            for fid in task.group.members
        ),
    )
    journal.append(budget.path, budget.run, result, budget.clock())
    return result


def _ordered_sources(
    budget: RunBudget, assignments: tuple[Assignment, ...], bodies: dict | None = None
) -> list[Assignment]:
    """Preserve existing owners. Do not spend on another exact same-direction body."""
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    owned = {a.source.source_id: a for a in state.assignments}
    attempted = {attempt.source.source_id for attempt in state.attempts}
    settled = {e.source.source_id: e for e in state.extractions}
    if bodies is None:
        bodies = {}
    sources = []
    for a in state.assignments:
        if a.source.source_id in attempted:
            body = captured_body_key(a.snapshot)
            if body:
                bodies.setdefault((a.direction, body), a.source.source_id)
    for a in assignments:
        sid = a.source.source_id
        if owned.get(sid) != a or not a.retrieval:
            raise ValueError("unowned source queue entry")
        if sid in state.completed_sources:
            continue
        body = captured_body_key(a.snapshot)
        first = bodies.setdefault((a.direction, body), sid) if body else sid
        if first != sid and sid not in attempted and sid not in settled:
            journal.append(
                budget.path,
                budget.run,
                Extraction(
                    source=a.source,
                    assignment_sha256=fingerprint(a),
                    candidates=(),
                    failure="rejected",
                    mirror_of=first,
                    issues=(Issue(index=0, reason="exact_body_mirror"),),
                ),
                budget.clock(),
            )
        else:
            sources.append(a)
    return sources


def analyze(
    budget: RunBudget,
    assignments: tuple[Assignment, ...],
    provider: Callable[[], LLMProvider],
    *,
    incoming: Queue[Assignment] | None = None,
    closed: Event | None = None,
    aborted: Event | None = None,
) -> Checkpoint:
    """Refill either stage on completion. Only the coordinator owns queues."""
    scheduler = budget.scheduler
    if len({a.source.source_id for a in assignments}) != len(assignments):
        raise ValueError("duplicate source in queue")
    scheduler.check_cancelled()
    bodies: dict = {}
    sources = _ordered_sources(budget, assignments, bodies)
    ready: list[tuple[GroupTask, Event | None]] = []
    extracting: dict[Future[Extraction], Assignment] = {}
    analyzing: dict[Future[Settlement], Event] = {}

    def group_worker(task: GroupTask, started: Event) -> Settlement:
        def notify() -> None:
            started.set()
            scheduler.notify()

        return run_group(budget, task, provider(), notify)

    def extract_worker(a: Assignment) -> Extraction:
        return extract(budget, a, provider())

    def wake(future: Future[object]) -> None:
        scheduler.notify()

    with (
        scheduler.stage_scope("extraction", "analysis"),
        ThreadPoolExecutor(max_workers=POLICY.extraction.maximum + POLICY.analysis.maximum) as pool,
    ):
        while (
            sources
            or ready
            or extracting
            or analyzing
            or (incoming is not None and (not incoming.empty() or not closed.is_set()))
        ):
            if aborted is not None and aborted.is_set():
                break
            scheduler.check_cancelled()
            if incoming is not None:
                while len(sources) < 10:
                    try:
                        assignment = incoming.get_nowait()
                    except Empty:
                        break
                    sources.extend(_ordered_sources(budget, (assignment,), bodies))
            for f in tuple(analyzing):
                if f.done():
                    f.result()
                    analyzing.pop(f).set()
            for future in tuple(extracting):
                if future.done():
                    a = extracting.pop(future)
                    groups = prepare_groups(budget, a, future.result())
                    ready.extend((g, None) for g in groups)
            limit = scheduler.update_stage("analysis", ready=len(ready), running=len(analyzing))
            while len(analyzing) < limit:
                position = next(
                    (i for i, (_, gate) in enumerate(ready) if gate is None or gate.is_set()),
                    None,
                )
                if position is None:
                    break
                task, _ = ready.pop(position)
                started = Event()
                if task.index == 0:
                    for i, (other, _) in enumerate(ready):
                        if other.group.source == task.group.source:
                            ready[i] = (other, started)
                pending = pool.submit(group_worker, task, started)
                analyzing[pending] = started
                pending.add_done_callback(wake)
            limit = scheduler.update_stage(
                "extraction",
                ready=len(sources),
                running=len(extracting),
                downstream=len(ready) + len(analyzing),
            )
            while sources and len(extracting) < limit and len(ready) < 10:
                a = sources.pop(0)
                future = pool.submit(extract_worker, a)
                extracting[future] = a
                future.add_done_callback(wake)
            if (
                extracting
                or analyzing
                or (incoming is not None and not closed.is_set() and incoming.empty())
            ):
                scheduler.wait_for_change()
    return journal.read_checkpoint(budget.path, budget.run.run_id)


class RollingAnalysis:
    """One analysis dispatcher, fed as captures become durable."""

    def __init__(self, budget: RunBudget, provider: Callable[[], LLMProvider]) -> None:
        self.budget = budget
        self.provider = provider
        self.incoming: Queue[Assignment] = Queue(maxsize=10)
        self.closed = Event()
        self.aborted = Event()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future: Future[Checkpoint] | None = None

    def __enter__(self) -> "RollingAnalysis":
        self.future = self.pool.submit(
            analyze,
            self.budget,
            (),
            self.provider,
            incoming=self.incoming,
            closed=self.closed,
            aborted=self.aborted,
        )
        return self

    def submit(self, assignment: Assignment) -> None:
        assert self.future is not None
        while True:
            self.budget.scheduler.check_cancelled()
            if self.future.done():
                self.future.result()
                raise RuntimeError("analysis dispatcher stopped")
            try:
                self.incoming.put(assignment, timeout=0.1)
                self.budget.scheduler.notify()
                return
            except Full:
                continue

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self.aborted.set()
        self.closed.set()
        self.budget.scheduler.notify()
        try:
            assert self.future is not None
            if exc_type is None:
                self.future.result()
            else:
                self.future.exception()
        finally:
            self.pool.shutdown(wait=True)
