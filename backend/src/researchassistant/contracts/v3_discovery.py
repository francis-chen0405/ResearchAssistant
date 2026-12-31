"""Frozen discovery ranking. Excerpt digests permit replay without persisting text."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, TypeAdapter, model_validator

from researchassistant.contracts.discovery_v2 import V3CompiledQueryAction
from researchassistant.contracts.metadata_ranking import (
    MetadataIdentityConflict,
    MetadataRank,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_discovery import (
    ScoutBatch,
    ScoutItem,
    V2ClaimScoutRequest,
)
from researchassistant.contracts.search import SearchResult
from researchassistant.contracts.v3_common import Digest, Round, V3Model, V3RunRef
from researchassistant.contracts.v3_excerpts import ExcerptReceipt
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.contracts.v3_retrieval import RetrievalMode


class V3ScoutItem(ScoutItem):
    """Unverified claim fit inferred from discovery metadata, not source evidence."""

    estimate: Literal[
        "likely_direct_support", "narrower_support", "unclear", "contrary", "unrelated"
    ]
    reference_field: Literal["title", "snippet", "abstract", "source_type"] | None
    reference_text: Annotated[str, Field(min_length=1, max_length=240)] | None

    @model_validator(mode="after")
    def reference_pair(self) -> Self:
        if (self.reference_field is None) != (self.reference_text is None):
            raise ValueError("Scout reference requires both field and text")
        if self.estimate != "unclear" and self.reference_text is None:
            raise ValueError("Scout estimate requires a metadata reference")
        return self


class V3ScoutBatch(ScoutBatch):
    items: tuple[V3ScoutItem, ...] = Field(min_length=1, max_length=30)


_SCOUT_READER = TypeAdapter(V3ScoutBatch | ScoutBatch)


def read_scout_batch(raw: str) -> ScoutBatch:
    """Read either frozen historical decisions or current claim-fit decisions."""
    return _SCOUT_READER.validate_json(raw)


class QueryContext(V3Model):
    """Bounded generated search guidance, never source evidence."""

    query_id: UUID
    conceptual_query_id: UUID
    terms: tuple[Annotated[str, Field(min_length=1, max_length=80)], ...] = Field(max_length=8)
    comparisons: tuple[Annotated[str, Field(min_length=1, max_length=80)], ...] = Field(
        max_length=4
    )
    measurements: tuple[Annotated[str, Field(min_length=1, max_length=80)], ...] = Field(
        max_length=4
    )


class ContextualScoutRequest(V2ClaimScoutRequest):
    """V3 generated context kept separate from provider metadata."""

    context_version: Literal["v3-scout-context-v1"] = "v3-scout-context-v1"
    query_context: tuple[QueryContext, ...] = Field(max_length=10)
    candidate_queries: tuple[tuple[UUID, UUID], ...] = Field(
        default=(), max_length=10, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def valid_candidate_queries(self) -> Self:
        pairs = dict(self.candidate_queries)
        if (
            len(pairs) != len(self.candidate_queries)
            or not set(pairs) <= {candidate.item_id for candidate in self.candidates}
            or not set(pairs.values()) <= {context.query_id for context in self.query_context}
        ):
            raise ValueError("invalid Scout candidate query mapping")
        return self


class DiscoveryWindow(V3Model):
    """Freeze the pages admitted to a direction's joint shortlist."""

    version: Literal["discovery-window-v1"] = "discovery-window-v1"
    run: V3RunRef
    round_number: Round
    direction: ResearchDirection
    included: tuple[UUID, ...]
    late: tuple[UUID, ...]


class NormalizedPage(V3Model):
    """Provider-independent discovery data bound to completed physical calls."""

    version: Literal["v3-normalized-page-v1"] = "v3-normalized-page-v1"
    run: V3RunRef
    owner: UUID
    number: int = Field(ge=1, le=3)
    request_sha256: Digest
    finishes: tuple[Digest, ...] = Field(min_length=1, max_length=2)
    results: tuple[SearchResult, ...] = Field(max_length=50)
    next_cursor: str | None = Field(max_length=512)
    provider_name: str
    provider_version: str
    adapter_version: str
    receipts: tuple[ExcerptReceipt, ...] = Field(max_length=1)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if any(r.raw_base64 is not None for r in self.receipts):
            raise ValueError("raw response forbidden in normalized discovery")
        if len(self.model_dump_json().encode()) > 2_000_000:
            raise ValueError("normalized page exceeds storage limit")
        return self


class V3PageQuery(V3Model):
    """Typed query identity attached to one or more physical discovery pages."""

    version: Literal["v3-page-query-v1"] = "v3-page-query-v1"
    query_id: UUID
    compiled_query: V3CompiledQueryAction

    @property
    def run_id(self) -> UUID:
        return self.compiled_query.run_id

    @property
    def round_number(self) -> int:
        return self.compiled_query.conceptual_query.round_number

    @property
    def direction(self) -> ResearchDirection:
        return self.compiled_query.conceptual_query.direction

    @property
    def provider(self) -> DiscoveryProvider:
        return self.compiled_query.conceptual_query.provider

    @property
    def query_text(self) -> str:
        return self.compiled_query.query_text

    @property
    def targeted_gap_ids(self) -> tuple[str, ...]:
        return self.compiled_query.conceptual_query.target_gap_ids


class ExcerptVote(V3Model):
    item_id: UUID
    selected_sha256: Digest | None
    bonus_points: float = Field(ge=0, le=5)
    state: Literal["selected", "missing", "metadata_only", "retrieval_unavailable"]


class LinkedDiscoveryPlan(V3Model):
    """Frozen Scout assignment for a linked work, with no invented search query."""

    run: V3RunRef
    owner: UUID
    round_number: Round
    input_sha256: Digest
    batches: tuple[tuple[UUID, ...], ...] = Field(min_length=1, max_length=10)
    request_hashes: tuple[Digest, ...]

    @model_validator(mode="after")
    def valid_batches(self) -> Self:
        ids = [item for batch in self.batches for item in batch]
        if (
            len(self.batches) != len(self.request_hashes)
            or any(not 1 <= len(batch) <= 6 for batch in self.batches)
            or len(ids) != len(set(ids))
        ):
            raise ValueError("invalid linked Scout batches")
        return self


class DiscoveryPlan(V3Model):
    policy: Literal["researchassistant-v3-discovery-v1"] = "researchassistant-v3-discovery-v1"
    run: V3RunRef
    owner: UUID
    round_number: Round
    input_sha256: Digest
    status: RetrievalMode | None
    targets: tuple[tuple[UUID, Target], ...] = Field(
        default=(), max_length=300, exclude_if=lambda v: not v
    )
    query_context: tuple[tuple[UUID, QueryContext], ...] = Field(
        default=(), max_length=300, exclude_if=lambda v: not v
    )
    metadata: tuple[MetadataRank, ...] = Field(max_length=300)
    ranks: tuple[MetadataRank, ...] = Field(max_length=300)
    votes: tuple[ExcerptVote, ...] = Field(max_length=300)
    conflicts: tuple[MetadataIdentityConflict, ...] = Field(max_length=600)
    batches: tuple[tuple[UUID, ...], ...] = Field(max_length=60)
    request_hashes: tuple[Digest, ...]
    gap_ids: tuple[Digest, ...] = Field(max_length=6)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        items = {r.item_id: r for r in self.metadata}
        votes = {v.item_id: v for v in self.votes}
        ordered = [i for batch in self.batches for i in batch]
        if (
            len(dict(self.query_context)) != len(self.query_context)
            or not set(dict(self.query_context)) <= items.keys()
            or len(dict(self.targets)) != len(self.targets)
            or not set(dict(self.targets)) <= items.keys()
            or any(not t.aliases for _, t in self.targets)
            or len(items) != len(self.metadata)
            or len(votes) != len(self.votes)
            or len(self.ranks) != len(items)
            or {r.item_id for r in self.ranks} != items.keys()
            or votes.keys() != items.keys()
            or tuple(r.rank for r in self.metadata) != tuple(range(1, len(items) + 1))
            or self.ranks
            != tuple(sorted(self.ranks, key=lambda r: (-r.score, items[r.item_id].rank)))
            or len(ordered) != len(set(ordered))
            or not set(ordered) <= items.keys()
            or len(ordered) > 60
            or len({items[i].work_key for i in ordered}) != len(ordered)
            or len(self.batches) != len(self.request_hashes)
            or any(not 1 <= len(batch) <= 10 for batch in self.batches)
            or any(not set(c.item_ids) <= items.keys() for c in self.conflicts)
        ):
            raise ValueError("invalid V3 discovery membership")
        for index, r in enumerate(self.ranks, 1):
            origin = items[r.item_id]
            vote = votes[r.item_id]
            score = min(1.0, origin.score + vote.bonus_points / 100)
            if (
                r != origin.model_copy(update={"rank": index, "score": score})
                or (vote.selected_sha256 is not None) != (vote.state == "selected")
                or (vote.bonus_points and (not vote.selected_sha256 or not self.status))
            ):
                raise ValueError("invalid excerpt contribution")
        return self
