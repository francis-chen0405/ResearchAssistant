"""Group input and independently decoded Analyst response."""

from pydantic import Field, field_validator

from researchassistant.contracts.v3_actions import Passage
from researchassistant.contracts.v3_common import Digest, Text, V3Model
from researchassistant.contracts.v3_evidence import Assessment, Candidate, Review
from researchassistant.contracts.v3_findings import children


class AnalysisInput(V3Model):
    exact_claim: Text
    source_url: Text
    author: str | None
    published: str | None
    methods: tuple[Text, ...] = Field(default=(), max_length=3)
    nearby_passages: tuple[Passage, ...] = Field(
        default=(), max_length=6, exclude_if=lambda v: not v
    )
    gaps: tuple[tuple[Digest, Text], ...]
    findings: tuple[tuple[Digest, Candidate], ...]


class Judgment(Assessment):
    review: Review
    statement: Text = Field(max_length=1000)
    limitations: tuple[Text, ...] = Field(max_length=8)


class AnalysisResponse(V3Model):
    assessments: tuple[str, ...]

    @field_validator("assessments", mode="before", json_schema_input_type=list[Judgment])
    @classmethod
    def isolate(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, tuple):
            return value
        return children(value)
