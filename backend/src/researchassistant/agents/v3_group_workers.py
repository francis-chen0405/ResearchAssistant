"""Rolling V3 workers. The shared run owner remains the only dispatcher."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from researchassistant.agents.v3_analysis import GroupTask, assess_group, prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_model_attempt import dispatch_attempt
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_evidence import Extraction, Settlement, Withheld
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
    reason = "invalid_output"
    while True:
        try:
            finish = dispatch_attempt(
                budget,
                task.request,
                task.attempt,
                task.assignment.round_number,
                provider,
                lambda output: assess_group(task, output),
                index=task.index,
                size=len(task.group.members),
                reserved=reserved,
            )
        except AdmissionDenied as exc:
            if exc.reason.reason == "unknown_outcome":
                raise
            if exc.reason.reason == "wait_for_settlement":
                budget.scheduler.wait_for_change()
                continue
            reason = f"budget_blocked/{exc.reason.resource}"
            break
        if finish.state == "completed":
            return finish.outcome.result
        if finish.state == "unknown":
            raise RuntimeError("unresolved analysis")
        reason = finish.state
        break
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


def _ordered_sources(budget: RunBudget, assignments: tuple[Assignment, ...]) -> list[Assignment]:
    """Preserve existing owners. Do not spend on another exact same-direction body."""
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    owned = {a.source.source_id: a for a in state.assignments}
    attempted = {attempt.source.source_id for attempt in state.attempts}
    settled = {e.source.source_id: e for e in state.extractions}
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
    budget: RunBudget, assignments: tuple[Assignment, ...], provider: Callable[[], LLMProvider]
) -> Checkpoint:
    """Refill either stage on completion. Only the coordinator owns queues."""
    scheduler = budget.scheduler
    if len({a.source.source_id for a in assignments}) != len(assignments):
        raise ValueError("duplicate source in queue")
    scheduler.check_cancelled()
    sources = _ordered_sources(budget, assignments)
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
        while sources or ready or extracting or analyzing:
            scheduler.check_cancelled()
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
                    (i for i, (_, gate) in enumerate(ready) if gate is None or gate.is_set()), None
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
            if extracting or analyzing:
                scheduler.wait_for_change()
    return journal.read_checkpoint(budget.path, budget.run.run_id)
