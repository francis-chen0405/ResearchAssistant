"""Versioned, deterministic action eligibility and priority for Director reviews."""

from __future__ import annotations

from math import inf
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from researchassistant.contracts.model_contracts import StrictModel

PRIORITY_VERSION = "director-priority-1"


class PrioritySignal(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    value: float
    scale: Literal["1-5", "0-100"]

    @model_validator(mode="after")
    def validate_range(self) -> PrioritySignal:
        lower, upper = (1, 5) if self.scale == "1-5" else (0, 100)
        if not lower <= self.value <= upper:
            raise ValueError("priority signal outside its declared scale")
        return self

    def normalized(self) -> float:
        return (self.value - 1) / 4 if self.scale == "1-5" else self.value / 100


class PrioritySignals(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    relevance: PrioritySignal | None = None
    gap_importance: PrioritySignal | None = None
    usefulness: PrioritySignal | None = None
    credibility: PrioritySignal | None = None
    cost_fraction: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    time_fraction: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


class PriorityAction(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str = Field(min_length=1)
    signals: PrioritySignals
    # Derived by the application from current permissions, budget, gaps and duplicates.
    ineligible_reasons: tuple[str, ...] = ()
    verified_cost: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ScoredAction(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action: PriorityAction
    score: float
    missing_signals: tuple[str, ...]


class PriorityChoice(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    selected: ScoredAction
    override_reason: str | None = None


def score_action(action: PriorityAction) -> ScoredAction:
    signals = action.signals
    parts: list[tuple[str, float, float | None]] = [
        (name, weight, signal.normalized() if signal is not None else None)
        for name, weight, signal in (
            ("relevance", 0.30, signals.relevance),
            ("gap_importance", 0.25, signals.gap_importance),
            ("usefulness", 0.20, signals.usefulness),
            ("credibility", 0.15, signals.credibility),
        )
    ]
    resources = [x for x in (signals.cost_fraction, signals.time_fraction) if x is not None]
    efficiency = sum(1 - x for x in resources) / len(resources) if resources else None
    parts.append(("efficiency", 0.10, efficiency))
    missing = [name for name, _, value in parts if value is None]
    if signals.cost_fraction is None:
        missing.append("cost_fraction")
    if signals.time_fraction is None:
        missing.append("time_fraction")
    weight_sum = sum(weight for _, weight, value in parts if value is not None)
    score = (
        sum(weight * value for _, weight, value in parts if value is not None) / weight_sum
        if weight_sum
        else 0.0
    )
    return ScoredAction(action=action, score=score, missing_signals=tuple(missing))


def rank_actions(actions: tuple[PriorityAction, ...]) -> tuple[ScoredAction, ...]:
    if len({action.action_id for action in actions}) != len(actions):
        raise ValueError("action IDs must be unique")
    scored = [score_action(action) for action in actions if not action.ineligible_reasons]

    def key(item: ScoredAction) -> tuple[float, float, float, str]:
        relevance = item.action.signals.relevance
        cost = item.action.verified_cost
        return (
            -item.score,
            -relevance.normalized() if relevance is not None else inf,
            cost if cost is not None else inf,
            item.action.action_id,
        )

    return tuple(sorted(scored, key=key))


def choose_action(
    actions: tuple[PriorityAction, ...],
    *,
    override_id: str | None = None,
    override_reason: str | None = None,
) -> PriorityChoice | None:
    ranked = rank_actions(actions)
    if override_id is None:
        if override_reason is not None:
            raise ValueError("override reason requires an action")
        return PriorityChoice(selected=ranked[0]) if ranked else None
    if not override_reason or not override_reason.strip():
        raise ValueError("priority override requires a reason")
    selected = next((item for item in ranked if item.action.action_id == override_id), None)
    if selected is None:
        raise ValueError("override action is not eligible")
    return PriorityChoice(selected=selected, override_reason=override_reason.strip())
