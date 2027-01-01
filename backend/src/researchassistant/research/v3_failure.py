"""Safe, durable diagnostics for unexpected V3 execution failures."""

from researchassistant.contracts.v3_transition import Stopping
from researchassistant.providers.llm import V2CancellationRequested
from researchassistant.providers.v3_admission import AdmissionDenied, RunBudget
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.sqlite_policy import DatabaseBusyError


class V3ExecutionError(RuntimeError):
    """An execution failure whose message contains only safe diagnostic metadata."""


def failure_detail(exc: Exception) -> str:
    """Describe the failure chain without exception messages or input data."""
    details: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(details) < 4:
        seen.add(id(current))
        details.append(_exception_site(current))
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return f"Internal V3 execution failure ({' while handling '.join(details)})"


def _exception_site(exc: BaseException) -> str:
    site = "unknown"
    trace = exc.__traceback__
    while trace:
        frame = trace.tb_frame
        module = frame.f_globals.get("__name__", "")
        if isinstance(module, str) and module.startswith("researchassistant."):
            name = module.rsplit(".", 1)[-1]
            function = frame.f_code.co_name
            if name.isidentifier() and function.isidentifier():
                site = f"{name}.{function}:{trace.tb_lineno}"
        trace = trace.tb_next
    kind = type(exc).__name__
    if not kind.isidentifier():
        kind = "Exception"
    return f"{kind} at {site}"


def record_failure(budget: RunBudget, exc: Exception) -> str:
    """Record the stop without releasing holds or resolving uncertain requests."""
    return record_failure_state(budget, exc)[0]


def record_failure_state(budget: RunBudget, exc: Exception) -> tuple[str, bool]:
    """Distinguish a busy cancellation cleanup from the failure it interrupted."""
    detail = failure_detail(exc)
    current: BaseException | None = exc
    seen: set[int] = set()
    while isinstance(current, DatabaseBusyError) and id(current) not in seen:
        seen.add(id(current))
        current = None if current.__suppress_context__ else current.__context__
    cancellation_cleanup = isinstance(exc, DatabaseBusyError) and isinstance(
        current, V2CancellationRequested
    )
    with journal.budget_transaction(budget.path, budget.run) as (conn, replay):
        unknown = bool(replay.budget.blocking_unknown or replay.budget.inflight) or (
            isinstance(exc, AdmissionDenied) and exc.reason.reason == "unknown_outcome"
        )
        stop = replay.events.get("Stopping")
        if stop is None:
            stop = Stopping(
                run=budget.run.ref,
                reason=(
                    "unknown" if unknown else "cancelled" if cancellation_cleanup else "invalid"
                ),
                detail=detail,
            )
            journal.publish(
                conn,
                replay,
                stop,
                budget.clock(),
            )
        cancelled = (
            cancellation_cleanup
            and not unknown
            and isinstance(stop, Stopping)
            and stop.reason == "cancelled"
        )
    return detail, cancelled
