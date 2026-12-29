"""Safe, durable diagnostics for unexpected V3 execution failures."""

from researchassistant.contracts.v3_transition import Stopping
from researchassistant.providers.v3_admission import AdmissionDenied, RunBudget
from researchassistant.storage import v3_transactions as journal


class V3ExecutionError(RuntimeError):
    """An execution failure whose message contains only safe diagnostic metadata."""


def failure_detail(exc: Exception) -> str:
    """Include the deepest application call site, excluding messages and input data."""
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
    return f"Internal V3 execution failure ({kind} at {site})"


def record_failure(budget: RunBudget, exc: Exception) -> str:
    """Record the stop without releasing holds or resolving uncertain requests."""
    detail = failure_detail(exc)
    with journal.budget_transaction(budget.path, budget.run) as (conn, replay):
        if "Stopping" not in replay.events:
            unknown = bool(replay.budget.unknown or replay.budget.inflight) or (
                isinstance(exc, AdmissionDenied)
                and exc.reason.reason == "unknown_outcome"
            )
            journal.publish(
                conn,
                replay,
                Stopping(
                    run=budget.run.ref,
                    reason="unknown" if unknown else "invalid",
                    detail=detail,
                ),
                budget.clock(),
            )
    return detail
