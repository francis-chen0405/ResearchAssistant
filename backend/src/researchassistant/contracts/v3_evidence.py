"""V3 extraction, analysis, deterministic admission and presentation handoffs."""

from __future__ import annotations

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_actions import Assignment, SourceRef
from researchassistant.contracts.v3_common import (
    Digest,
    Text,
    V3Model,
    V3RunRef,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_findings import Issue, Location, Pointer, ResultKey

Role = Literal["primary", "supporting", "contextual"]
Score = Annotated[int, Field(ge=1, le=5)]
Failure = Literal["rejected", "unavailable", "cancelled", "budget_blocked", "unknown"]


class QuoteChoice(V3Model):
    location: Location | None = Field(default=None, exclude_if=lambda v: v is None)
    role: Role
    sentence_id: int = Field(gt=0)


class Candidate(V3Model):
    """A validated proposition with application-resolved source locations."""

    key: ResultKey | None = Field(default=None, exclude_if=lambda v: v is None)
    pointers: tuple[Pointer, ...] = Field(default=(), exclude_if=lambda v: not v)
    material: bool = Field(default=False, exclude_if=lambda v: not v)
    proposition: Text
    quotes: tuple[QuoteChoice, ...] = Field(min_length=1, max_length=3)
    contextual_in_primary: QuoteChoice | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def distinct_roles(self) -> Self:
        roles = {quote.role for quote in self.quotes}
        if len(roles) != len(self.quotes) or "primary" not in roles:
            raise ValueError("exactly one primary and no duplicate quote roles required")
        return self


class SelectedFindings(V3Model):
    candidates: tuple[Candidate, ...] = Field(max_length=8)


class AnalysisGroup(V3Model):
    source: SourceRef
    members: tuple[Digest, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len(set(self.members)) != len(self.members):
            raise ValueError("duplicate group member")
        return self

    @property
    def group_id(self) -> str:
        return fingerprint(self)


class Extraction(V3Model):
    source: SourceRef
    assignment_sha256: Digest
    candidates: tuple[Candidate, ...] = Field(max_length=8)
    issues: tuple[Issue, ...] = Field(default=(), exclude_if=lambda v: not v)
    mirror_of: UUID | None = Field(default=None, exclude_if=lambda v: v is None)
    failure: Failure | None = None

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if self.mirror_of and (
            self.mirror_of == self.source.source_id or self.failure != "rejected"
        ):
            raise ValueError("invalid mirror")
        if self.failure and self.candidates:
            raise ValueError("failed extraction cannot supply candidates")
        if len(set(self.finding_ids)) != len(self.candidates):
            raise ValueError("duplicate finding")
        return self

    def check_input(self, assignment: Assignment) -> None:
        if (
            self.source != assignment.source
            or self.assignment_sha256 != fingerprint(assignment)
            or len(self.candidates) > assignment.finding_limit
        ):
            raise ValueError("wrong assigned source, selected input or allowance")
        supplied = {span.sentence_id for span in assignment.selected}
        if any(q.sentence_id not in supplied for c in self.candidates for q in c.quotes):
            raise ValueError("quotation outside supplied input")

    @property
    def finding_ids(self) -> tuple[str, ...]:
        def identity(c: Candidate) -> str:
            if c.key is None:
                return fingerprint(c)
            primary = next(q for q in c.quotes if q.role == "primary")
            return f"{fingerprint(primary)}/{fingerprint(c.key)}/{c.proposition}"

        return tuple(digest(f"{self.assignment_sha256}/{identity(c)}") for c in self.candidates)

    @property
    def groups(self) -> tuple[AnalysisGroup, ...]:
        ids = self.finding_ids
        size = len(ids) if len(ids) <= 4 else (len(ids) + 1) // 2
        return tuple(
            AnalysisGroup(source=self.source, members=part)
            for part in (ids[:size], ids[size:])
            if part
        )


class Axes(V3Model):
    entailment: Score
    evidence_quality: Score
    relevance: Score
    directness: Score
    quotation_usefulness: Score


class Review(V3Model):
    claim_fit: Score
    methodology: tuple[Text, ...] = Field(max_length=6)
    basis: Literal[
        "outcome",
        "attributed",
        "expert",
        "unrelated",
        "bibliography",
        "hypothesis",
        "discovery",
        "missing",
    ]


Relationship = Literal["supports", "challenges", "qualifies", "unresolved"]


class Assessment(V3Model):
    """Model-owned assessment. The application assigns Ledger and quotation links."""

    review: Review | None = Field(default=None, exclude_if=lambda v: v is None)

    finding_id: Digest
    statement: Text
    relationship: Relationship
    limitations: tuple[Text, ...]
    axes: Axes
    addressed_gap_ids: tuple[Digest, ...] = ()
    verification: Literal["v2"] | None = Field(default=None, exclude_if=lambda v: v is None)


class Admission(V3Model):
    binding: Digest | None = Field(default=None, exclude_if=lambda v: v is None)
    placement: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    state: Literal["admitted"]
    assessment: Assessment
    ledger_id: UUID
    study_id: Text | None = None

    @property
    def finding_id(self) -> str:
        return self.assessment.finding_id


class Withheld(V3Model):
    assessment: Assessment | None = Field(default=None, exclude_if=lambda v: v is None)
    state: Failure
    finding_id: Digest
    reason: Text


class Settlement(V3Model):
    issues: tuple[Issue, ...] = Field(default=(), exclude_if=lambda v: not v)
    group: AnalysisGroup
    items: tuple[Annotated[Admission | Withheld, Field(discriminator="state")], ...]

    @model_validator(mode="after")
    def exact_members(self) -> Self:
        if tuple(item.finding_id for item in self.items) != self.group.members:
            raise ValueError("outcome must account for each supplied group member in order")
        if any(
            isinstance(item, Withheld)
            and item.assessment is not None
            and item.assessment.finding_id != item.finding_id
            for item in self.items
        ):
            raise ValueError("misattributed rejection")
        ids = [item.ledger_id for item in self.items if isinstance(item, Admission)]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate Ledger ID")
        return self

    def check_input(self, extraction: Extraction, supplied_gaps: set[str]) -> None:
        if self.group not in extraction.groups:
            raise ValueError("unknown group or mismatched source")
        for item in self.items:
            if isinstance(item, Admission):
                gaps = item.assessment.addressed_gap_ids
                if len(set(gaps)) != len(gaps) or not set(gaps) <= supplied_gaps:
                    raise ValueError("assessment references an unsupplied or duplicate gap")


class Attempt(V3Model):
    source: SourceRef
    group_id: Digest | None
    input_sha256: Digest
    number: int = Field(ge=1, le=2)
    physical_id: UUID

    @property
    def key(self) -> str:
        return f"{self.group_id or 'extract'}/{self.number}"


class Outcome(V3Model):
    attempt: Attempt
    state: Literal["completed", "invalid_output", "pre_dispatch_failure", "unknown"]
    issues: tuple[Issue, ...] = Field(default=(), exclude_if=lambda v: not v)
    result: Extraction | Settlement | None = None
    partial: Extraction | None = Field(default=None, exclude_if=lambda v: v is None)
    partial_settlement: Settlement | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def matches(self) -> Self:
        if self.partial_settlement and (
            self.state != "invalid_output"
            or self.partial
            or self.partial_settlement.group.group_id != self.attempt.group_id
            or self.partial_settlement.group.source != self.attempt.source
        ):
            raise ValueError("invalid partial settlement")
        if self.partial and (
            self.state != "invalid_output"
            or self.attempt.group_id
            or self.partial.source != self.attempt.source
            or self.partial.failure
        ):
            raise ValueError("invalid partial extraction")
        if (self.state == "completed") != (self.result is not None):
            raise ValueError("only completed attempts have results")
        if isinstance(self.result, Extraction):
            if self.attempt.group_id or self.result.source != self.attempt.source:
                raise ValueError("wrong extraction attempt")
        if isinstance(self.result, Settlement):
            if self.result.group.group_id != self.attempt.group_id:
                raise ValueError("wrong analysis group")
        return self


def display_ratio(numerator: int, denominator: int) -> str:
    """Round a positive ratio half up, independently of Decimal context."""
    cents = (200 * numerator + denominator) // (2 * denominator)
    return f"{cents // 100}.{cents % 100:02d}"


class SourceAxes(V3Model):
    """Weighted sums in Analyst axis order, all over one denominator."""

    numerators: tuple[int, int, int, int, int]
    denominator: int = Field(gt=0)

    @property
    def display(self) -> tuple[str, ...]:
        return tuple(display_ratio(n, self.denominator) for n in self.numerators)


class RankedFinding(V3Model):
    relationship: Relationship
    source_id: UUID
    finding_id: Digest
    binding: Digest
    hundredths: int = Field(ge=100, le=500)

    @property
    def display(self) -> str:
        return display_ratio(self.hundredths, 100)


class RankedWork(V3Model):
    work_id: Text
    findings: tuple[RankedFinding, ...] = Field(min_length=1)
    warnings: tuple[Text, ...]


class RecommendationOrder(V3Model):
    policy: Literal[
        "researchassistant-v3-ranking-v1",
        "researchassistant-v3-ranking-v2",
        "researchassistant-v3-ranking-v3",
    ] = "researchassistant-v3-ranking-v1"
    combined: tuple[RankedWork, ...]
    limitations: tuple[Text, ...]


class Ranking(V3Model):
    # Absent only on the pre-retrieval contract fixtures.
    position: int | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    axes: SourceAxes | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def display(self) -> str:
        return display_ratio(self.numerator, self.denominator)

    direction: ResearchDirection
    source: SourceRef
    finding_ids: tuple[Digest, ...] = Field(min_length=1, max_length=8)
    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)
    recommended: bool

    @model_validator(mode="after")
    def score_range(self) -> Self:
        if not self.denominator <= self.numerator <= 5 * self.denominator:
            raise ValueError("ranking score outside 1 to 5")
        return self


class LiveRevision(V3Model):
    run: V3RunRef
    revision: int = Field(ge=0)
    analysis_pending: tuple[Digest, ...]
    settled: tuple[Digest, ...]


class Publication(V3Model):
    policy: Literal["researchassistant-v3-release-v1", "researchassistant-v3-release-v2"] = (
        "researchassistant-v3-release-v1"
    )
    text: Text
    validation: Literal["verified"]
    evidence_sha256: Digest
    settlement_sha256: Digest


class FinalOrder(V3Model):
    review_status: Literal["passed", "failed", "unavailable"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    review_issues: tuple[Text, ...] = Field(default=(), exclude_if=lambda v: not v)
    reviewed_draft_sha256: Digest | None = Field(default=None, exclude_if=lambda v: v is None)
    publication: Publication | None = Field(default=None, exclude_if=lambda v: v is None)
    recommendations: RecommendationOrder | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    run: V3RunRef
    revision: int = Field(ge=0)
    rankings: tuple[Ranking, ...] = Field(max_length=480)
    release_sha256: Digest

    @model_validator(mode="after")
    def unique_order(self) -> Self:
        seen: set[tuple[ResearchDirection, str]] = set()
        recommended: dict[ResearchDirection, int] = {}
        for rank in self.rankings:
            if rank.recommended:
                recommended[rank.direction] = recommended.get(rank.direction, 0) + 1
                if recommended[rank.direction] > 5:
                    raise ValueError("too many recommendations for this direction")
            key = (rank.direction, rank.source.work_id)
            if rank.source.run != self.run or key in seen:
                raise ValueError("duplicate work or foreign source in final order")
            if len(set(rank.finding_ids)) != len(rank.finding_ids):
                raise ValueError("duplicate ranked finding")
            seen.add(key)
        return self
