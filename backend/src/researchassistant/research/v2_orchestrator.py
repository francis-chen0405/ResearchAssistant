"""Production coordinator for the complete restart-safe ResearchAssistant v2 pipeline."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from sqlite3 import Connection
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, field_validator, model_validator

from researchassistant.agents.capture_overlap import (
    DEFAULT_CAPTURE_SLOTS,
    CaptureOverlap,
    bind_capture_overlap,
    production_capture_policy,
    supports_progressive_overlap,
)
from researchassistant.agents.discovery_overlap import (
    DiscoveryResponses,
    FirstPass,
    scout_during_search,
)
from researchassistant.agents.evidence_checkpoint import (
    CHECKPOINT_KEY,
    EarlyAssessment,
    V2EvidenceCheckpoint,
    assess_initial_sources,
)
from researchassistant.agents.post_analysis_round import run_v2_post_analysis_round
from researchassistant.agents.v2_acquisition import (
    V2_ACQUISITION_PROBE_ARTIFACT_KEY,
    run_v2_acquisition_probe,
)
from researchassistant.agents.v2_adaptive_search import (
    V2AdaptiveBudgetState,
    V2AdaptiveContinuationResult,
    V2AdaptiveRoundStatus,
    V2AdaptiveSearchResults,
    V2AdaptiveStopCode,
    run_v2_adaptive_search_continuation,
)
from researchassistant.agents.v2_deep_analysis import (
    V2_DEEP_ANALYSIS_BACKFILL_ARTIFACT_KEY,
    run_v2_deep_analysis_with_backfill,
)
from researchassistant.agents.v2_discovery import (
    V2_SCOUT_ARTIFACT_KEY,
    ScoutHandoff,
    V2DiscoveryResponse,
    V2DiscoveryScoutRunResult,
    run_v2_discovery_and_scout,
    uses_claim_ranking,
)
from researchassistant.agents.v2_evidence_admission import (
    V2_EVIDENCE_ADMISSION_ARTIFACT_KEY,
)
from researchassistant.agents.v2_extraction import V2_EXTRACTION_ARTIFACT_KEY
from researchassistant.agents.v2_final_output import (
    V2_FINAL_OUTPUT_ARTIFACT_KEY,
    V2_FINAL_OUTPUT_LEGACY_ARTIFACT_KEY,
    V2_FINAL_OUTPUT_PHASE13_ARTIFACT_KEY,
    V2_FINAL_OUTPUT_POLICY_IDENTITY,
    V2_FINAL_VALIDATOR_CONFIG_VERSION,
    run_v2_final_research_output,
)
from researchassistant.agents.v2_gap_analysis import (
    build_v2_gap_analysis_input,
    pending_capture_gap_ids,
    run_v2_gap_analysis,
)
from researchassistant.agents.v2_initial_planner import run_v2_initial_planner
from researchassistant.agents.v2_post_analysis import V2_POST_ANALYSIS_ASSESSMENT_POLICY
from researchassistant.agents.v2_round_four import (
    V2_POST13_ROUND_FOUR_COMPLETION_KEY,
    reconcile_post_round_three_gaps,
    run_v2_round_four_continuation,
)
from researchassistant.agents.v2_source_selection import (
    V2_SOURCE_SELECTION_COMPLETION_KEY,
    V2_SOURCE_SELECTION_LEGACY_COMPLETION_KEY,
    build_v2_source_selection_input,
    run_v2_source_selection_and_queue,
)
from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.discovery_v2 import (
    SearchMode,
    V2MetadataDiscoveryPolicy,
)
from researchassistant.contracts.extraction import V2_EXTRACTION_POLICY_IDENTITY
from researchassistant.contracts.metadata_ranking import V2MetadataRankingArtifact
from researchassistant.contracts.models import (
    V2_ACQUISITION_PROBE_POLICY_IDENTITY,
    V2_DEEP_ANALYSIS_BACKFILL_POLICY_IDENTITY,
    V2_DEEP_ANALYSIS_SOURCE_PHYSICAL_CALL_CAP,
    V2_DEEP_ANALYSIS_SOURCE_TOKEN_CAP,
    V2_EVIDENCE_ADMISSION_POLICY_IDENTITY,
    V2_EVIDENCE_ANALYST_POLICY_IDENTITY,
    CrossrefIdentityMetadata,
    DiscoveryProvider,
    ResearchControls,
    ResearchDirections,
    RunManifest,
    RunStatus,
    Stage,
    StrictModel,
    V2AcquisitionProbeOutput,
    V2DeepAnalysisBackfillResult,
    V2DeepAnalysisBudget,
    V2DiscoveryScoutOutput,
    V2FinalResearchOutput,
    V2GapAnalysisInput,
    V2GapAnalysisOutput,
    V2GapBudgetState,
    V2PipelineIdentity,
    V2ProviderRunDiagnostics,
    V2ResultSourceStatus,
    V2RoundOneSearchQuery,
    V2RunDiagnostics,
    V2SourceSelectionQueueResult,
)
from researchassistant.contracts.paper_identity import (
    ConfirmedPaperGroup,
    V2PaperIdentityAudit,
)
from researchassistant.contracts.search import (
    SearchFailureCode,
    SearchResponse,
    SearchResult,
)
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_director import Opportunities
from researchassistant.contracts.v3_run import RunIdentity, V3Run
from researchassistant.contracts.v3_settings import V3ProviderBudget, V3Settings
from researchassistant.evidence.evidence_core import (
    EVIDENCE_POLICY_VERSION,
    FRESH_QUOTE_CONTEXT_FILTER_VERSION,
    FRESH_SENTENCE_SEGMENTATION_POLICY,
)
from researchassistant.evidence.released_output import validate_saved_output
from researchassistant.evidence.synthesizer import V2_DETERMINISTIC_SYNTHESIZER_VERSION
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.run_scheduler import RunScheduler, live_scheduler
from researchassistant.providers.scraper import ScraperProvider
from researchassistant.providers.search import SearchProvider
from researchassistant.providers.v2_budget import (
    BudgetedV2LLMProvider,
    V2BudgetExceededError,
    V2BudgetSnapshot,
    V2CancellationRequested,
    V2RunCeilings,
)
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
)
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.research.pipeline_compatibility import (
    require_compatible_identity,
)
from researchassistant.research.product_discovery import resolve_product_discovery
from researchassistant.research.query_execution import (
    execute_query_round,
    freeze_query_execution,
    query_provider_budgets,
    read_query_first_pass,
)
from researchassistant.research.research_governor import (
    DEFAULT_RESEARCH_GOVERNOR_POLICY,
)
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.runtime.application_runtime import repository_identity
from researchassistant.storage import v3_transactions
from researchassistant.storage.discovery_store import read_discovery_binding
from researchassistant.storage.query_dispatch import query_dispatch_states
from researchassistant.storage.sqlite_policy import overlapping_database_writes
from researchassistant.storage.store import (
    init_db,
    insert_provider_run_contract,
    insert_run,
    insert_v2_artifact,
    insert_v2_pipeline_identity,
    insert_v2_terminal_artifact,
    open_read_only_store,
    read_cancellation_request,
    read_provider_run_contract,
    read_run,
    read_v2_artifact,
    update_run,
)
from researchassistant.storage.v3_checkpoint import Checkpoint

V2_PRODUCTION_LEGACY_ARTIFACT_KEY = "phase-12-production-result"
V2_PRODUCTION_LEGACY_FINGERPRINT_KEY = "phase-12-production-fingerprint"
V2_PRODUCTION_PHASE13_ARTIFACT_KEY = "phase-13-production-result-analyzer-admission"
V2_PRODUCTION_PHASE13_FINGERPRINT_KEY = "phase-13-production-fingerprint-analyzer-admission"
V2_PRODUCTION_ARTIFACT_KEY = "post-phase-13-round-four-production-result-v1"
V2_PRODUCTION_FINGERPRINT_KEY = "post-phase-13-round-four-production-fingerprint-v1"
V2_ROUND_ONE_LEGACY_SEARCH_KEY = "phase-12-round-1-search"
V2_ROUND_ONE_SEARCH_KEY = "phase-13-round-1-search"
V2_PRODUCTION_POLICY_IDENTITY = "researchassistant-v2-post-phase-13-round-four-production-v2"
V2_DEEP_ANALYSIS_BACKFILL_LEGACY_ARTIFACT_KEY = "phase-12-deep-analysis-backfill-v1"
V2_MANDATORY_DOWNSTREAM_CALL_RESERVE = 8
V2_ROUND_THREE_COMPLETE_WORKLOAD_CALL_RESERVE = 8


def _read_v2_payload(
    path: str | Path | Connection,
    run_id: UUID,
    artifact_key: str,
) -> str | None:
    try:
        if isinstance(path, Connection):
            artifact = read_v2_artifact(path, run_id, artifact_key)
        else:
            with open_read_only_store(path) as store:
                artifact = read_v2_artifact(store.connection, run_id, artifact_key)
    except KeyError:
        return None
    return artifact.payload_json


def _json_list_count(payload: str, field_name: str) -> int:
    value = json.loads(payload).get(field_name, ())
    return len(value) if isinstance(value, list) else 0


def _empty_v2_run_diagnostics(
    configured_providers: tuple[DiscoveryProvider, ...],
) -> V2RunDiagnostics:
    return V2RunDiagnostics(
        configured_providers=configured_providers,
        provider_outcomes=tuple(
            V2ProviderRunDiagnostics(provider=provider) for provider in configured_providers
        ),
    )


def configured_v2_providers(
    path: str | Path | Connection,
    run_id: UUID,
) -> tuple[DiscoveryProvider, ...]:
    """Read the configured discovery lanes from the immutable v2 fingerprint."""
    payload = _read_v2_payload(path, run_id, V2_PRODUCTION_FINGERPRINT_KEY)
    if payload is None:
        payload = _read_v2_payload(path, run_id, V2_PRODUCTION_PHASE13_FINGERPRINT_KEY)
    if payload is None:
        payload = _read_v2_payload(path, run_id, V2_PRODUCTION_LEGACY_FINGERPRINT_KEY)
    if payload is None:
        return ()
    fingerprint = V2ProductionFingerprint.model_validate_json(payload)
    encoded = json.loads(fingerprint.canonical_payload_json)
    providers = encoded.get("providers")
    if not isinstance(providers, list) or not providers:
        return ()
    return tuple(dict.fromkeys(DiscoveryProvider(provider) for provider in providers))


def build_v2_run_diagnostics(
    path: str | Path | Connection,
    run_id: UUID,
    configured_providers: tuple[DiscoveryProvider, ...],
    final_output: V2FinalResearchOutput | None = None,
) -> V2RunDiagnostics:
    """Reconstruct persisted v2 execution facts for both new and historical runs."""
    providers = list(dict.fromkeys(configured_providers))
    dispatch_states = query_dispatch_states(path, run_id)
    counters: dict[DiscoveryProvider, dict[str, int]] = {
        provider: {
            "query_attempts": 0,
            "non_empty_queries": 0,
            "empty_queries": 0,
            "timeout_queries": 0,
            "failed_queries": 0,
            "search_results": 0,
            "graph_actions": 0,
            "blocked_queries": 0,
            "unknown_queries": 0,
        }
        for provider in providers
    }

    def ensure_provider(provider: DiscoveryProvider) -> dict[str, int]:
        if provider not in counters:
            providers.append(provider)
            counters[provider] = {
                "query_attempts": 0,
                "non_empty_queries": 0,
                "empty_queries": 0,
                "timeout_queries": 0,
                "failed_queries": 0,
                "search_results": 0,
                "graph_actions": 0,
                "blocked_queries": 0,
                "unknown_queries": 0,
            }
        return counters[provider]

    def record_search(
        provider: DiscoveryProvider,
        succeeded: bool,
        result_count: int,
        failure_code: str | None,
        operation_id: UUID | None = None,
    ) -> None:
        provider_counts = ensure_provider(provider)
        state = dispatch_states.get(operation_id)
        if state == "blocked":
            provider_counts["blocked_queries"] += 1
            return
        provider_counts["query_attempts"] += 1
        provider_counts["search_results"] += result_count
        if state == "unknown":
            provider_counts["unknown_queries"] += 1
            return
        if succeeded:
            provider_counts["non_empty_queries" if result_count else "empty_queries"] += 1
        elif failure_code == SearchFailureCode.EMPTY_RESULTS.value:
            provider_counts["empty_queries"] += 1
        elif failure_code == SearchFailureCode.TIMEOUT.value:
            provider_counts["timeout_queries"] += 1
        else:
            provider_counts["failed_queries"] += 1

    def record_graph_action(provider: DiscoveryProvider, result_count: int) -> None:
        provider_counts = ensure_provider(provider)
        provider_counts["graph_actions"] += 1
        provider_counts["search_results"] += result_count

    round_one_payload = _read_v2_payload(path, run_id, V2_ROUND_ONE_SEARCH_KEY)
    if round_one_payload is not None:
        round_one = V2RoundOneSearchResult.model_validate_json(round_one_payload)
        for outcome in round_one.outcomes:
            record_search(
                outcome.query.provider,
                outcome.succeeded,
                len(outcome.results),
                outcome.failure_code,
                outcome.query.compiled_query.artifact_id if outcome.query.compiled_query else None,
            )
    for round_number in (2, 3, 4):
        search_payload = _read_v2_payload(
            path,
            run_id,
            (
                "post-phase-13-round-4-search-results-v1"
                if round_number == 4
                else f"phase-7-round-{round_number}-search-results"
            ),
        )
        if search_payload is None:
            continue
        search_result = V2AdaptiveSearchResults.model_validate_json(search_payload)
        for outcome in search_result.outcomes:
            if outcome.query.graph_action is not None:
                record_graph_action(outcome.query.provider, len(outcome.results))
            else:
                record_search(
                    outcome.query.provider,
                    outcome.succeeded,
                    len(outcome.results),
                    outcome.failure_code,
                    outcome.query.compiled_query.artifact_id
                    if outcome.query.compiled_query
                    else None,
                )

    cluster_providers: dict[UUID, tuple[DiscoveryProvider, ...]] = {}
    for round_number in (1, 2, 3, 4):
        discovery_key = (
            V2_SCOUT_ARTIFACT_KEY
            if round_number == 1
            else "post-phase-13-round-4-discovery-scout-v1"
            if round_number == 4
            else f"phase-7-round-{round_number}-discovery-scout"
        )
        discovery_payload = _read_v2_payload(path, run_id, discovery_key)
        if discovery_payload is None:
            continue
        discovery = V2DiscoveryScoutOutput.model_validate_json(discovery_payload)
        for cluster in discovery.clusters:
            cluster_providers[cluster.cluster_id] = tuple(
                dict.fromkeys(reference.provider for reference in cluster.provider_references)
            )

    acquisition_attempts = 0
    acquired_snapshot_ids: set[UUID] = set()
    survived_snapshot_ids: set[UUID] = set()
    surviving_by_provider: dict[DiscoveryProvider, set[UUID]] = {
        provider: set() for provider in providers
    }
    for round_number in (1, 2, 3, 4):
        acquisition_key = (
            V2_ACQUISITION_PROBE_ARTIFACT_KEY
            if round_number == 1
            else "post-phase-13-round-4-acquisition-probe-v1"
            if round_number == 4
            else f"phase-7-round-{round_number}-acquisition-probe"
        )
        acquisition_payload = _read_v2_payload(path, run_id, acquisition_key)
        if acquisition_payload is None:
            continue
        acquisition = V2AcquisitionProbeOutput.model_validate_json(acquisition_payload)
        acquisition_attempts += len(acquisition.attempts)
        for source in acquisition.acquisitions:
            acquired_snapshot_ids.add(source.snapshot.snapshot_id)
        for survivor in acquisition.survivors:
            survived_snapshot_ids.add(survivor.snapshot_id)
            for provider in cluster_providers.get(survivor.cluster_id, ()):
                surviving_by_provider.setdefault(provider, set()).add(survivor.snapshot_id)

    queue_payload = _read_v2_payload(path, run_id, V2_SOURCE_SELECTION_COMPLETION_KEY)
    if queue_payload is None:
        queue_payload = _read_v2_payload(path, run_id, V2_SOURCE_SELECTION_LEGACY_COMPLETION_KEY)
    queued_sources = 0
    if queue_payload is not None:
        try:
            queue = V2SourceSelectionQueueResult.model_validate_json(queue_payload)
        except ValueError:
            queued_sources = _json_list_count(queue_payload, "queued_source_ids")
        else:
            queued_sources = len(queue.queued_source_ids)

    analyzed_sources = 0
    approved_records = 0
    backfill_payload = _read_v2_payload(path, run_id, V2_DEEP_ANALYSIS_BACKFILL_ARTIFACT_KEY)
    if backfill_payload is None:
        backfill_payload = _read_v2_payload(
            path, run_id, V2_DEEP_ANALYSIS_BACKFILL_LEGACY_ARTIFACT_KEY
        )
    if backfill_payload is not None:
        try:
            backfill = V2DeepAnalysisBackfillResult.model_validate_json(backfill_payload)
        except ValueError:
            backfill_json = json.loads(backfill_payload)
            executions = backfill_json.get("source_executions", ())
            admission = backfill_json.get("final_admission_result")
            reviewer = backfill_json.get("final_reviewer_result", {})
            admission_sources = (
                admission.get("source_results", ())
                if isinstance(admission, dict)
                else reviewer.get("source_results", ())
            )
            analyzed_sources = sum(
                isinstance(item, dict) and item.get("state") != "not_attempted"
                for item in executions
            )
            approved_records = sum(
                isinstance(item, dict)
                and (
                    item.get("evidence_record") is not None or item.get("ledger_record") is not None
                )
                for item in admission_sources
            )
            final_queue = backfill_json.get("final_queue_result", {})
            queued_ids = final_queue.get("queued_source_ids", ())
            if isinstance(queued_ids, list):
                queued_sources = len(queued_ids)
        else:
            analyzed_sources = sum(
                execution.state.value != "not_attempted" for execution in backfill.source_executions
            )
            approved_records = (
                sum(
                    item.evidence_record is not None
                    for item in backfill.final_admission_result.source_results
                )
                if backfill.final_admission_result is not None
                else sum(
                    item.ledger_record is not None
                    for item in (
                        backfill.final_reviewer_result.source_results
                        if backfill.final_reviewer_result
                        else ()
                    )
                )
            )
            queued_sources = len(backfill.final_queue_result.queued_source_ids)
    elif final_output is not None:
        analyzed_statuses = {
            V2ResultSourceStatus.RECOMMENDED_ANALYZED,
            V2ResultSourceStatus.RECOMMENDED_ANALYZER_ADMITTED,
            V2ResultSourceStatus.RECOMMENDED_ANALYZER_REJECTED,
            V2ResultSourceStatus.RECOMMENDED_ANALYZER_FAILED,
            V2ResultSourceStatus.SURVIVING_ANALYZED,
            V2ResultSourceStatus.SURVIVING_ANALYZER_ADMITTED,
            V2ResultSourceStatus.SURVIVING_ANALYZER_REJECTED,
            V2ResultSourceStatus.SURVIVING_ANALYZER_FAILED,
        }
        analyzed_sources = sum(
            source.status in analyzed_statuses for source in final_output.all_surviving_sources
        )
        approved_records = sum(
            len(source.ledger_claim_ids) for source in final_output.all_surviving_sources
        )
    else:
        checkpoint_payload = _read_v2_payload(path, run_id, CHECKPOINT_KEY)
        if checkpoint_payload is not None:
            checkpoint = V2EvidenceCheckpoint.model_validate_json(checkpoint_payload)
            if checkpoint.run_id != run_id:
                raise ValueError("evidence checkpoint belongs to another run")
            analyzed_sources = len({wave.source_id for wave in checkpoint.waves})
            queued_sources = max(queued_sources, analyzed_sources)
            # Preliminary assessments have not passed final evidence admission.
            # Preserve zero approved records until that separate stage succeeds.

    provider_outcomes = tuple(
        V2ProviderRunDiagnostics(
            provider=provider,
            query_attempts=counters[provider]["query_attempts"],
            non_empty_queries=counters[provider]["non_empty_queries"],
            empty_queries=counters[provider]["empty_queries"],
            timeout_queries=counters[provider]["timeout_queries"],
            failed_queries=counters[provider]["failed_queries"],
            search_results=counters[provider]["search_results"],
            surviving_sources=len(surviving_by_provider.get(provider, set())),
            graph_actions=counters[provider]["graph_actions"] or None,
            blocked_queries=counters[provider]["blocked_queries"] or None,
            unknown_queries=counters[provider]["unknown_queries"] or None,
        )
        for provider in providers
    )
    return V2RunDiagnostics(
        configured_providers=tuple(providers),
        provider_outcomes=provider_outcomes,
        search_attempts=sum(item.query_attempts for item in provider_outcomes),
        search_results=sum(item.search_results for item in provider_outcomes),
        acquisition_attempts=acquisition_attempts,
        sources_acquired=len(acquired_snapshot_ids),
        sources_survived_probe=len(survived_snapshot_ids),
        sources_queued_for_analysis=queued_sources,
        sources_analyzed=analyzed_sources,
        approved_evidence_records=approved_records,
        graph_actions=sum(item.graph_actions or 0 for item in provider_outcomes) or None,
    )


def build_v2_run_diagnostics_or_empty(
    path: str | Path | Connection,
    run_id: UUID,
    configured_providers: tuple[DiscoveryProvider, ...],
    final_output: V2FinalResearchOutput | None = None,
) -> V2RunDiagnostics:
    """Keep observability failures from replacing the authoritative terminal result."""
    try:
        return build_v2_run_diagnostics(path, run_id, configured_providers, final_output)
    except Exception:
        return _empty_v2_run_diagnostics(configured_providers)


def infer_v2_stage(
    path: str | Path | Connection,
    run_id: UUID,
    current_stage: Stage,
    final_output_present: bool,
) -> Stage:
    """Recover a useful stage for v2 artifacts written before stage persistence existed."""
    if current_stage is not Stage.CLAIM_PLANNER:
        return current_stage
    if final_output_present or any(
        _read_v2_payload(path, run_id, artifact_key) is not None
        for artifact_key in (
            V2_FINAL_OUTPUT_ARTIFACT_KEY,
            V2_FINAL_OUTPUT_PHASE13_ARTIFACT_KEY,
            V2_FINAL_OUTPUT_LEGACY_ARTIFACT_KEY,
        )
    ):
        return Stage.FINAL_RENDERER_VALIDATOR
    for artifact_key, stage in (
        (V2_DEEP_ANALYSIS_BACKFILL_ARTIFACT_KEY, Stage.SYNTHESIS),
        (V2_DEEP_ANALYSIS_BACKFILL_LEGACY_ARTIFACT_KEY, Stage.SYNTHESIS),
        ("phase-10-reviewer-ledger", Stage.REVIEW),
        (V2_EXTRACTION_ARTIFACT_KEY, Stage.DEEP_ANALYSIS),
        ("phase-12-exact-extraction", Stage.DEEP_ANALYSIS),
        (V2_SOURCE_SELECTION_COMPLETION_KEY, Stage.SOURCE_SELECTION),
        (V2_SOURCE_SELECTION_LEGACY_COMPLETION_KEY, Stage.SOURCE_SELECTION),
        ("phase-7-adaptive-search-completion", Stage.ADAPTIVE_SEARCH),
        ("phase-6-gap-analysis", Stage.GAP_ANALYSIS),
        (V2_ACQUISITION_PROBE_ARTIFACT_KEY, Stage.ACQUISITION),
        (V2_SCOUT_ARTIFACT_KEY, Stage.DISCOVERY),
        (V2_ROUND_ONE_SEARCH_KEY, Stage.DISCOVERY),
        (V2_ROUND_ONE_LEGACY_SEARCH_KEY, Stage.DISCOVERY),
    ):
        if _read_v2_payload(path, run_id, artifact_key) is not None:
            return stage
    return current_stage


def _format_no_approved_evidence_failure(
    deep_analysis: V2DeepAnalysisBackfillResult,
) -> str:
    """Explain why deep analysis produced no analyzer-admitted evidence."""
    attempted_count = sum(
        execution.state.value != "not_attempted" for execution in deep_analysis.source_executions
    )
    details: list[str] = []
    seen: set[str] = set()
    for execution in deep_analysis.source_executions:
        if execution.failure_reason is None:
            continue
        detail = (
            f"Source {execution.source_id} [{execution.state.value}]: {execution.failure_reason}"
        )
        if detail not in seen:
            details.append(detail)
            seen.add(detail)
    for reason in deep_analysis.terminal_reasons:
        if reason not in seen:
            details.append(reason)
            seen.add(reason)
    summary = (
        "v2 produced no analyzer-admitted evidence records. "
        f"Attempted sources: {attempted_count}; admitted sources: 0."
    )
    if details:
        summary += " Failures: " + " | ".join(details)
    return summary[:2000]


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("v2 production timestamps must be timezone-aware")
    return value


class V2ProductionState(StrEnum):
    RELEASED = "released"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class V2RoundOneSearchOutcome(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: V2RoundOneSearchQuery
    succeeded: bool
    results: tuple[SearchResult, ...] = ()
    failure_code: str | None = None
    failure_message: str | None = None

    @model_validator(mode="after")
    def validate_outcome(self) -> V2RoundOneSearchOutcome:
        if self.succeeded:
            if self.failure_code is not None or self.failure_message is not None:
                raise ValueError("successful search cannot carry a failure")
        elif self.results or self.failure_code is None or self.failure_message is None:
            raise ValueError("failed search requires paired failure fields and no results")
        return self


class V2RoundOneSearchResult(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    outcomes: tuple[V2RoundOneSearchOutcome, ...]
    completed_at: datetime

    _completed_at_is_aware = field_validator("completed_at")(_aware)


class V2ProductionFingerprint(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    canonical_payload_json: str = Field(min_length=1)
    policy_identity: str = V2_PRODUCTION_POLICY_IDENTITY
    created_at: datetime

    _created_at_is_aware = field_validator("created_at")(_aware)


class V2ProductionPipelineResult(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    db_path: str = Field(min_length=1)
    raw_claim: str = Field(min_length=1)
    state: V2ProductionState
    current_stage: Stage = Stage.CLAIM_PLANNER
    final_output: V2FinalResearchOutput | None = None
    failure_reason: str | None = None
    diagnostics: V2RunDiagnostics | None = None
    budget: V2BudgetSnapshot
    completed_at: datetime

    _completed_at_is_aware = field_validator("completed_at")(_aware)

    @model_validator(mode="after")
    def validate_terminal_shape(self) -> V2ProductionPipelineResult:
        if self.state is V2ProductionState.RELEASED:
            if self.final_output is None or not self.final_output.release_validation.valid:
                raise ValueError("released v2 production results require valid final output")
            if self.failure_reason is not None:
                raise ValueError("released v2 production results cannot carry a failure")
        elif self.failure_reason is None:
            raise ValueError("unreleased v2 production results require a reason")
        return self


def _validate_saved_terminal_result(
    path: str, result: V2ProductionPipelineResult, run_id: UUID, raw_claim: str
) -> None:
    """Check saved release identity before returning or reasserting terminal state."""
    manifest = read_run(path, run_id)
    if result.run_id != run_id:
        raise ValueError("saved production result differs from its requested run")
    if result.raw_claim != raw_claim or result.raw_claim != manifest.raw_claim:
        raise ValueError("cross-claim v2 resume is forbidden")
    if result.final_output is not None:
        validate_saved_output(result.final_output, run_id, manifest)


def v2_cancellation_requested(db_path: str | Path, run_id: UUID) -> bool:
    """Read the persisted cooperative-cancellation flag for one v2 run."""
    try:
        read_cancellation_request(str(Path(db_path).resolve()), run_id)
    except KeyError:
        return False
    return True


def _raise_if_v2_cancelled(callback: Callable[[], bool] | None) -> None:
    if _cancelled(callback):
        raise V2CancellationRequested("v2 cancellation was observed at an orchestration boundary")


@contextmanager
def _v2_database_lock(db_path: str | Path) -> Iterator[None]:
    """Serialize direct v2 callers with the live controller's database lock."""
    from researchassistant.storage.database_lock import database_lock

    with (
        database_lock(db_path, blocking=True),
        overlapping_database_writes(str(db_path)),
    ):
        yield


def _execution_identity(
    run_id: UUID,
    raw_claim: str,
    saved: RunIdentity | None,
    *,
    settings: V3Settings | None = None,
) -> RunIdentity:
    """Select the family and verify compatibility before dispatch."""
    requested = (
        V2PipelineIdentity()
        if settings is None
        else V3Run(
            pipeline_identity="researchassistant-v3",
            policy_identity="researchassistant-v3-run-v1",
            run_id=run_id,
            raw_claim=raw_claim,
            settings=settings,
            executable=repository_identity(),
        )
    )
    require_compatible_identity(requested, saved)
    return requested


@contextmanager
def _v3_run_scope(
    path: Path,
    run_id: UUID,
    raw_claim: str,
    settings: V3Settings,
    clock: Callable[[], datetime],
    *,
    database_lock_owned: bool = False,
) -> Iterator[V3Run]:
    """Keep the same lock through preparation and owned work."""
    from researchassistant.storage.database_lock import retained_database_lock

    retained = retained_database_lock(path) if database_lock_owned else nullcontext()
    with retained, _v2_database_lock(path):
        saved = v3_transactions.saved_identity(path, run_id, requesting_v3=True)
        value = _execution_identity(run_id, raw_claim, saved, settings=settings)
        if not isinstance(value, V3Run):
            raise IncompatibleRun("expected fresh V3 identity")
        if saved is None:
            init_db(str(path))
        with v3_transactions.active_run(path, value, create_at=clock() if saved is None else None):
            if saved is not None:
                checkpoint = v3_transactions.read_checkpoint(path, run_id)
                if (
                    checkpoint.identity == value
                    and checkpoint.release
                    and checkpoint.release.publication
                ):
                    v3_transactions.restore_terminal(path, value)
                if checkpoint.identity != value or checkpoint.release is not None:
                    raise IncompatibleRun("changed or released V3 run")
                # The exclusive run lock proves no previous worker can still own
                # these starts. Retain their full exposure and never resend them.
                from researchassistant.providers.v3_budget import BudgetFinish, optional_followup

                if checkpoint.budget.blocking_unresolved:
                    with v3_transactions.budget_transaction(path, value) as (conn, replay):
                        for pid in tuple(replay.budget.inflight):
                            if replay.budget.starts[pid].quote.work.stage in {
                                "capture",
                                "resolve",
                            } or optional_followup(replay.budget.starts[pid].quote.work):
                                v3_transactions.publish(
                                    conn,
                                    replay,
                                    BudgetFinish(run=value.ref, physical_id=pid, state="unknown"),
                                    clock(),
                                )
                    checkpoint = v3_transactions.read_checkpoint(path, run_id)
                if checkpoint.uncertain or checkpoint.budget.blocking_unresolved:
                    raise IncompatibleRun("unresolved V3 transport requires reconciliation")
            yield value


@contextmanager
def _v3_budget_scope(
    path: Path,
    run_id: UUID,
    raw_claim: str,
    settings: V3Settings,
    clock: Callable[[], datetime],
    routing: V2RoutingConfig,
    cancelled: Callable[[], bool] | None = None,
    *,
    database_lock_owned: bool = False,
) -> Iterator[RunBudget]:
    """Keep one scheduler and accounting owner until workers drain."""
    from researchassistant.research.v3_settings import resolved_stage_routes

    if settings.routes != resolved_stage_routes(routing):
        raise IncompatibleRun("budget routing differs from frozen settings")
    with _v3_run_scope(
        path,
        run_id,
        raw_claim,
        settings,
        clock,
        database_lock_owned=database_lock_owned,
    ) as identity:
        scheduler = RunScheduler(cancelled)
        budget = RunBudget(path, identity, routing, scheduler, clock)
        with live_scheduler(path, run_id, scheduler):
            try:
                yield budget
            finally:
                scheduler.stop_admission()
                budget.retrieval.close()


@contextmanager
def _v3_round_scope(
    budget: RunBudget,
    *,
    planner: LLMProvider,
    director: LLMProvider,
    search: LLMProvider,
    opportunities: Callable[[Checkpoint], Opportunities],
) -> Iterator[RoundCoordinator]:
    """Inject only inside _v3_budget_scope so the existing lock outlives every worker."""

    owner = RoundCoordinator(budget, planner, director, search, opportunities)
    try:
        yield owner
    finally:
        owner.close()


def run_v3_production_pipeline(
    raw_claim: str,
    *,
    db_path: str | Path,
    run_id: UUID,
    directions: ResearchDirections,
    controls: ResearchControls,
    preferences: V3InterfaceSettings,
    factory: V2ProductionFactoryConfig,
    bundle: V2ProductionProviderBundle,
    citation_credentials: Mapping[str, str] | None = None,
    cancellation_requested: Callable[[], bool] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    _database_lock_owned: bool = False,
) -> Checkpoint:
    """Run the product policy with bounded local capture and no raw page retention."""
    from researchassistant.contracts.v3_rounds import V3RoundLimits

    if not isinstance(factory.routing.stage_models, V3StageModelSelections):
        raise IncompatibleRun("fresh V3 requires the seven V3 model routes")
    limits = V3RoundLimits()
    # A failed fetch consumes an attempt without producing a usable source.
    # Allow two attempts per target across the run, without increasing source targets.
    target_sources = min(
        limits.survivors_per_run,
        6 * len(directions.enabled_directions) * controls.sources_per_stance_per_round,
    )
    from researchassistant.contracts.v3_run import V3Run
    from researchassistant.research.v3_product_config import ACADEMIC_PROVIDERS, academic_budgets

    academic_credentials = dict(citation_credentials or {})
    if factory.openalex:
        academic_credentials.setdefault(
            "OPENALEX_API_KEY", factory.openalex.api_key.get_secret_value()
        )
    saved = v3_transactions.saved_identity(Path(db_path), run_id, requesting_v3=True)
    if isinstance(saved, V3Run):
        # A resumed run keeps its original acquisition allowances.
        academic = tuple(
            b
            for b in saved.settings.budgets.acquisition_budgets
            if b.provider in ACADEMIC_PROVIDERS
        )
    else:
        academic = academic_budgets(academic_credentials, target_sources)
    return _run_v3_production(
        raw_claim,
        db_path=Path(db_path),
        run_id=run_id,
        directions=directions,
        controls=controls,
        preferences=preferences,
        factory=factory,
        bundle=bundle,
        retention_allowlist=frozenset(),
        acquisition_budgets=(
            V3ProviderBudget(
                provider=factory.wigolo.provider_name,
                max_requests=2 * target_sources,
                max_cost_usd=Decimal(0),
            ),
            *academic,
        ),
        cancellation_requested=cancellation_requested,
        clock=clock,
        _database_lock_owned=_database_lock_owned,
        normalized_pages=True,
        citation_credentials=academic_credentials,
    )


def _run_v3_production(
    raw_claim: str,
    *,
    db_path: Path,
    run_id: UUID,
    directions: ResearchDirections,
    controls: ResearchControls,
    preferences: V3InterfaceSettings,
    factory: V2ProductionFactoryConfig,
    bundle: V2ProductionProviderBundle,
    retention_allowlist: frozenset[str],
    acquisition_budgets: tuple[V3ProviderBudget, ...],
    normalized_pages: bool = False,
    citation_credentials: Mapping[str, str] | None = None,
    cancellation_requested: Callable[[], bool] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    _database_lock_owned: bool = False,
) -> Checkpoint:
    """Execute one shared journal-owned pipeline under the selected capture policy."""
    from researchassistant.agents.v3_search import Capacity
    from researchassistant.contracts.v3_transition import (
        ActionDone,
        SearchAction,
        Stopping,
    )
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.firecrawl import FirecrawlAcquisitionAdapter
    from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
    from researchassistant.research.v3_capacity import (
        capture_work,
        downstream_blocker,
        opportunities,
        production_capacity,
    )
    from researchassistant.research.v3_link_flow import pursue_sources
    from researchassistant.research.v3_pages import PageResult
    from researchassistant.research.v3_product_config import compose_product_v3_settings
    from researchassistant.research.v3_source_flow import SourceFlow
    from researchassistant.storage.v3_projection import validated

    if (
        not isinstance(factory.wigolo, CaptureConfig)
        or type(bundle.wigolo) is not WigoloAcquisitionAdapter
        or factory.crossref_enabled
        or bundle.crossref_resolver is not None
    ):
        raise IncompatibleRun("V3 requires local capture without Crossref enrichment")
    if bool(preferences.firecrawlMaxCostUsd and Decimal(preferences.firecrawlMaxCostUsd)) != (
        factory.firecrawl is not None and bundle.firecrawl is not None
    ):
        raise IncompatibleRun("Firecrawl configuration differs from the approved budget")
    if (
        not normalized_pages
        and not {f"discovery.{p.value}" for p in factory.discovery_providers} <= retention_allowlist
    ):
        raise IncompatibleRun("exact discovery replay requires explicit retention permission")
    settings = compose_product_v3_settings(
        directions=directions,
        controls=controls,
        preferences=preferences,
        factory=factory,
        bundle=bundle,
        capture=factory.wigolo,
        retention_allowlist=retention_allowlist,
        acquisition_budgets=acquisition_budgets,
        normalized_pages=normalized_pages,
    )

    def cancelled() -> bool:
        return _cancelled(cancellation_requested) or v2_cancellation_requested(db_path, run_id)

    with _v3_budget_scope(
        db_path,
        run_id,
        raw_claim,
        settings,
        clock,
        factory.routing,
        cancelled,
        database_lock_owned=_database_lock_owned,
    ) as budget:
        _set_run_state(
            str(db_path),
            run_id,
            RunStatus.RUNNING,
            Stage.DISCOVERY,
            clock,
            active_v3=True,
        )

        def capacity(cp: Checkpoint) -> Capacity:
            return production_capacity(budget, cp, bundle.wigolo)

        def frontier(cp: Checkpoint) -> Opportunities:
            current = opportunities(cp, affordable=False)
            # Owned pending work must be allowed to drain. Any new plan still
            # passes the complete serialized admission check by its owner.
            blocker = None
            if current.productive and not current.pending and current.round_number < 6:
                blocker = downstream_blocker(budget, cp, capacity(cp))
            return current.model_copy(
                update={"affordable": blocker is None, "blocked_resource": blocker}
            )

        try:
            with _v3_round_scope(
                budget,
                planner=bundle.llm,
                director=bundle.llm,
                search=bundle.llm,
                opportunities=frontier,
            ) as owner:
                fallback = None
                if factory.firecrawl is not None:
                    if not isinstance(bundle.firecrawl, FirecrawlAcquisitionAdapter):
                        raise IncompatibleRun("Firecrawl adapter differs from its configuration")
                    fallback = V3FirecrawlAdapter(
                        bundle.wigolo, bundle.firecrawl, factory.firecrawl
                    )
                flow = SourceFlow(
                    owner,
                    bundle.llm,
                    lambda: bundle.llm,
                    bundle.wigolo,
                    lambda action, index, request: capture_work(
                        budget, bundle.wigolo, action, index, request
                    ),
                    fallback=fallback,
                    academic_credentials=citation_credentials,
                )

                def process(search: SearchAction, page: PageResult) -> ActionDone:
                    result = flow.process_page(search, page, capacity=60)
                    if settings.expansion_permissions.seed_expansion_enabled:
                        # Keep the parent action open until its linked work settles.
                        # Graph services remain outside this local-only composition.
                        pursue_sources(owner, flow, result.source_ids, citation_credentials or {})
                    return ActionDone(action_id=search.action.action_id, outcome=result.outcome)

                def process_collection(
                    pages: tuple[tuple[SearchAction, PageResult], ...],
                ) -> ActionDone:
                    result = flow.process_pages(pages, capacity=60)
                    if settings.expansion_permissions.seed_expansion_enabled:
                        pursue_sources(owner, flow, result.source_ids, citation_credentials or {})
                    return ActionDone(
                        action_id=pages[0][0].action.action_id, outcome=result.outcome
                    )

                settlement = owner.drive(
                    capacity,
                    bundle.search_providers,
                    process,
                    linked_sources=flow,
                    process_pages=process_collection,
                )
                cp = owner.director.checkpoint()
                if (
                    settlement is not None
                    and settlement.reason not in {"unknown", "cancelled", "invalid", "failure"}
                    and validated(cp).evidence
                ):
                    from researchassistant.storage.v3_release import ReviewBlocked

                    try:
                        owner.release()
                    except ReviewBlocked:
                        # Preserve the checked source inventory. Only an actual
                        # publication can mark this run completed.
                        cp = owner.director.checkpoint()
                        if cp.release:
                            raise
                cp = owner.director.checkpoint()

        except V2CancellationRequested:
            # Worker executors have drained before the manifest becomes terminal.
            _set_run_state(
                str(db_path),
                run_id,
                RunStatus.CANCELLED,
                Stage.DISCOVERY,
                clock,
                active_v3=True,
            )
            raise
        except Exception as exc:
            # The executors have joined. Keep completed publication authoritative
            # even if a later inspection failed, and never clear unknown exposure.
            from researchassistant.research.v3_failure import (
                V3ExecutionError,
                failure_detail,
                record_failure_state,
            )

            current = read_run(str(db_path), run_id)
            if current.status is RunStatus.RUNNING:
                try:
                    detail, cancellation_cleanup = record_failure_state(budget, exc)
                except Exception:
                    # A storage failure must never replace the original failure.
                    detail = failure_detail(exc)
                    cancellation_cleanup = False
                _set_run_state(
                    str(db_path),
                    run_id,
                    RunStatus.CANCELLED if cancellation_cleanup else RunStatus.FAILED,
                    Stage.DISCOVERY,
                    clock,
                    active_v3=True,
                )
                raise V3ExecutionError(detail) from None
            raise
        if not cp.release:
            stop = next((event for event in cp.rounds if isinstance(event, Stopping)), None)
            if stop is not None:
                status = (
                    RunStatus.CANCELLED
                    if stop.reason == "cancelled"
                    else RunStatus.FAILED
                    if cp.budget.blocking_unresolved
                    or stop.reason in {"unknown", "invalid", "failure"}
                    else RunStatus.BLOCKED
                )
                _set_run_state(str(db_path), run_id, status, Stage.DISCOVERY, clock, active_v3=True)
        return cp


# Compatibility for existing offline callers that explicitly authorize raw replay.
_run_injected_v3_production = _run_v3_production


def run_v2_production_pipeline(
    raw_claim: str,
    *,
    db_path: str | Path,
    directions: ResearchDirections,
    discovery_providers: tuple[DiscoveryProvider, ...],
    search_providers: Mapping[DiscoveryProvider, SearchProvider],
    wigolo_provider: ScraperProvider | None,
    llm_provider: LLMProvider,
    routing_config: V2RoutingConfig,
    ceilings: V2RunCeilings | None = None,
    firecrawl_provider: ScraperProvider | None = None,
    crossref_resolver: Callable[[str], CrossrefIdentityMetadata] | None = None,
    run_id: UUID | None = None,
    provider_policy_fingerprint: str = "injected-provider-policy-v1",
    query_modes: Mapping[DiscoveryProvider, SearchMode] | None = None,
    legacy_query_planning: bool = False,
    discovery_policy: V2MetadataDiscoveryPolicy | None = None,
    research_controls: ResearchControls | None = None,
    cancellation_requested: Callable[[], bool] | None = None,
    clock: Callable[[], datetime] | None = None,
    capture_slots: int = DEFAULT_CAPTURE_SLOTS,
    _database_lock_owned: bool = False,
) -> V2ProductionPipelineResult:
    """Run v2 under one database-scoped lock, unless the live controller owns it."""
    if isinstance(getattr(routing_config, "stage_models", None), V3StageModelSelections):
        raise IncompatibleRun("V3 model routes cannot execute in the V2 production pipeline")
    if _database_lock_owned:
        from researchassistant.storage.database_lock import retained_database_lock

        with retained_database_lock(db_path), overlapping_database_writes(str(db_path)):
            return _run_v2_production_pipeline(
                raw_claim,
                db_path=db_path,
                directions=directions,
                discovery_providers=discovery_providers,
                search_providers=search_providers,
                wigolo_provider=wigolo_provider,
                llm_provider=llm_provider,
                routing_config=routing_config,
                ceilings=ceilings,
                firecrawl_provider=firecrawl_provider,
                crossref_resolver=crossref_resolver,
                run_id=run_id,
                provider_policy_fingerprint=provider_policy_fingerprint,
                query_modes=query_modes,
                discovery_policy=discovery_policy,
                legacy_query_planning=legacy_query_planning,
                research_controls=research_controls,
                cancellation_requested=cancellation_requested,
                clock=clock,
                capture_slots=capture_slots,
            )
    with _v2_database_lock(db_path):
        return _run_v2_production_pipeline(
            raw_claim,
            db_path=db_path,
            directions=directions,
            discovery_providers=discovery_providers,
            search_providers=search_providers,
            wigolo_provider=wigolo_provider,
            llm_provider=llm_provider,
            routing_config=routing_config,
            ceilings=ceilings,
            firecrawl_provider=firecrawl_provider,
            crossref_resolver=crossref_resolver,
            run_id=run_id,
            provider_policy_fingerprint=provider_policy_fingerprint,
            query_modes=query_modes,
            legacy_query_planning=legacy_query_planning,
            discovery_policy=discovery_policy,
            research_controls=research_controls,
            cancellation_requested=cancellation_requested,
            clock=clock,
            capture_slots=capture_slots,
        )


def _run_v2_production_pipeline(
    raw_claim: str,
    *,
    db_path: str | Path,
    directions: ResearchDirections,
    discovery_providers: tuple[DiscoveryProvider, ...],
    search_providers: Mapping[DiscoveryProvider, SearchProvider],
    wigolo_provider: ScraperProvider | None,
    llm_provider: LLMProvider,
    routing_config: V2RoutingConfig,
    ceilings: V2RunCeilings | None = None,
    firecrawl_provider: ScraperProvider | None = None,
    crossref_resolver: Callable[[str], CrossrefIdentityMetadata] | None = None,
    run_id: UUID | None = None,
    provider_policy_fingerprint: str = "injected-provider-policy-v1",
    query_modes: Mapping[DiscoveryProvider, SearchMode] | None = None,
    legacy_query_planning: bool = False,
    discovery_policy: V2MetadataDiscoveryPolicy | None = None,
    research_controls: ResearchControls | None = None,
    cancellation_requested: Callable[[], bool] | None = None,
    clock: Callable[[], datetime] | None = None,
    capture_slots: int = DEFAULT_CAPTURE_SLOTS,
) -> V2ProductionPipelineResult:
    """Run or resume the complete v2 path under one physical-call/token authority."""
    if research_controls is not None:
        if legacy_query_planning:
            raise ValueError("product discovery settings require a fresh run")
        policy, modes = resolve_product_discovery(research_controls, discovery_providers)
        if discovery_policy is not None and discovery_policy != policy:
            raise ValueError("product controls conflict with explicit discovery policy")
        if query_modes is not None and dict(query_modes) != modes:
            raise ValueError("product controls conflict with explicit query modes")
        discovery_policy, query_modes = policy, modes
    resolved_ceilings = ceilings or V2RunCeilings()
    if not raw_claim or raw_claim != raw_claim.strip():
        raise ValueError("fresh v2 claim must be non-empty without surrounding whitespace")
    if not discovery_providers or len(set(discovery_providers)) != len(discovery_providers):
        raise ValueError("fresh v2 discovery providers must be a unique non-empty tuple")
    if any(provider not in search_providers for provider in discovery_providers):
        raise ValueError("every enabled discovery provider requires an explicit adapter")
    now = clock or _utc_now
    resolved_run_id = run_id or uuid4()
    path = str(Path(db_path).resolve())

    if run_id is not None:
        saved = v3_transactions.saved_identity(Path(path), resolved_run_id, requesting_v3=False)
        _execution_identity(resolved_run_id, raw_claim, saved)

    # Completed prior-policy runs are immutable historical results. Read them before
    # creating or validating the post-Phase-13 identity.
    init_db(path)
    try:
        legacy_terminal = read_v2_artifact(path, resolved_run_id, V2_PRODUCTION_LEGACY_ARTIFACT_KEY)
    except KeyError:
        legacy_terminal = None
    if legacy_terminal is not None:
        if research_controls is not None:
            raise ValueError(
                "historical policy cannot resume with product settings; start a new run"
            )
        result = V2ProductionPipelineResult.model_validate_json(legacy_terminal.payload_json)
        _validate_saved_terminal_result(path, result, resolved_run_id, raw_claim)
        return result.model_copy(update={"db_path": path})
    try:
        phase13_terminal = read_v2_artifact(
            path, resolved_run_id, V2_PRODUCTION_PHASE13_ARTIFACT_KEY
        )
    except KeyError:
        phase13_terminal = None
    if phase13_terminal is not None:
        if research_controls is not None:
            raise ValueError(
                "historical policy cannot resume with product settings; start a new run"
            )
        result = V2ProductionPipelineResult.model_validate_json(phase13_terminal.payload_json)
        _validate_saved_terminal_result(path, result, resolved_run_id, raw_claim)
        return result.model_copy(update={"db_path": path})

    try:
        discovery_binding = read_discovery_binding(path, resolved_run_id)
    except KeyError:
        discovery_binding = None
    if legacy_query_planning and discovery_binding is not None:
        raise ValueError(
            "existing discovery binding requires fresh query planning; use a new run ID"
        )

    def effective_cancellation_requested() -> bool:
        return _cancelled(cancellation_requested) or v2_cancellation_requested(
            path, resolved_run_id
        )

    if research_controls is not None and discovery_binding is not None:
        if discovery_binding.policy != discovery_policy:
            raise ValueError("Discovery settings changed; start a new run.")
    _prepare_identity(path, resolved_run_id, raw_claim, routing_config, now)
    if not legacy_query_planning:
        try:
            completed = read_v2_artifact(path, resolved_run_id, V2_PRODUCTION_ARTIFACT_KEY)
        except KeyError:
            completed = None
        if completed is None or discovery_binding is not None:
            freeze_query_execution(
                path,
                resolved_run_id,
                raw_claim,
                directions,
                discovery_providers,
                now,
                query_modes=query_modes,
                provider_configuration_fingerprint=provider_policy_fingerprint,
                provider_budgets=query_provider_budgets(
                    discovery_providers,
                    search_providers,
                    query_modes,
                    discovery_policy=discovery_policy,
                    request_limits=research_controls.provider_request_limits
                    if research_controls
                    else None,
                ),
                discovery_policy=discovery_policy,
            )
    fingerprint = _production_fingerprint(
        resolved_run_id,
        directions,
        discovery_providers,
        resolved_ceilings,
        routing_config,
        provider_policy_fingerprint,
        _aware(now()),
        research_controls=research_controls,
    )
    _persist_or_validate_fingerprint(path, fingerprint)
    try:
        stored = read_v2_artifact(path, resolved_run_id, V2_PRODUCTION_ARTIFACT_KEY)
    except KeyError:
        stored = None
    if stored is not None:
        result = V2ProductionPipelineResult.model_validate_json(stored.payload_json)
        _validate_saved_terminal_result(path, result, resolved_run_id, raw_claim)
        _persist_terminal(path, result, now)
        return result.model_copy(update={"db_path": path})

    budgeted_llm = BudgetedV2LLMProvider(
        db_path=path,
        run_id=resolved_run_id,
        provider=llm_provider,
        routing_config=routing_config,
        ceilings=resolved_ceilings,
        cancellation_requested=effective_cancellation_requested,
        clock=now,
    )
    current_stage = Stage.CLAIM_PLANNER
    try:
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        _raise_if_v2_cancelled(effective_cancellation_requested)
        planner = run_v2_initial_planner(
            raw_claim,
            db_path=path,
            directions=directions,
            discovery_providers=discovery_providers,
            llm_provider=budgeted_llm,
            routing_config=routing_config,
            run_id=resolved_run_id,
            query_modes=dict(query_modes or {}),
            legacy_prompt=legacy_query_planning,
            discovery_policy=discovery_policy,
            provider_configuration_fingerprint=provider_policy_fingerprint,
            clock=now,
        ).planner_output
        _raise_if_v2_cancelled(effective_cancellation_requested)
        current_stage = Stage.DISCOVERY
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        round_one_search: V2RoundOneSearchResult | None = None

        def execute_search(
            first_pass: FirstPass | None,
            cancelled: Callable[[], bool],
        ) -> V2RoundOneSearchResult:
            return _run_round_one_search(
                path,
                planner.searches,
                search_providers,
                cancelled,
                now,
                first_pass,
            )

        def search_responses(search: V2RoundOneSearchResult) -> DiscoveryResponses:
            return tuple(
                V2DiscoveryResponse(query=item.query, results=item.results)
                for item in search.outcomes
                if item.succeeded
            )

        def scout_pool(
            responses: DiscoveryResponses,
            on_batch: ScoutHandoff | None,
            cancelled: Callable[[], bool],
            first_pass_only: bool,
            first_pass: V2DiscoveryScoutRunResult | None,
        ) -> V2DiscoveryScoutRunResult:
            _raise_if_v2_cancelled(cancelled)
            return run_v2_discovery_and_scout(
                db_path=path,
                planner_output=planner,
                responses=responses,
                llm_provider=budgeted_llm,
                routing_config=routing_config,
                budget_snapshot=budgeted_llm.snapshot,
                clock=now,
                crossref_resolver=crossref_resolver,
                cancellation_requested=cancelled,
                on_batch=on_batch,
                first_pass_only=first_pass_only,
                first_pass=first_pass,
            )

        def discover(
            on_batch: ScoutHandoff | None,
            cancelled: Callable[[], bool],
        ) -> V2DiscoveryScoutRunResult:
            nonlocal round_one_search
            round_one_search, output = scout_during_search(
                execute=execute_search,
                responses=search_responses,
                scout=scout_pool,
                on_batch=on_batch,
                cancelled=cancelled,
                progressive=progressive,
            )
            return output

        current_stage = Stage.DISCOVERY
        policy = discovery_policy or V2MetadataDiscoveryPolicy()
        acquisition_policy = (
            production_capture_policy(
                path,
                resolved_run_id,
                V2_ACQUISITION_PROBE_ARTIFACT_KEY,
                policy.max_acquisition_per_round,
            )
            if not legacy_query_planning
            else None
        )
        asserted_components = tuple(
            x.claim_component
            for x in planner.claim_coverage_focus
            if x.claim_component in raw_claim
        )
        slots = (
            bind_capture_overlap(
                path,
                resolved_run_id,
                V2_ACQUISITION_PROBE_ARTIFACT_KEY,
                capture_slots,
                now,
            )
            if uses_claim_ranking(path, resolved_run_id)
            else None
        )

        progressive = slots is not None and supports_progressive_overlap(
            path, resolved_run_id, V2_ACQUISITION_PROBE_ARTIFACT_KEY
        )
        gap_future: Future[V2GapAnalysisOutput] | None = None

        def initial_gap_input(
            discovery: V2DiscoveryScoutOutput,
            acquisition: V2AcquisitionProbeOutput,
            early: V2EvidenceCheckpoint | None,
            pending: tuple[UUID, ...] = (),
        ) -> V2GapAnalysisInput:
            snapshot = budgeted_llm.snapshot()
            return build_v2_gap_analysis_input(
                planner_output=planner,
                discovery_output=discovery,
                acquisition_output=acquisition,
                remaining_budget=V2GapBudgetState(
                    model_calls_remaining=snapshot.physical_calls_remaining,
                    tokens_remaining=snapshot.tokens_remaining,
                    cost_remaining_usd=snapshot.cost_remaining_usd,
                ),
            ).model_copy(
                update={
                    "assessed_source_findings": early.findings if early else (),
                    "outstanding_capture_source_ids": pending,
                }
            )

        def analyze_gap(gap_input: V2GapAnalysisInput) -> V2GapAnalysisOutput:
            return run_v2_gap_analysis(
                db_path=path,
                gap_input=gap_input,
                llm_provider=budgeted_llm,
                routing_config=routing_config,
                clock=now,
            )

        def acquisition_stage() -> None:
            nonlocal current_stage
            current_stage = Stage.ACQUISITION
            _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)

        acquisition_one = None

        def settle_acquisition(
            discovery: V2DiscoveryScoutOutput,
            captures: dict[UUID, V2AcquisitionProbeOutput] | None = None,
        ) -> None:
            nonlocal acquisition_one, current_stage
            acquisition_one = run_v2_acquisition_probe(
                db_path=path,
                discovery_output=discovery,
                exact_claim=raw_claim,
                asserted_components=asserted_components,
                policy=acquisition_policy,
                completed_captures=captures,
                wigolo_provider=wigolo_provider,
                firecrawl_provider=firecrawl_provider,
                cancellation_requested=effective_cancellation_requested,
                clock=now,
            ).output
            if gap_future is None and not legacy_query_planning and acquisition_one.survivors:
                current_stage = Stage.DEEP_ANALYSIS
                _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)

        checkpoint = None
        if slots is not None and acquisition_policy is not None:
            overlap = CaptureOverlap(
                scheduler=budgeted_llm.scheduler,
                path=path,
                run_id=resolved_run_id,
                artifact_key=V2_ACQUISITION_PROBE_ARTIFACT_KEY,
                policy=acquisition_policy,
                exact_claim=raw_claim,
                asserted_components=asserted_components,
                target_gaps=(),
                direction_target=getattr(policy, "sources_per_direction_per_round", None),
                capture_slots=slots,
                primary=wigolo_provider,
                fallback=firecrawl_provider,
                cancellation_requested=effective_cancellation_requested,
                clock=now,
                early=EarlyAssessment(
                    path=path,
                    run_id=resolved_run_id,
                    exact_claim=raw_claim,
                    llm=budgeted_llm,
                    routing=routing_config,
                    call_ceiling=resolved_ceilings.max_physical_calls,
                    protected_calls=V2_MANDATORY_DOWNSTREAM_CALL_RESERVE,
                    clock=now,
                ),
            )
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="initial-gap") as gap_worker:

                def start_gap(
                    discovery: V2DiscoveryScoutOutput,
                    captures: dict[UUID, V2AcquisitionProbeOutput],
                    pending: tuple[UUID, ...],
                    early: V2EvidenceCheckpoint,
                ) -> None:
                    nonlocal gap_future, current_stage
                    if not pending and acquisition_one is not None:
                        # Preserve the ordinary complete-round input shape.
                        candidate = initial_gap_input(discovery, acquisition_one, early)
                    else:
                        ordered = dict.fromkeys(
                            [wave.source_id for wave in early.waves]
                            + [cluster.cluster_id for cluster in discovery.clusters]
                        )
                        ready = tuple(
                            captures[source_id] for source_id in ordered if source_id in captures
                        )
                        candidate = initial_gap_input(
                            discovery,
                            V2AcquisitionProbeOutput(
                                run_id=discovery.run_id,
                                directions=discovery.directions,
                                acquisitions=tuple(
                                    x for result in ready for x in result.acquisitions
                                ),
                                probes=tuple(x for result in ready for x in result.probes),
                                survivors=tuple(x for result in ready for x in result.survivors),
                                attempts=tuple(x for result in ready for x in result.attempts),
                                policy_identity=acquisition_policy.policy_identity,
                                completed_at=now(),
                            ),
                            early,
                            pending,
                        )
                    key = "phase-6-initial-gap-overlap-input-v1"
                    saved = _read_v2_payload(path, resolved_run_id, key)
                    if saved is None:
                        gap_input = candidate
                        insert_v2_artifact(path, key, gap_input, now())
                    else:
                        gap_input = V2GapAnalysisInput.model_validate_json(saved)
                        if (
                            gap_input.run_id != candidate.run_id
                            or gap_input.exact_claim != candidate.exact_claim
                            or gap_input.assessed_source_findings
                            != candidate.assessed_source_findings
                        ):
                            raise ValueError(
                                "initial Gap handoff differs from its early checkpoint"
                            )
                    current_stage = Stage.GAP_ANALYSIS
                    _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
                    gap_future = gap_worker.submit(copy_context().run, analyze_gap, gap_input)

                discovered, _captures, checkpoint = overlap.run(
                    discover,
                    on_scout_finished=acquisition_stage,
                    on_capture_settled=settle_acquisition,
                    on_early_settled=start_gap if progressive else None,
                )
        else:
            discovered = discover(None, effective_cancellation_requested)
        discovery_one = discovered.output
        _raise_if_v2_cancelled(effective_cancellation_requested)
        if not discovery_one.items:
            assert round_one_search is not None
            if not any(outcome.succeeded for outcome in round_one_search.outcomes):
                raise ValueError(
                    "No source candidates were found because all Round-1 search requests failed. "
                    "Review provider failures and start a fresh run."
                )
            raise ValueError(
                "No source candidates were found in the completed Round-1 search results."
            )
        if acquisition_one is None:
            acquisition_stage()
            settle_acquisition(discovery_one)
        assert acquisition_one is not None
        _raise_if_v2_cancelled(effective_cancellation_requested)
        if checkpoint is None and not legacy_query_planning and acquisition_one.survivors:
            snapshot = budgeted_llm.snapshot()
            checkpoint = assess_initial_sources(
                db_path=path,
                exact_claim=raw_claim,
                discovery=discovery_one,
                acquisition=acquisition_one,
                llm_provider=budgeted_llm,
                routing_config=routing_config,
                clock=now,
                cancellation_requested=effective_cancellation_requested,
                budget=V2DeepAnalysisBudget(
                    physical_call_ceiling=resolved_ceilings.max_physical_calls,
                    physical_calls_used=snapshot.physical_calls_used,
                    tokens_remaining=snapshot.tokens_remaining,
                    cost_remaining_usd=snapshot.cost_remaining_usd,
                ),
            )
        if gap_future is None:
            current_stage = Stage.GAP_ANALYSIS
            _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
            gap_one = analyze_gap(initial_gap_input(discovery_one, acquisition_one, checkpoint))
        else:
            gap_one = gap_future.result()
        deferred_initial_gap_ids = pending_capture_gap_ids(gap_one, acquisition_one)
        reconciled_gap_input = (
            initial_gap_input(discovery_one, acquisition_one, checkpoint)
            if gap_one.input.outstanding_capture_source_ids
            else None
        )
        _raise_if_v2_cancelled(effective_cancellation_requested)
        current_stage = Stage.ADAPTIVE_SEARCH
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        adaptive_budget = _adaptive_budget(budgeted_llm.snapshot(), routing_config)
        continuation = run_v2_adaptive_search_continuation(
            db_path=path,
            initial_plan=planner,
            query_modes=query_modes,
            legacy_prompt=legacy_query_planning,
            round_one_discovery=discovery_one,
            round_one_acquisition=acquisition_one,
            round_one_gap=gap_one,
            search_providers=search_providers,
            llm_provider=budgeted_llm,
            routing_config=routing_config,
            wigolo_provider=wigolo_provider,
            firecrawl_provider=firecrawl_provider,
            crossref_resolver=crossref_resolver,
            budget=adaptive_budget,
            budget_snapshot=lambda: _adaptive_budget(budgeted_llm.snapshot(), routing_config),
            cancellation_requested=effective_cancellation_requested,
            deferred_initial_gap_ids=deferred_initial_gap_ids,
            completed_initial_context=reconciled_gap_input,
            clock=now,
        )
        if continuation.stopping_decision.stop_code is V2AdaptiveStopCode.CANCELLED:
            return _cancel(
                path,
                resolved_run_id,
                raw_claim,
                budgeted_llm,
                current_stage,
                discovery_providers,
                now,
            )
        _raise_if_v2_cancelled(effective_cancellation_requested)
        round_four_gap = None
        try:
            read_v2_artifact(path, resolved_run_id, V2_POST13_ROUND_FOUR_COMPLETION_KEY)
            # A completed Round 4 belongs before selection only for an older
            # in-flight run. Fresh post-analysis Round 4 has the initial
            # admission checkpoint already saved and must replay after it.
            try:
                read_v2_artifact(path, resolved_run_id, V2_EVIDENCE_ADMISSION_ARTIFACT_KEY)
            except KeyError:
                round_four_precompleted = True
            else:
                round_four_precompleted = False
        except KeyError:
            round_four_precompleted = False
        if (
            (legacy_query_planning or round_four_precompleted)
            and continuation.stopping_decision.completed_rounds == 3
            and continuation.rounds
            and continuation.rounds[-1].round_number == 3
            and continuation.rounds[-1].status is V2AdaptiveRoundStatus.COMPLETED
        ):
            round_three_discoveries, round_three_acquisitions, _round_three_gaps = (
                _completed_round_artifacts(
                    path,
                    resolved_run_id,
                    continuation,
                    discovery_one,
                    acquisition_one,
                    gap_one,
                )
            )
            round_four = run_v2_round_four_continuation(
                db_path=path,
                initial_plan=planner,
                continuation=continuation,
                discovery_outputs=round_three_discoveries,
                acquisition_outputs=round_three_acquisitions,
                search_providers=search_providers,
                llm_provider=budgeted_llm,
                routing_config=routing_config,
                wigolo_provider=wigolo_provider,
                firecrawl_provider=firecrawl_provider,
                crossref_resolver=crossref_resolver,
                budget=_adaptive_budget(budgeted_llm.snapshot(), routing_config),
                budget_snapshot=lambda: _adaptive_budget(budgeted_llm.snapshot(), routing_config),
                cancellation_requested=effective_cancellation_requested,
                clock=now,
            )
            if (
                round_four.governor_decision.reason_code.value == "cancelled"
                or round_four.continuation.stopping_decision.stop_code
                is V2AdaptiveStopCode.CANCELLED
            ):
                return _cancel(
                    path,
                    resolved_run_id,
                    raw_claim,
                    budgeted_llm,
                    current_stage,
                    discovery_providers,
                    now,
                )
            continuation = round_four.continuation
            round_four_gap = round_four.post_round_three_gap
        claim_ranking = uses_claim_ranking(path, resolved_run_id)
        retained_snapshots = {
            entry.survivor.cluster_id: entry.survivor.snapshot_id
            for entry in continuation.merged_survivors.sources
        }
        early_snapshots = {
            source.cluster_id: source.snapshot.snapshot_id
            for source in acquisition_one.acquisitions
        }
        prior_waves = tuple(
            wave
            for wave in (checkpoint.waves if checkpoint else ())
            if retained_snapshots.get(wave.source_id) == early_snapshots[wave.source_id]
        )
        if (
            budgeted_llm.snapshot().physical_calls_remaining < V2_MANDATORY_DOWNSTREAM_CALL_RESERVE
            and not prior_waves
        ):
            raise V2BudgetExceededError(
                "v2 downstream reserve cannot cover selection, extraction, analysis, and admission"
            )
        discoveries, acquisitions, gaps = _completed_round_artifacts(
            path,
            resolved_run_id,
            continuation,
            discovery_one,
            acquisition_one,
            gap_one,
        )
        if round_four_gap is not None:
            gaps = (*gaps, round_four_gap)
        if not continuation.merged_survivors.sources:
            raise ValueError("no source survived acquisition and deterministic Probe")
        current_stage = Stage.SOURCE_SELECTION
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        _raise_if_v2_cancelled(effective_cancellation_requested)
        if not legacy_query_planning:
            identity_key = (
                "retained-paper-identity-v2" if claim_ranking else "retained-paper-identity-v1"
            )
            try:
                saved_identity = read_v2_artifact(path, resolved_run_id, identity_key)
            except KeyError:
                identity_recorded_at = now()
            else:
                identity_recorded_at = saved_identity.created_at
            insert_v2_artifact(
                path,
                identity_key,
                V2PaperIdentityAudit(
                    run_id=resolved_run_id,
                    policy=identity_key,
                    groups=tuple(
                        ConfirmedPaperGroup(
                            canonical_source_id=source.survivor.cluster_id,
                            doi=source.paper_locations[0].doi,
                            locations=source.paper_locations,
                        )
                        for source in continuation.merged_survivors.sources
                        if source.paper_locations
                    ),
                ),
                identity_recorded_at,
            )
        selection_input = build_v2_source_selection_input(
            exact_claim=raw_claim,
            merged_survivors=continuation.merged_survivors,
            discovery_outputs=discoveries,
            acquisition_outputs=acquisitions,
            gap_outputs=gaps,
            claim_aware=not legacy_query_planning,
            compact_model_view=not legacy_query_planning,
            asserted_components=tuple(
                x.claim_component
                for x in planner.claim_coverage_focus
                if x.claim_component in raw_claim
            ),
            metadata_ranking_outputs=tuple(
                V2MetadataRankingArtifact.model_validate_json(
                    read_v2_artifact(
                        path, resolved_run_id, f"phase-3-metadata-ranking-round-{index}"
                    ).payload_json
                )
                for index, output in enumerate(discoveries, 1)
                if output.items and not legacy_query_planning
            ),
        )
        before_selection = budgeted_llm.snapshot()
        selection = run_v2_source_selection_and_queue(
            db_path=path,
            selection_input=selection_input,
            llm_provider=budgeted_llm,
            routing_config=routing_config,
            budget=V2DeepAnalysisBudget(
                physical_call_ceiling=resolved_ceilings.max_physical_calls,
                physical_calls_used=before_selection.physical_calls_used,
                tokens_remaining=before_selection.tokens_remaining,
                cost_remaining_usd=before_selection.cost_remaining_usd,
            ),
            clock=now,
        ).result
        _raise_if_v2_cancelled(effective_cancellation_requested)
        if not selection.queued_source_ids and not prior_waves:
            reason = (
                selection.limiting_reason.value
                if selection.limiting_reason is not None
                else "unknown"
            )
            raise V2BudgetExceededError(
                "v2 deep-analysis queue is empty; budget reservation blocked all "
                f"surviving sources ({reason}). Increase the cost, token, or call ceiling."
            )
        current_stage = Stage.DEEP_ANALYSIS
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        _raise_if_v2_cancelled(effective_cancellation_requested)
        deep_analysis = run_v2_deep_analysis_with_backfill(
            db_path=path,
            queue_result=selection,
            discovery_outputs=discoveries,
            acquisition_outputs=acquisitions,
            llm_provider=budgeted_llm,
            routing_config=routing_config,
            cancellation_requested=effective_cancellation_requested,
            clock=now,
            prior_waves=prior_waves,
            gap_outputs=gaps,
        )
        _raise_if_v2_cancelled(effective_cancellation_requested)
        current_stage = Stage.EVIDENCE_ADMISSION
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        admission = deep_analysis.final_admission_result
        if admission is None:
            raise ValueError("fresh v2 deep analysis did not produce an evidence admission result")
        if not legacy_query_planning:
            post_analysis = run_v2_post_analysis_round(
                db_path=path,
                initial_plan=planner,
                continuation=continuation,
                admission=admission,
                discoveries=discoveries,
                acquisitions=acquisitions,
                gaps=gaps,
                completed_initial_context=reconciled_gap_input,
                deferred_initial_gap_ids=deferred_initial_gap_ids,
                search_providers=search_providers,
                llm_provider=budgeted_llm,
                routing_config=routing_config,
                wigolo_provider=wigolo_provider,
                firecrawl_provider=firecrawl_provider,
                crossref_resolver=crossref_resolver,
                # Initial analysis is complete and finalization is deterministic.
                # The follow-up gate reserves its own complete new-source workload.
                budget_snapshot=lambda: _adaptive_budget(
                    budgeted_llm.snapshot(),
                    routing_config,
                    mandatory_downstream_call_reserve=0,
                ),
                deep_budget_snapshot=lambda: V2DeepAnalysisBudget(
                    physical_call_ceiling=resolved_ceilings.max_physical_calls,
                    physical_calls_used=budgeted_llm.snapshot().physical_calls_used,
                    tokens_remaining=budgeted_llm.snapshot().tokens_remaining,
                    cost_remaining_usd=budgeted_llm.snapshot().cost_remaining_usd,
                ),
                cancellation_requested=effective_cancellation_requested,
                clock=now,
                query_modes=query_modes,
            )
            continuation = post_analysis.continuation
            admission = post_analysis.admission
            round_four_gap = post_analysis.round_four_gap or round_four_gap
        approved_records = tuple(
            item for item in admission.source_results if item.evidence_record is not None
        )
        if not approved_records:
            raise ValueError(_format_no_approved_evidence_failure(deep_analysis))
        current_stage = Stage.SYNTHESIS
        _set_run_state(path, resolved_run_id, RunStatus.RUNNING, current_stage, now)
        _raise_if_v2_cancelled(effective_cancellation_requested)
        reconciliation = (
            reconcile_post_round_three_gaps(
                db_path=path,
                post_round_three_gap=round_four_gap,
                admission_result=admission,
                clock=now,
            )
            if round_four_gap is not None
            else None
        )
        final = run_v2_final_research_output(
            db_path=path,
            admission_result=admission,
            continuation=continuation,
            gap_reconciliation=reconciliation,
            llm_provider=budgeted_llm,
            routing_config=routing_config,
            clock=now,
        ).final_output
        _raise_if_v2_cancelled(effective_cancellation_requested)
        current_stage = Stage.FINAL_RENDERER_VALIDATOR
        state = (
            V2ProductionState.RELEASED
            if final.release_validation.valid
            else V2ProductionState.BLOCKED
        )
        reason = None if state is V2ProductionState.RELEASED else "release integrity blocked output"
        result = V2ProductionPipelineResult(
            run_id=resolved_run_id,
            db_path=path,
            raw_claim=raw_claim,
            state=state,
            current_stage=current_stage,
            final_output=final,
            failure_reason=reason,
            diagnostics=build_v2_run_diagnostics_or_empty(
                path,
                resolved_run_id,
                discovery_providers,
                final_output=final,
            ),
            budget=budgeted_llm.snapshot(),
            completed_at=_aware(now()),
        )
        _persist_terminal(path, result, now)
        return result
    except V2CancellationRequested:
        return _cancel(
            path,
            resolved_run_id,
            raw_claim,
            budgeted_llm,
            current_stage,
            discovery_providers,
            now,
        )
    except Exception as exc:
        result = V2ProductionPipelineResult(
            run_id=resolved_run_id,
            db_path=path,
            raw_claim=raw_claim,
            state=V2ProductionState.FAILED,
            current_stage=current_stage,
            failure_reason=f"{type(exc).__name__}: {exc}"[:2000],
            diagnostics=build_v2_run_diagnostics_or_empty(
                path, resolved_run_id, discovery_providers
            ),
            budget=budgeted_llm.snapshot(),
            completed_at=_aware(now()),
        )
        _persist_terminal(path, result, now)
        return result


def _prepare_identity(
    path: str,
    run_id: UUID,
    raw_claim: str,
    routing: V2RoutingConfig,
    clock: Callable[[], datetime],
) -> None:
    init_db(path)
    timestamp = _aware(clock())
    try:
        manifest = read_run(path, run_id)
    except KeyError:
        insert_run(
            path,
            RunManifest(
                run_id=run_id,
                status=RunStatus.PLANNED,
                raw_claim=raw_claim,
                current_stage=Stage.CLAIM_PLANNER,
                created_at=timestamp,
                updated_at=timestamp,
            ),
        )
    else:
        if manifest.raw_claim != raw_claim:
            raise ValueError("cross-claim v2 resume is forbidden")
    insert_v2_pipeline_identity(path, run_id, V2PipelineIdentity(), timestamp)
    contract = routing.contract(run_id, timestamp)
    try:
        existing = read_provider_run_contract(path, run_id)
    except KeyError:
        insert_provider_run_contract(path, contract)
    else:
        if existing.fingerprint_sha256 != contract.fingerprint_sha256:
            raise ValueError("cross-version v2 resume is forbidden; use a new run ID")


def _production_fingerprint(
    run_id: UUID,
    directions: ResearchDirections,
    providers: tuple[DiscoveryProvider, ...],
    ceilings: V2RunCeilings,
    routing: V2RoutingConfig,
    provider_policy_fingerprint: str,
    created_at: datetime,
    research_controls: ResearchControls | None = None,
) -> V2ProductionFingerprint:
    payload = {
        "policy": V2_PRODUCTION_POLICY_IDENTITY,
        "directions": directions.model_dump(mode="json"),
        "providers": [provider.value for provider in providers],
        "ceilings": ceilings.model_dump(mode="json"),
        "routing_contract": routing.fingerprint_payload(legacy_query_planning=True),
        "provider_policy_fingerprint": provider_policy_fingerprint,
        "semantic_policy": _semantic_policy_payload(),
        "round_limit": 4,
        "round_four_policy": "researchassistant-v2-post-phase-13-round-four-v1",
        "final_output_contract": "researchassistant-v2-post-phase-13-round-four-final-output-v1",
    }
    if research_controls is not None:
        payload["research_controls"] = research_controls.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return V2ProductionFingerprint(
        run_id=run_id,
        sha256=hashlib.sha256(canonical.encode()).hexdigest(),
        canonical_payload_json=canonical,
        created_at=created_at,
    )


def _semantic_policy_payload() -> dict[str, object]:
    prompt_hashes = {
        name: hashlib.sha256(prompt_resource(name).read_bytes()).hexdigest()
        for name in (
            "v2_initial_planner.md",
            "v2_scout.md",
            "v2_evidence_analyst.md",
            "v2_evidence_analyst_v9.md",
            "gap_analysis.md",
            "search_agent.md",
        )
    }
    # Frozen historical schema fingerprint (c942070). Fresh preview schemas/prompts
    # are versioned separately in the exact discovery binding; old identities retain meaning.
    return {
        "acquisition_probe_policy": V2_ACQUISITION_PROBE_POLICY_IDENTITY,
        "deep_analysis_queue_policy": (
            "researchassistant-v2-phase-13-deep-analysis-queue-analyzer-admission-v1"
        ),
        "deep_analysis_backfill_policy": V2_DEEP_ANALYSIS_BACKFILL_POLICY_IDENTITY,
        "deep_analysis_source_token_cap": V2_DEEP_ANALYSIS_SOURCE_TOKEN_CAP,
        "deep_analysis_source_physical_call_cap": V2_DEEP_ANALYSIS_SOURCE_PHYSICAL_CALL_CAP,
        "deep_analysis_workload": {
            "extractor_logical_calls": 1,
            "analyst_logical_calls": 1,
            "reviewer_logical_calls": 0,
            "synthesizer_logical_calls": 0,
            "attempts_per_logical_operation": {
                "extractor": 2,
                "analyst": 1,
                "reviewer": 0,
                "synthesizer": 0,
            },
        },
        "synthesis_assembly": V2_DETERMINISTIC_SYNTHESIZER_VERSION,
        "custom_prompt_hashes": prompt_hashes,
        "schema_sha256": "e11186232face4ad4b0b1f8378b8910fbd35763fd7d0e57b1c9b2e6fa842d7e7",
        "evidence_policy": EVIDENCE_POLICY_VERSION,
        "extraction_policy": V2_EXTRACTION_POLICY_IDENTITY,
        "sentence_segmentation_policy": FRESH_SENTENCE_SEGMENTATION_POLICY,
        "quote_context_filter_policy": FRESH_QUOTE_CONTEXT_FILTER_VERSION,
        "post_analysis_evidence_policy": V2_POST_ANALYSIS_ASSESSMENT_POLICY,
        "evidence_admission_policy": V2_EVIDENCE_ADMISSION_POLICY_IDENTITY,
        "evidence_analyst_policy": V2_EVIDENCE_ANALYST_POLICY_IDENTITY,
        "final_output_policy": V2_FINAL_OUTPUT_POLICY_IDENTITY,
        "release_validator": V2_FINAL_VALIDATOR_CONFIG_VERSION,
        "research_governor": DEFAULT_RESEARCH_GOVERNOR_POLICY.model_dump(mode="json"),
        "downstream_call_reserve": V2_MANDATORY_DOWNSTREAM_CALL_RESERVE,
        "round_three_workload_call_reserve": V2_ROUND_THREE_COMPLETE_WORKLOAD_CALL_RESERVE,
    }


def _persist_or_validate_fingerprint(path: str, fingerprint: V2ProductionFingerprint) -> None:
    try:
        stored = read_v2_artifact(path, fingerprint.run_id, V2_PRODUCTION_FINGERPRINT_KEY)
    except KeyError:
        insert_v2_artifact(
            path,
            V2_PRODUCTION_FINGERPRINT_KEY,
            fingerprint,
            fingerprint.created_at,
        )
        return
    existing = V2ProductionFingerprint.model_validate_json(stored.payload_json)
    if existing.sha256 != fingerprint.sha256:
        raise ValueError("v2 production policy fingerprint changed; use a new run ID")


def _run_round_one_search(
    path: str,
    queries: tuple[V2RoundOneSearchQuery, ...],
    providers: Mapping[DiscoveryProvider, SearchProvider],
    cancellation_requested: Callable[[], bool] | None,
    clock: Callable[[], datetime],
    on_first_pass: FirstPass | None = None,
) -> V2RoundOneSearchResult:
    run_id = queries[0].run_id
    try:
        stored = read_v2_artifact(path, run_id, V2_ROUND_ONE_SEARCH_KEY)
    except KeyError:
        stored = None

    def publish(rows: tuple[tuple[V2RoundOneSearchQuery, SearchResponse], ...]) -> None:
        if on_first_pass is not None and rows:
            on_first_pass(
                tuple(
                    V2DiscoveryResponse(query=query, results=tuple(response.results))
                    for query, response in rows
                )
            )

    if stored is not None:
        if on_first_pass is not None:
            publish(read_query_first_pass(path, queries) or ())
        return V2RoundOneSearchResult.model_validate_json(stored.payload_json)
    outcomes: list[V2RoundOneSearchOutcome] = []
    for query, response in execute_query_round(
        queries,
        path=path,
        providers=providers,
        clock=clock,
        cancellation_requested=cancellation_requested,
        on_first_pass=publish if on_first_pass is not None else None,
    ):
        if isinstance(response, SearchResponse):
            outcomes.append(
                V2RoundOneSearchOutcome(
                    query=query,
                    succeeded=True,
                    results=tuple(response.results),
                )
            )
        else:
            outcomes.append(
                V2RoundOneSearchOutcome(
                    query=query,
                    succeeded=False,
                    failure_code=response.code.value,
                    failure_message=str(response) or response.code.value,
                )
            )
    result = V2RoundOneSearchResult(
        run_id=run_id,
        outcomes=tuple(outcomes),
        completed_at=_aware(clock()),
    )
    insert_v2_artifact(path, V2_ROUND_ONE_SEARCH_KEY, result, result.completed_at)
    return result


def _adaptive_budget(
    snapshot: V2BudgetSnapshot,
    routing_config: V2RoutingConfig,
    *,
    mandatory_downstream_call_reserve: int = V2_MANDATORY_DOWNSTREAM_CALL_RESERVE,
) -> V2AdaptiveBudgetState:
    preflight = routing_config.preflight()
    downstream_reservations = tuple(
        preflight.reserve(stage, 1) for stage, _route in preflight.routing
    )
    protected_tokens = mandatory_downstream_call_reserve * max(
        item.reserved_tokens for item in downstream_reservations
    )
    protected_cost = mandatory_downstream_call_reserve * max(
        (item.reserved_cost_usd for item in downstream_reservations), default=0
    )
    downstream_fits = (
        snapshot.physical_calls_remaining
        > mandatory_downstream_call_reserve + V2_ROUND_THREE_COMPLETE_WORKLOAD_CALL_RESERVE
    )
    return V2AdaptiveBudgetState(
        model_calls_remaining=snapshot.physical_calls_remaining,
        tokens_remaining=snapshot.tokens_remaining,
        cost_remaining_usd=snapshot.cost_remaining_usd,
        protected_downstream_model_calls=mandatory_downstream_call_reserve,
        protected_downstream_tokens=protected_tokens,
        protected_downstream_cost_usd=protected_cost,
        round_three_complete_workload_reservable=downstream_fits,
    )


def _completed_round_artifacts(
    path: str,
    run_id: UUID,
    continuation: V2AdaptiveContinuationResult,
    discovery_one: V2DiscoveryScoutOutput,
    acquisition_one: V2AcquisitionProbeOutput,
    gap_one: V2GapAnalysisOutput,
) -> tuple[
    tuple[V2DiscoveryScoutOutput, ...],
    tuple[V2AcquisitionProbeOutput, ...],
    tuple[V2GapAnalysisOutput, ...],
]:
    discoveries = [discovery_one]
    acquisitions = [acquisition_one]
    gaps = [gap_one]
    for round_number in range(2, continuation.stopping_decision.completed_rounds + 1):
        suffix = (
            "post-phase-13-round-4-discovery-scout-v1"
            if round_number == 4
            else f"phase-7-round-{round_number}-discovery-scout"
        )
        discovery = read_v2_artifact(path, run_id, suffix)
        acquisition = read_v2_artifact(
            path,
            run_id,
            (
                "post-phase-13-round-4-acquisition-probe-v1"
                if round_number == 4
                else f"phase-7-round-{round_number}-acquisition-probe"
            ),
        )
        discoveries.append(V2DiscoveryScoutOutput.model_validate_json(discovery.payload_json))
        acquisitions.append(V2AcquisitionProbeOutput.model_validate_json(acquisition.payload_json))
        if round_number == 2:
            try:
                gap = read_v2_artifact(path, run_id, "phase-7-gap-analysis-after-round-2")
            except KeyError:
                continue
            gaps.append(V2GapAnalysisOutput.model_validate_json(gap.payload_json))
    return tuple(discoveries), tuple(acquisitions), tuple(gaps)


def _cancel(
    path: str,
    run_id: UUID,
    raw_claim: str,
    provider: BudgetedV2LLMProvider,
    current_stage: Stage,
    discovery_providers: tuple[DiscoveryProvider, ...],
    clock: Callable[[], datetime],
) -> V2ProductionPipelineResult:
    result = V2ProductionPipelineResult(
        run_id=run_id,
        db_path=path,
        raw_claim=raw_claim,
        state=V2ProductionState.CANCELLED,
        current_stage=current_stage,
        failure_reason="Cancellation was observed before another provider call started.",
        diagnostics=build_v2_run_diagnostics_or_empty(path, run_id, discovery_providers),
        budget=provider.snapshot(),
        completed_at=_aware(clock()),
    )
    _persist_terminal(path, result, clock)
    return result


def _persist_terminal(
    path: str,
    result: V2ProductionPipelineResult,
    clock: Callable[[], datetime],
) -> None:
    status = {
        V2ProductionState.RELEASED: RunStatus.COMPLETED,
        V2ProductionState.BLOCKED: RunStatus.BLOCKED,
        V2ProductionState.CANCELLED: RunStatus.CANCELLED,
        V2ProductionState.FAILED: RunStatus.FAILED,
    }[result.state]
    terminal_stage = (
        Stage.FINAL_RENDERER_VALIDATOR
        if result.state is V2ProductionState.RELEASED
        else result.current_stage
    )
    insert_v2_terminal_artifact(
        path,
        V2_PRODUCTION_ARTIFACT_KEY,
        result,
        result.completed_at,
        status,
        terminal_stage,
    )


def _set_run_state(
    path: str,
    run_id: UUID,
    status: RunStatus,
    stage: Stage,
    clock: Callable[[], datetime],
    *,
    active_v3: bool = False,
) -> None:
    current = read_run(path, run_id)
    timestamp = _aware(clock())
    persist = v3_transactions.update_active_run if active_v3 else update_run
    persist(
        path,
        current.model_copy(
            update={
                "status": status,
                "current_stage": stage,
                "updated_at": timestamp,
                "completed_at": (
                    timestamp
                    if status
                    in {
                        RunStatus.COMPLETED,
                        RunStatus.BLOCKED,
                        RunStatus.CANCELLED,
                        RunStatus.FAILED,
                    }
                    else None
                ),
            }
        ),
    )


def _cancelled(callback: Callable[[], bool] | None) -> bool:
    return bool(callback and callback())


def _utc_now() -> datetime:
    return datetime.now(UTC)
