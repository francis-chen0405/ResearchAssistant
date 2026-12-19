"""Single physical model attempt through the run's shared accounting owner."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from researchassistant.contracts.v3_evidence import Attempt, Outcome
from researchassistant.providers.llm import LLMProvider, LLMRequest, V2CancellationRequested
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import BudgetFinish
from researchassistant.storage.v3_transactions import read_checkpoint


def dispatch_attempt(
    budget: RunBudget,
    request: LLMRequest,
    attempt: Attempt,
    round_number: int,
    provider: LLMProvider,
    assess: Callable[[BaseModel], Outcome],
    *,
    reserved: Callable[[], None] | None = None,
    index: int = 0,
    size: int = 1,
) -> BudgetFinish:
    """Dispatch once, or return its saved settlement without repeating transport.

    The caller supplies an outer response model which retains raw children, and
    assesses each child independently. An unsettled intent is never retried.
    """
    if attempt.source.run != budget.run.ref or request.source_id != attempt.source.source_id:
        raise ValueError("attempt does not belong to request and run")

    def saved() -> BudgetFinish | None:
        checkpoint = read_checkpoint(budget.path, budget.run.run_id)
        prior = next(
            (a for a in checkpoint.attempts if a.key == attempt.key and a.source == attempt.source),
            None,
        )
        if prior is not None:
            start = next(
                (s for s in checkpoint.budget.starts if s.physical_id == prior.physical_id), None
            )
            current = budget.model_work(
                request,
                owner=attempt.source.source_id,
                round_number=round_number,
                index=index,
                size=size,
                number=attempt.number,
            )
            if not start or start.quote.work != current:
                raise ValueError("saved attempt request changed")
        if prior is not None and prior != attempt:
            raise ValueError("attempt identity conflicts with saved intent")
        finish = next(
            (f for f in checkpoint.budget.finishes if f.physical_id == attempt.physical_id), None
        )
        if finish is not None and (finish.outcome is None or finish.outcome.attempt != attempt):
            raise ValueError("physical attempt identity conflicts with saved settlement")
        if prior is not None and finish is None:
            raise RuntimeError("attempt outcome is unknown; transport cannot be repeated")
        return finish

    prior_finish = saved()
    if prior_finish is not None:
        return prior_finish

    def checked(output: BaseModel) -> Outcome:
        outcome = assess(output)
        if outcome.attempt != attempt:
            raise ValueError("assessment returned a different attempt")
        return outcome

    try:
        budget.dispatch_model(
            request,
            owner=attempt.source.source_id,
            round_number=round_number,
            provider=provider,
            attempt=attempt,
            assess=checked,
            reserved=reserved,
            index=index,
            size=size,
            number=attempt.number,
        )
    except V2CancellationRequested:
        raise
    except Exception:
        # Provider failures are settled by RunBudget. Errors before a settlement
        # propagate, including a callback failure after an uncertain dispatch.
        finish = saved()
        if finish is None:
            raise
        return finish
    finish = saved()
    if finish is None:
        raise RuntimeError("model dispatch returned without a durable settlement")
    return finish
