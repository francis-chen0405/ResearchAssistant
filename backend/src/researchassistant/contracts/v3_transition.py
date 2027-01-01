"""Run-local round authority, action ownership and terminal evidence frontier."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.contracts.discovery_v2 import (
    V2CompiledQueryAction,
    V3CompiledQueryAction,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.query_planning import V2QueryConcepts
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_planning import V2ScopeInterpretation
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_common import (
    Digest,
    Round,
    Text,
    V3Model,
    V3RunRef,
    fingerprint,
)
from researchassistant.contracts.v3_director import Objective
from researchassistant.contracts.v3_director_view import DirectorView
from researchassistant.contracts.v3_progress import Baseline, Progress

StopReason = Literal[
    "budget",
    "capacity",
    "access",
    "failure",
    "unknown",
    "cancelled",
    "diminished_returns",
    "strategy",
    "no_path",
    "six_rounds",
    "invalid",
]


class SearchBrief(V3Model):
    version: Literal["researchassistant-search-v1", "researchassistant-search-v2"] = (
        "researchassistant-search-v1"
    )
    scope_interpretations: tuple[V2ScopeInterpretation, ...] = Field(
        default=(), max_length=4, exclude_if=lambda v: not v
    )
    confirmed_empty: tuple[str, ...] = Field(default=(), max_length=24, exclude_if=lambda v: not v)
    view: DirectorView
    gap_ids: tuple[Digest, ...]
    priorities: tuple[Objective, ...]
    strategy: Text
    providers: tuple[DiscoveryProvider, ...]
    previous_queries: tuple[str, ...]
    round_number: Round


class SearchIntentRecord(V3Model):
    review_id: UUID
    owner: UUID
    brief: SearchBrief


class SearchProposal(V3Model):
    gap_id: Digest
    provider: DiscoveryProvider
    concepts: V2QueryConcepts


class SearchAnswer(V3Model):
    queries: tuple[SearchProposal, ...] = Field(min_length=1, max_length=12)


class SearchAction(V3Model):
    action: Action
    compiled: V3CompiledQueryAction | V2CompiledQueryAction
    limit: int = Field(ge=1, le=50)

    @model_validator(mode="after")
    def owned(self) -> Self:
        a = self.action
        q = self.compiled.conceptual_query
        if (
            a.kind != "search"
            or a.run.run_id != q.run_id
            or a.input_sha256 != fingerprint(self.compiled)
            or a.direction != q.direction
            or a.round_number != q.round_number
            or a.proposal.gap_ids != q.target_gap_ids
            or self.limit > self.compiled.effective_depth
        ):
            raise ValueError("unowned search")
        return self


class DiscoveryQuotaSkip(V3Model):
    provider: DiscoveryProvider
    direction: ResearchDirection


class OpenRound(V3Model):
    baseline: Baseline
    number: Round
    review_id: UUID | None
    plan_id: UUID
    searches: tuple[SearchAction, ...] = Field(min_length=1, max_length=24)
    quota_skips: tuple[DiscoveryQuotaSkip, ...] = Field(default=(), exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def check(self) -> Self:
        if len(set((s.provider, s.direction) for s in self.quota_skips)) != len(self.quota_skips):
            raise ValueError("duplicate discovery quota skip")
        if (self.number == 1) != (self.review_id is None) or any(
            s.action.run != self.baseline.run or s.action.round_number != self.number
            for s in self.searches
        ):
            raise ValueError("invalid round ownership")
        return self


class ActionDone(V3Model):
    action_id: UUID
    source_issue: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    outcome: Literal[
        "settled", "access", "failure", "stale", "budget", "empty", "cancelled", "quota"
    ]


class RoundSettled(V3Model):
    progress: Progress
    frontier: tuple[UUID, ...]


class Stopping(V3Model):
    run: V3RunRef
    reason: StopReason
    detail: Text


class FinalSettlement(V3Model):
    run: V3RunRef
    reason: StopReason
    unresolved_gaps: tuple[Digest, ...]
    completed_sources: tuple[UUID, ...]
    revision: int = Field(ge=0)


class ExpansionGrant(V3Model):
    review_id: UUID
    parent_id: UUID
    direction: ResearchDirection
    kind: Literal["trace", "citation"]
    target_sha256: Digest
    depth: Literal[1, 2]


RoundEvent = (
    SearchIntentRecord
    | OpenRound
    | ActionDone
    | RoundSettled
    | Stopping
    | FinalSettlement
    | ExpansionGrant
)
