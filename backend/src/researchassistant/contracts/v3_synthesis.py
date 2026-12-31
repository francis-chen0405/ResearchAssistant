"""Evidence-bound V3 draft and independent review contracts."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_common import (
    Digest,
    Text,
    V3Model,
    V3RunRef,
    fingerprint,
)
from researchassistant.contracts.v3_evidence import Relationship, Role
from researchassistant.contracts.v3_evidence_status import EvidenceStatus


class BoundPassage(V3Model):
    text: Text
    role: Role = "primary"
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    page: int | None = Field(default=None, gt=0)
    section: str | None = None
    before: str = ""
    after: str = ""

    @model_validator(mode="after")
    def span(self) -> Self:
        if self.end - self.start != len(self.text):
            raise ValueError("passage offsets do not match text")
        return self


class BoundFinding(V3Model):
    finding_id: Digest
    ledger_id: UUID
    source_id: UUID
    snapshot_id: UUID
    snapshot_sha256: Digest
    work_id: Text
    study_id: str | None
    source_url: str | None = None
    author: str | None = None
    published: str | None = None
    lineage_notes: tuple[Text, ...] = ()
    search_direction: ResearchDirection
    relationship: Relationship
    passages: tuple[BoundPassage, ...] = Field(min_length=1)
    qualifiers: tuple[Text, ...] = ()
    statement: Text
    addressed_gap_ids: tuple[Digest, ...] = ()


class SynthesisInput(V3Model):
    version: Literal["v3-synthesis-input-v1", "v3-synthesis-input-v2"] = "v3-synthesis-input-v1"
    run: V3RunRef
    exact_claim: Text
    scope: tuple[Text, ...] = ()
    directions: tuple[ResearchDirection, ...]
    evidence_status: EvidenceStatus
    findings: tuple[BoundFinding, ...] = ()

    @model_validator(mode="after")
    def unique(self) -> Self:
        if not self.directions or len(set(self.directions)) != len(self.directions):
            raise ValueError("invalid directions")
        if len({f.finding_id for f in self.findings}) != len(self.findings):
            raise ValueError("duplicate finding")
        known = {g.gap_id for g in self.evidence_status.gaps}
        if any(not set(f.addressed_gap_ids) <= known for f in self.findings):
            raise ValueError("foreign gap")
        return self


class Statement(V3Model):
    finding_id: Digest
    ledger_id: UUID
    source_id: UUID
    passage_indexes: tuple[int, ...] = Field(min_length=1)
    relationship: Relationship
    text: Text = Field(max_length=1000)
    quote: str | None = Field(default=None, max_length=2000)
    qualifiers: tuple[Text, ...] = ()

    @property
    def statement_id(self) -> str:
        return fingerprint(self)


class Interpretation(V3Model):
    finding_ids: tuple[Digest, ...] = Field(min_length=1)
    text: Text = Field(max_length=1000)

    @property
    def statement_id(self) -> str:
        return fingerprint(self)


class Draft(V3Model):
    statements: tuple[Statement, ...]
    # Gaps are rendered from application-owned text, never model-generated.
    gap_ids: tuple[Digest, ...] = ()
    interpretation: Interpretation | None = None

    @property
    def statement_ids(self) -> tuple[str, ...]:
        return tuple(s.statement_id for s in self.statements) + (
            (self.interpretation.statement_id,) if self.interpretation else ()
        )


ReviewFacet = Literal[
    "attribution",
    "scope",
    "measurement",
    "causality",
    "numbers",
    "caveats",
    "contrary_evidence",
    "independence",
    "claim_fit",
    "quotation",
]


class StatementReview(V3Model):
    statement_id: Digest
    failed: tuple[ReviewFacet, ...]
    reason: Text


class ReviewResponse(V3Model):
    draft_sha256: Digest
    statements: tuple[StatementReview, ...]
    global_failures: tuple[ReviewFacet, ...]
    reason: Text


class ReviewInput(V3Model):
    evidence: SynthesisInput
    draft: Draft
    draft_sha256: Digest
    statement_ids: tuple[Digest, ...]

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (
            self.draft_sha256 != fingerprint(self.draft)
            or self.statement_ids != self.draft.statement_ids
        ):
            raise ValueError("review input does not bind draft")
        return self


class CheckIssue(V3Model):
    statement_id: Digest | None = None
    code: Text


class ReviewResult(V3Model):
    draft_sha256: Digest
    status: Literal["passed", "failed", "unavailable"]
    issues: tuple[CheckIssue, ...]
    response: ReviewResponse | None = None


class CorrectionInput(V3Model):
    evidence: SynthesisInput
    draft: Draft
    issues: tuple[CheckIssue, ...]
