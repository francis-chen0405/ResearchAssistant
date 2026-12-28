"""Typed application requests and presentation contracts shared by local interfaces."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_serializer
from pydantic.functional_serializers import SerializerFunctionWrapHandler

from researchassistant.common.money import ExactUSD
from researchassistant.contracts.discovery_v2 import (
    V2GraphNeighborAction,
    V2PreviewResult,
)
from researchassistant.contracts.historical import RecordCompatibilityResult
from researchassistant.contracts.metadata_ranking import MetadataRank
from researchassistant.contracts.models import (
    DEFAULT_RESEARCH_CONTROLS,
    DiscoveryProvider,
    ModelUsageCostBasis,
    ResearchControls,
    ResearchDirections,
    StrictModel,
    V2RunDiagnostics,
)
from researchassistant.contracts.research_policy import V3_MAX_TOTAL_TOKENS
from researchassistant.platform_support.desktop_settings import CitationProvider
from researchassistant.providers.model_choices import (
    StageModelSelections,
    V3StageModelSelections,
)
from researchassistant.providers.model_profiles import ProfileId
from researchassistant.storage.v3_metrics import V3Metrics

V3ReviewStatus = Literal[
    "not_requested", "pending", "passed", "failed", "unavailable", "unreviewed"
]

LEGACY_LIVE_RESEARCH_CONTROLS = ResearchControls(
    discovery_providers=(DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
)

LiveClassification = Literal[
    "starting",
    "running",
    "interrupted",
    "released",
    "blocked",
    "failed",
    "cancelled",
    "configuration_error",
    "invalid_input",
    "duplicate_active",
]


class LiveTokenCount(StrictModel):
    total: int | None = Field(default=None, ge=0)
    known_subtotal: int = Field(ge=0)
    complete: bool


class LiveCostBasisCount(StrictModel):
    basis: ModelUsageCostBasis | None
    physical_calls: int = Field(ge=0)


class LiveModelUsageDetails(StrictModel):
    input_tokens: LiveTokenCount
    output_tokens: LiveTokenCount
    cached_input_tokens: LiveTokenCount
    cache_write_tokens: LiveTokenCount
    cost_basis_counts: tuple[LiveCostBasisCount, ...]


class LiveRunRequest(StrictModel):
    model_profile: ProfileId | None = None
    stage_models: V3StageModelSelections | StageModelSelections = Field(
        default_factory=V3StageModelSelections
    )
    raw_claim: str = Field(min_length=1)
    db_path: str = Field(min_length=1)
    run_id: UUID | None = None
    max_tokens: int = Field(ge=1, le=V3_MAX_TOTAL_TOKENS)
    max_cost_usd: Decimal = Field(default=Decimal("0.20"), gt=0, le=Decimal("20.00"))
    max_llm_calls: int = Field(default=160, ge=1, le=160)
    research_controls: ResearchControls = LEGACY_LIVE_RESEARCH_CONTROLS
    directions: ResearchDirections = ResearchDirections()
    crossref_enabled: bool = False
    semantic_retrieval: bool = True
    firecrawl_max_cost_usd: Decimal = Field(default=Decimal(0), ge=0, le=Decimal("20"))
    citation_providers: tuple[CitationProvider, ...] = ()

    @field_validator("raw_claim")
    @classmethod
    def validate_exact_claim(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("claim must not contain leading or trailing whitespace")
        return value

    @field_validator("db_path")
    @classmethod
    def validate_database_path(cls, value: str) -> str:
        path = Path(value).expanduser().resolve()
        if path.exists() and not path.is_file():
            raise ValueError("database location must be a file")
        if not path.parent.is_dir():
            raise ValueError("database parent directory does not exist")
        if not os.access(path.parent, os.W_OK):
            raise ValueError("database parent directory is not writable")
        if path.exists() and path.stat().st_size > 0:
            with path.open("rb") as handle:
                if handle.read(16) != b"SQLite format 3\x00":
                    raise ValueError("existing database location is not a SQLite file")
        return str(path)


class ResearchProgress(StrictModel):
    stance: Literal["supporting", "opposing"]
    status: str = Field(min_length=1)
    model_attempts: int = Field(ge=0)
    retrieval_attempts: int = Field(ge=0)
    acquired_sources: int = Field(default=0, ge=0)
    usable_snapshots: int = Field(ge=0)
    candidates: int = Field(ge=0)


class LiveAttemptDiagnostic(StrictModel):
    """Ephemeral execution failure, separate from the immutable saved run."""

    classification: Literal["invalid_input", "configuration_error", "failed"]
    exit_code: int | None = None
    message: str = Field(min_length=1)
    diagnostic_component: str = Field(min_length=1)


class V3ResumeSettings(StrictModel):
    """Public inputs needed to reconstruct a compatible desktop resume request."""

    controls: ResearchControls
    directions: ResearchDirections
    stage_models: V3StageModelSelections
    semantic_retrieval: bool
    citation_providers: tuple[CitationProvider, ...]
    firecrawl_max_cost_usd: ExactUSD = Decimal(0)
    max_tokens: int = Field(ge=1)
    max_llm_calls: int = Field(ge=1)
    max_cost_usd: ExactUSD


class LiveRunSnapshot(StrictModel):
    run_id: UUID
    db_path: str = Field(min_length=1)
    raw_claim: str = Field(min_length=1)
    classification: LiveClassification
    persisted_status: str | None = None
    # Ownership by this controller only; inspection never probes/creates process locks.
    worker_active: bool = False
    attempt_diagnostic: LiveAttemptDiagnostic | None = None
    exit_code: int | None = None
    stage: str = Field(min_length=1)
    latest_checkpoint: str | None = None
    completed_checkpoints: int = Field(default=0, ge=0)
    total_checkpoints: int = Field(default=5, ge=1)
    current_research_round: int = Field(default=1, ge=1, le=6)
    progress_percent: int = Field(default=0, ge=0, le=100)
    message: str = Field(min_length=1)
    diagnostic_component: str = Field(min_length=1)
    model_calls_used: int = Field(ge=0)
    retrieval_attempts_used: int = Field(ge=0)
    unassigned_retrieval_attempts_used: int = Field(default=0, ge=0)
    total_tokens: int | None = Field(default=0, ge=0)
    total_cost_usd: ExactUSD | None = Decimal("0")
    known_token_subtotal: int = Field(default=0, ge=0)
    known_cost_subtotal_usd: ExactUSD = Decimal("0")
    token_usage_complete: bool = True
    cost_usage_complete: bool = True
    conservative_reserved_tokens: int | None = Field(default=0, ge=0)
    conservative_reserved_cost_usd: ExactUSD | None = Decimal("0")
    # Set only when the run's configured ceiling was persisted and can be reported.
    cost_budget_limit_usd: ExactUSD | None = None
    model_usage_details: LiveModelUsageDetails | None = None
    supporting: ResearchProgress
    opposing: ResearchProgress
    validation_errors: tuple[str, ...] = ()
    final_brief: str | None = None
    rendered_brief_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    provider_identity: str | None = None
    model_identity: str | None = None
    fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    research_controls: ResearchControls = DEFAULT_RESEARCH_CONTROLS
    v2_diagnostics: V2RunDiagnostics | None = None
    v3_metrics: V3Metrics | None = Field(default=None, exclude_if=lambda value: value is None)
    v3_review_status: V3ReviewStatus | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    v3_review_issues: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    v3_waiting_for_capacity: bool | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    v3_resume_settings: V3ResumeSettings | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class LiveHistoryItem(StrictModel):
    run_id: UUID
    raw_claim: str = Field(min_length=1)
    status: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    updated_at: str = Field(min_length=1)
    completed_at: str | None = None
    compatibility_issues: tuple[RecordCompatibilityResult, ...] = ()


class DiscoveryScoreBreakdown(StrictModel):
    relevance: int = Field(ge=0, le=35)
    intent_match: int = Field(ge=0, le=20)
    directness: int = Field(ge=0, le=15)
    metadata_completeness: int = Field(ge=0, le=10)
    likely_accessibility: int = Field(ge=0, le=10)
    source_novelty: int = Field(ge=0, le=10)
    penalties: int = Field(ge=-45, le=0)


class AcquiredSourceScoreBreakdown(StrictModel):
    readability: int = Field(ge=0, le=25)
    claim_term_coverage: int = Field(ge=0, le=35)
    document_specificity: int = Field(ge=0, le=25)
    evidence_language: int = Field(ge=0, le=15)
    penalties: int = Field(ge=-20, le=0)


class ResearchTrailItem(StrictModel):
    research_round: int = Field(ge=1, le=4)
    stance: Literal["supporting", "opposing"]
    provider: DiscoveryProvider
    intent: str = Field(min_length=1)
    query_text: str | None = Field(default=None, min_length=1)
    title: str
    url: str = Field(min_length=1)
    score: int | None = Field(default=None, ge=0, le=100)
    decision: Literal["selected", "deferred", "discarded"]
    selection_rank: int | None = Field(default=None, ge=1, le=20)
    breakdown: DiscoveryScoreBreakdown | None = None
    acquired_score: int | None = Field(default=None, ge=0, le=100)
    extraction_rank: int | None = Field(default=None, ge=1, le=25)
    acquired_breakdown: AcquiredSourceScoreBreakdown | None = None
    acquisition_state: Literal["acquired", "attempted", "not_attempted"] | None = None
    # Previews and metadata ranks explain prioritization only; neither is evidence.
    preview: V2PreviewResult | None = None
    metadata_rank: MetadataRank | None = None
    selection_rationale: str | None = None
    source_selection_rank: int | None = Field(default=None, ge=1)
    source_selection_status: Literal["recommended", "not_recommended"] | None = None
    selection_input_disposition: Literal["included", "omitted_input_cap"] | None = None
    selection_input_reason: str | None = None
    compiled_query: str | None = None
    requested_metadata_depth: int | None = Field(default=None, ge=1)
    effective_metadata_depth: int | None = Field(default=None, ge=1)
    graph_action: V2GraphNeighborAction | None = None

    @model_serializer(mode="wrap")
    def omit_absent_graph_action(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        value = handler(self)
        if self.graph_action is None:
            value.pop("graph_action", None)
        return value


class ResearchTrail(StrictModel):
    run_id: UUID
    compatibility_issues: tuple[RecordCompatibilityResult, ...] = ()
    items: tuple[ResearchTrailItem, ...]


class LiveStartResult(StrictModel):
    started: bool
    run_id: UUID
    classification: LiveClassification
    message: str = Field(min_length=1)
