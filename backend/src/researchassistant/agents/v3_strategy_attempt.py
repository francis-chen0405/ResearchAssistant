"""Durable transport for Director and Search Agent decisions."""

from collections.abc import Callable
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from researchassistant.providers.llm import LLMProvider, LLMRequest, V2CancellationRequested
from researchassistant.providers.v3_admission import AdmissionDenied, ReplayFailure, RunBudget


class StrategyFailure(RuntimeError):
    def __init__(self, reason: Literal["unknown", "failure", "budget", "invalid"]) -> None:
        self.reason = reason
        super().__init__(reason)


def strategy_attempt(
    budget: RunBudget,
    request: LLMRequest,
    provider: LLMProvider,
    *,
    owner: UUID,
    round_number: int,
    pre_dispatch: Callable[[], None],
) -> BaseModel:
    try:
        saved = budget.replay_model(request, owner=owner, round_number=round_number)
    except ReplayFailure as exc:
        raise StrategyFailure(exc.reason) from exc
    if saved is not None:
        return saved
    checking = False

    def check() -> None:
        nonlocal checking
        checking = True
        pre_dispatch()
        checking = False

    try:
        return budget.dispatch_model(
            request,
            owner=owner,
            round_number=round_number,
            provider=provider,
            pre_dispatch=check,
            validate_output=lambda output: request.requested_output_type.model_validate(
                output.model_dump()
            ),
        )
    except V2CancellationRequested:
        raise
    except Exception as exc:
        if checking:
            raise
        if isinstance(exc, AdmissionDenied):
            raise StrategyFailure("budget") from exc
        try:
            budget.replay_model(request, owner=owner, round_number=round_number)
        except ReplayFailure as saved_error:
            raise StrategyFailure(saved_error.reason) from exc
        raise StrategyFailure("failure") from exc
