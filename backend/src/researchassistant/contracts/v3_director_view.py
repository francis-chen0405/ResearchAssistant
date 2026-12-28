"""Immutable, bounded evidence presented to a V3 Director."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_actions import Gap
from researchassistant.contracts.v3_common import Digest, V3Model, V3RunRef
from researchassistant.contracts.v3_evidence import Relationship


class DirectorObservation(V3Model):
    source_id: UUID
    finding_id: Digest
    statement: str
    relationship: Relationship
    limitations: tuple[str, ...]
    score: int = Field(ge=1, le=5)
    new: bool
    claim_fit: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda v: v is None)
    quality: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda v: v is None)
    directness: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda v: v is None)
    entailment: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda v: v is None)


class DirectorView(V3Model):
    version: Literal["director-view-v1"] = "director-view-v1"
    run: V3RunRef
    exact_claim: str
    enabled_lanes: tuple[ResearchDirection, ...]
    assessed_sources: tuple[UUID, ...]
    gaps: tuple[Gap, ...]
    observations: tuple[DirectorObservation, ...]
    failed_attempts: tuple[str, ...]
    prior_decisions: tuple[str, ...]
    leads: tuple[str, ...]
    pending: tuple[str, ...]
    budget: str
    omitted: tuple[tuple[str, int], ...]
