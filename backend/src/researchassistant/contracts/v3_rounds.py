"""Fresh-family round summaries and run-wide limit validation.

Counts are incremental, including only newly counted survivors and physical
provider calls in each round. The selection input limit applies to each input,
not to the sum of inputs. This contract does not authorize execution.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from researchassistant.contracts.v3_common import Round, V3Model

Count = Annotated[int, Field(strict=True, ge=0)]


class V3RoundLimits(V3Model):
    """Configured limits can be tighter than the product ceilings."""

    raw_per_round: int = Field(default=300, strict=True, ge=1, le=300)
    raw_per_run: int = Field(default=1000, strict=True, ge=1, le=1000)
    survivors_per_run: int = Field(default=240, strict=True, ge=1, le=240)
    selection_input_tokens: int = Field(default=24000, strict=True, ge=1, le=24000)
    physical_calls_per_run: int = Field(default=160, strict=True, ge=1, le=160)
    model_tokens_per_run: int = Field(default=1_000_000, strict=True, ge=1, le=1_000_000)


class V3RoundSummary(V3Model):
    round_number: Round
    raw_results: Count
    new_survivors: Count
    selection_input_tokens: Count
    physical_calls: Count
    model_tokens: Count


class V3RunRoundSummary(V3Model):
    """Validate incremental round counts against one shared run allowance."""

    family: Literal["researchassistant-v3"] = "researchassistant-v3"
    limits: V3RoundLimits
    rounds: tuple[V3RoundSummary, ...] = Field(max_length=6)

    @model_validator(mode="after")
    def within_limits(self) -> Self:
        numbers = [item.round_number for item in self.rounds]
        if numbers != sorted(set(numbers)):
            raise ValueError("round summaries must have unique, increasing round numbers")
        if any(item.raw_results > self.limits.raw_per_round for item in self.rounds):
            raise ValueError("raw results exceed the per-round limit")
        if any(
            item.selection_input_tokens > self.limits.selection_input_tokens for item in self.rounds
        ):
            raise ValueError("selection input exceeds the per-input limit")
        for total, limit, name in (
            (sum(item.raw_results for item in self.rounds), self.limits.raw_per_run, "raw results"),
            (
                sum(item.new_survivors for item in self.rounds),
                self.limits.survivors_per_run,
                "survivors",
            ),
            (
                sum(item.physical_calls for item in self.rounds),
                self.limits.physical_calls_per_run,
                "physical calls",
            ),
            (
                sum(item.model_tokens for item in self.rounds),
                self.limits.model_tokens_per_run,
                "model tokens",
            ),
        ):
            if total > limit:
                raise ValueError(f"{name} exceed the run limit")
        return self
