"""Semantic decisions are proposals. Only the run owner consumes an authorization."""

from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from researchassistant.contracts.v3_common import Digest, Round, Text, V3Model, V3RunRef
from researchassistant.contracts.v3_director_view import DirectorView
from researchassistant.contracts.v3_priority import PriorityAction, PriorityChoice

Trigger = Literal["five", "eight_material", "depletion", "ambiguity", "transition"]
Failure = Literal["stale", "budget", "invalid", "unknown", "failure", "cancelled"]


class Objective(V3Model):
    gap_id: Digest
    importance: int = Field(ge=1, le=5)
    missing: Literal[
        "discovery",
        "access",
        "measurement",
        "comparison",
        "population",
        "method",
        "scope",
        "conflict",
    ]
    requirement: Text = Field(max_length=400)


class GapJudgment(V3Model):
    """A Director judgment about one exact missing component and bound findings."""

    gap_id: Digest
    component: Text = Field(max_length=500)
    finding_ids: tuple[Digest, ...] = Field(min_length=1, max_length=8)
    coverage: Literal["partial", "covered", "conflicting"]
    rationale: Text = Field(max_length=600)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.finding_ids)) != len(self.finding_ids):
            raise ValueError("duplicate judgment finding")
        return self


class DirectorDecision(V3Model):
    gap_judgments: tuple[GapJudgment, ...] = Field(
        default=(), exclude_if=lambda v: not v, max_length=12
    )
    sufficient: bool
    priorities: tuple[Objective, ...] = Field(max_length=6)
    strategy: Text = Field(max_length=600)
    intent: Literal["targeted", "broad", "continue", "stop"]
    stop_reason: Text | None
    override_id: Text | None
    justification: Text | None
    extension: Literal["citation", "trace"] | None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if len({j.gap_id for j in self.gap_judgments}) != len(self.gap_judgments):
            raise ValueError("duplicate gap judgment")
        ids = [p.gap_id for p in self.priorities]
        if len(set(ids)) != len(ids) or (self.intent in {"targeted", "broad"} and not ids):
            raise ValueError("search needs distinct objectives")
        if (self.override_id is None) != (self.justification is None):
            raise ValueError("override requires rationale")
        if (self.intent == "stop") != bool(self.stop_reason) or (
            self.stop_reason and (self.extension or self.override_id)
        ):
            raise ValueError("inconsistent stopping reason")
        return self


class Opportunities(V3Model):
    round_number: Round
    promising: int = Field(ge=0)
    productive: bool
    started: bool
    transition: bool = False
    ambiguous: bool = False
    affordable: bool = True
    blocked_resource: str | None = Field(default=None, exclude=True)
    closed: tuple[Digest, ...] = ()
    leads: tuple[Text, ...] = ()
    pending: tuple[Text, ...] = ()
    options: tuple[PriorityAction, ...] = ()


class Briefing(V3Model):
    view: DirectorView
    gap_ids: tuple[Digest, ...]
    eligible_ids: tuple[Text, ...]
    reason: Trigger
    round_number: Round


class ReviewIntent(V3Model):
    policy: Literal["researchassistant-director-v1", "researchassistant-director-v2"] = (
        "researchassistant-director-v1"
    )
    review_id: UUID
    sequence: int = Field(gt=0)
    queued_at: AwareDatetime
    briefing: Briefing
    sources: tuple[UUID, ...]
    material: Digest
    opportunity: Digest
    input_bound: int = Field(gt=0)


class Invocation(V3Model):
    review_id: UUID
    at: AwareDatetime
    queue_seconds: float = Field(ge=0)


class Authorization(V3Model):
    run: V3RunRef
    review_id: UUID
    origin_round: Round
    decision: DirectorDecision
    priority: PriorityChoice | None


class ReviewResult(V3Model):
    review_id: UUID
    authorization: Authorization | None
    rejected: Failure | None
    finished_at: AwareDatetime
    elapsed_seconds: float = Field(ge=0)

    @model_validator(mode="after")
    def exclusive(self) -> Self:
        if (self.authorization is None) == (self.rejected is None) or (
            self.authorization and self.authorization.review_id != self.review_id
        ):
            raise ValueError("expected exactly one review outcome")
        return self


class Invalidation(V3Model):
    review_id: UUID
    reason: Text
