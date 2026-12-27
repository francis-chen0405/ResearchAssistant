"""Durable transport for Director and Search Agent decisions."""

from collections.abc import Callable
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.providers.llm import (
    LLMProvider,
    LLMRequest,
    V2CancellationRequested,
)
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    ReplayFailure,
    RunBudget,
)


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
    validate_output: Callable[[BaseModel], BaseModel] | None = None,
) -> BaseModel:
    def validate(output: BaseModel) -> BaseModel:
        value = request.requested_output_type.model_validate(output.model_dump())
        return validate_output(value) if validate_output else value

    # Use the journal's measurement decision on both fresh and resumed calls.
    # Each attempt requires separate admission with an identical request hash.
    for number in (1, 2):
        try:
            saved = budget.replay_model(
                request, owner=owner, round_number=round_number, number=number
            )
        except ReplayFailure as exc:
            if number == 1 and exc.measured_invalid:
                continue
            raise StrategyFailure(exc.reason) from exc
        if saved is not None:
            try:
                return validate(saved)
            except IncompatibleRun:
                raise
            except ValueError as exc:
                raise StrategyFailure("invalid") from exc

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
                number=number,
                provider=provider,
                pre_dispatch=check,
                validate_output=validate,
            )
        except (V2CancellationRequested, IncompatibleRun):
            raise
        except Exception as exc:
            if checking:
                raise
            if isinstance(exc, AdmissionDenied):
                if exc.reason.reason == "unknown_outcome":
                    raise StrategyFailure("unknown") from exc
                raise StrategyFailure("budget") from exc
            try:
                budget.replay_model(request, owner=owner, round_number=round_number, number=number)
            except ReplayFailure as saved_error:
                if number == 1 and saved_error.measured_invalid:
                    continue
                raise StrategyFailure(saved_error.reason) from exc
            # No durable provider failure was recorded. Preserve the original
            # error so journal and authority failures remain visible.
            raise
    raise StrategyFailure("invalid")
