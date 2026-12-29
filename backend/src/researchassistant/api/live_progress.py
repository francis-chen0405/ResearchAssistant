"""Persisted progress and budget projections for current and historical runs."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from sqlite3 import Connection
from typing import Literal
from uuid import UUID

from researchassistant.agents.v2_adaptive_search import V2PlanningAttempt
from researchassistant.agents.v2_discovery import V2_SCOUT_ARTIFACT_KEY
from researchassistant.agents.v2_evidence_analyst import (
    V2_EVIDENCE_ANALYST_SOURCE_ARTIFACT_PREFIX,
    V2_EVIDENCE_ANALYST_SOURCE_LEGACY_PREFIX,
)
from researchassistant.agents.v2_final_output import render_v2_final_output
from researchassistant.agents.v2_source_selection import (
    V2_SOURCE_SELECTION_COMPLETION_KEY,
    V2_SOURCE_SELECTION_LEGACY_COMPLETION_KEY,
)
from researchassistant.api.discovery_diagnostics import enrich_discovery_diagnostics
from researchassistant.api.live_contracts import (
    LiveClassification,
    LiveCostBasisCount,
    LiveModelUsageDetails,
    LiveRunSnapshot,
    LiveTokenCount,
    ResearchProgress,
    V3ResumeSettings,
)
from researchassistant.common.money import add_usd, nonnegative_difference_usd
from researchassistant.contracts.artifact_keys import V2_ACQUISITION_PROBE_ARTIFACT_KEY
from researchassistant.contracts.model_contracts import RunManifest
from researchassistant.contracts.models import (
    DEFAULT_RESEARCH_CONTROLS,
    DiscoveryProvider,
    ModelUsageCostBasis,
    ResearchControls,
    ResearchDirection,
    ResearchDirections,
    ResearchMode,
    RunStatus,
    Stage,
    StrictModel,
    V2AcquisitionProbeOutput,
    V2DiscoveryScoutOutput,
    V2EvidenceAnalystSourceResult,
    V2PersistedArtifact,
    V2ResultSource,
    V2ResultSourceStatus,
    V2RunDiagnostics,
    V2SourceSelectionQueueResult,
)
from researchassistant.contracts.provider_results import (
    ProviderPipelineResult,
    ProviderRunStatus,
)
from researchassistant.contracts.v3_settings import V3Settings
from researchassistant.platform_support.desktop_settings import CitationProvider
from researchassistant.providers.v2_budget import (
    V2BudgetSnapshot,
    V2RunCeilings,
    read_v2_physical_call_audit,
)
from researchassistant.research.v2_orchestrator import (
    V2_PRODUCTION_ARTIFACT_KEY,
    V2_PRODUCTION_FINGERPRINT_KEY,
    V2_PRODUCTION_LEGACY_FINGERPRINT_KEY,
    V2_PRODUCTION_PHASE13_FINGERPRINT_KEY,
    V2ProductionFingerprint,
    V2ProductionPipelineResult,
    V2ProductionState,
    build_v2_run_diagnostics_or_empty,
    configured_v2_providers,
    infer_v2_stage,
)
from researchassistant.runtime.application_runtime import CLIExitCode
from researchassistant.storage.store import (
    read_provider_run_contract,
    read_run,
    read_v2_artifact,
)
from researchassistant.storage.v3_transactions import (
    ActiveSnapshot,
    JournalSnapshot,
    replay_snapshot,
)


class V2LiveUsageSummary(StrictModel):
    """Exact known usage and conservative exposure from one physical-call audit."""

    physical_calls_used: int
    total_tokens: int | None
    total_cost_usd: Decimal | None
    known_token_subtotal: int
    known_cost_subtotal_usd: Decimal
    token_usage_complete: bool
    cost_usage_complete: bool
    conservative_reserved_tokens: int
    conservative_reserved_cost_usd: Decimal
    model_usage_details: LiveModelUsageDetails


def _live_token_count(subtotal: int, complete: bool) -> LiveTokenCount:
    return LiveTokenCount(
        total=subtotal if complete else None,
        known_subtotal=subtotal,
        complete=complete,
    )


def _read_first_v2_artifact(
    db_path: str | Path | Connection,
    run_id: UUID,
    artifact_keys: tuple[str, ...],
) -> V2PersistedArtifact:
    """Read the newest key first while preserving access to historical v2 artifacts."""
    for artifact_key in artifact_keys:
        try:
            return read_v2_artifact(db_path, run_id, artifact_key)
        except KeyError:
            continue
    raise KeyError(f"none of the v2 artifacts exist for run {run_id}: {artifact_keys}")


def exit_code_for_status(status: ProviderRunStatus) -> CLIExitCode:
    if status is ProviderRunStatus.RELEASED:
        return CLIExitCode.RELEASED
    if status is ProviderRunStatus.BLOCKED:
        return CLIExitCode.BLOCKED
    if status is ProviderRunStatus.FAILED:
        return CLIExitCode.FAILED
    if status is ProviderRunStatus.CANCELLED:
        return CLIExitCode.CANCELLED
    if status is ProviderRunStatus.RUNNING:
        return CLIExitCode.RUNNING
    raise ValueError(f"unsupported provider run status: {status!r}")


def _research_progress(
    result: ProviderPipelineResult,
    stance: Literal["supporting", "opposing"],
) -> ResearchProgress:
    if result.researcher_result is None:
        status = "running" if result.status is ProviderRunStatus.RUNNING else "not available"
        return ResearchProgress(
            stance=stance,
            status=status,
            model_attempts=0,
            retrieval_attempts=0,
            usable_snapshots=0,
            candidates=0,
        )
    side = getattr(result.researcher_result, stance)
    outcomes = side.retrieval_batch.outcomes if side.retrieval_batch is not None else ()
    usable = sum(1 for outcome in outcomes if outcome.snapshot_id is not None)
    stance_artifact_ids = {candidate.quote_block_id for candidate in side.candidates}
    if side.retrieval_batch is not None:
        stance_artifact_ids.update(
            snapshot.snapshot_id for snapshot in side.retrieval_batch.snapshots
        )
    attempts = sum(
        1
        for attempt in result.model_attempts
        if any(artifact_id in stance_artifact_ids for artifact_id in attempt.input_artifact_ids)
    )
    return ResearchProgress(
        stance=stance,
        status=side.status.value,
        model_attempts=attempts,
        retrieval_attempts=len(outcomes),
        usable_snapshots=usable,
        candidates=len(side.candidates),
    )


def _empty_progress(stance: Literal["supporting", "opposing"]) -> ResearchProgress:
    return ResearchProgress(
        stance=stance,
        status="not started",
        model_attempts=0,
        retrieval_attempts=0,
        usable_snapshots=0,
        candidates=0,
    )


def _v2_research_progress(
    sources: tuple[V2ResultSource, ...],
    stance: Literal["supporting", "opposing"],
    enabled: bool,
) -> ResearchProgress:
    direction = "support" if stance == "supporting" else "challenge"
    matching = tuple(source for source in sources if source.direction.value == direction)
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
    analyzed = sum(source.status in analyzed_statuses for source in matching)
    return ResearchProgress(
        stance=stance,
        status="completed" if enabled else "disabled",
        model_attempts=analyzed,
        retrieval_attempts=0,
        usable_snapshots=len(matching),
        candidates=analyzed,
    )


def _read_v2_directions(db_path: str | Path | Connection, run_id: UUID) -> ResearchDirections:
    try:
        artifact = _read_first_v2_artifact(
            db_path,
            run_id,
            (
                V2_PRODUCTION_FINGERPRINT_KEY,
                V2_PRODUCTION_PHASE13_FINGERPRINT_KEY,
                V2_PRODUCTION_LEGACY_FINGERPRINT_KEY,
            ),
        )
        fingerprint = V2ProductionFingerprint.model_validate_json(artifact.payload_json)
        payload = json.loads(fingerprint.canonical_payload_json)
        return ResearchDirections.model_validate(payload["directions"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return ResearchDirections()


def _read_v2_budget_snapshot(
    db_path: str | Path | Connection,
    run_id: UUID,
    *,
    ceilings: V2RunCeilings | None = None,
) -> V2BudgetSnapshot:
    """Return conservative budget exposure from the authoritative call audit."""
    ceilings = ceilings or _read_v2_ceilings(db_path, run_id) or V2RunCeilings()
    audit = read_v2_physical_call_audit(db_path, run_id)
    token_exposure = 0
    cost_exposure = Decimal("0")
    for start, completion in zip(audit.starts, audit.completions, strict=True):
        token_exposure += (
            completion.usage_tokens
            if completion is not None and completion.usage_tokens is not None
            else start.reserved_tokens
        )
        cost_exposure = add_usd(
            cost_exposure,
            (
                completion.usage_cost_usd
                if completion is not None and completion.usage_cost_usd is not None
                else start.reserved_cost_usd
            ),
        )
    return V2BudgetSnapshot(
        physical_calls_used=len(audit.starts),
        token_exposure=token_exposure,
        cost_exposure_usd=cost_exposure,
        physical_calls_remaining=max(0, ceilings.max_physical_calls - len(audit.starts)),
        tokens_remaining=max(0, ceilings.max_total_tokens - token_exposure),
        cost_remaining_usd=nonnegative_difference_usd(ceilings.max_total_cost_usd, cost_exposure),
    )


def _read_v2_usage_summary(
    db_path: str | Path | Connection,
    run_id: UUID,
    *,
    terminal: bool,
) -> V2LiveUsageSummary:
    """Summarize known usage separately from reserved exposure for live presentation."""
    audit = read_v2_physical_call_audit(db_path, run_id)
    known_tokens = 0
    known_cost = Decimal("0")
    token_complete = True
    cost_complete = True
    token_exposure = 0
    cost_exposure = Decimal("0")
    detail_subtotals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
    }
    detail_complete = {field: True for field in detail_subtotals}
    basis_counts: dict[ModelUsageCostBasis | None, int] = {}
    for start, completion in zip(audit.starts, audit.completions, strict=True):
        basis = completion.usage_cost_basis if completion is not None else None
        basis_counts[basis] = basis_counts.get(basis, 0) + 1
        for field in detail_subtotals:
            value = getattr(completion, field) if completion is not None else None
            if value is None:
                detail_complete[field] = False
            else:
                detail_subtotals[field] += value
        if completion is None or completion.usage_tokens is None:
            token_complete = False
            token_exposure += start.reserved_tokens
        else:
            known_tokens += completion.usage_tokens
            token_exposure += completion.usage_tokens
        if completion is None or completion.usage_cost_usd is None:
            cost_complete = False
            cost_exposure = add_usd(cost_exposure, start.reserved_cost_usd)
        else:
            known_cost = add_usd(known_cost, completion.usage_cost_usd)
            cost_exposure = add_usd(cost_exposure, completion.usage_cost_usd)
    token_complete = token_complete and terminal
    cost_complete = cost_complete and terminal
    details = LiveModelUsageDetails(
        input_tokens=_live_token_count(
            detail_subtotals["input_tokens"],
            terminal and detail_complete["input_tokens"],
        ),
        output_tokens=_live_token_count(
            detail_subtotals["output_tokens"],
            terminal and detail_complete["output_tokens"],
        ),
        cached_input_tokens=_live_token_count(
            detail_subtotals["cached_input_tokens"],
            terminal and detail_complete["cached_input_tokens"],
        ),
        cache_write_tokens=_live_token_count(
            detail_subtotals["cache_write_tokens"],
            terminal and detail_complete["cache_write_tokens"],
        ),
        cost_basis_counts=tuple(
            LiveCostBasisCount(basis=basis, physical_calls=count)
            for basis, count in sorted(
                basis_counts.items(),
                key=lambda item: (
                    item[0] is not None,
                    item[0].value if item[0] else "",
                ),
            )
        ),
    )
    return V2LiveUsageSummary(
        physical_calls_used=len(audit.starts),
        total_tokens=known_tokens if token_complete else None,
        total_cost_usd=known_cost if cost_complete else None,
        known_token_subtotal=known_tokens,
        known_cost_subtotal_usd=known_cost,
        token_usage_complete=token_complete,
        cost_usage_complete=cost_complete,
        conservative_reserved_tokens=token_exposure,
        conservative_reserved_cost_usd=cost_exposure,
        model_usage_details=details,
    )


def _read_v2_ceilings(
    db_path: str | Path | Connection,
    run_id: UUID,
) -> V2RunCeilings | None:
    try:
        artifact = _read_first_v2_artifact(
            db_path,
            run_id,
            (
                V2_PRODUCTION_FINGERPRINT_KEY,
                V2_PRODUCTION_PHASE13_FINGERPRINT_KEY,
                V2_PRODUCTION_LEGACY_FINGERPRINT_KEY,
            ),
        )
        fingerprint = V2ProductionFingerprint.model_validate_json(artifact.payload_json)
        payload = json.loads(fingerprint.canonical_payload_json)
        return V2RunCeilings.model_validate(payload["ceilings"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _v2_current_round(
    db_path: str | Path | Connection, run_id: UUID, *, active_stage: str | None = None
) -> int:
    completed_round = 1
    for round_number in (4, 3, 2):
        for suffix in ("search-results", "discovery-scout", "acquisition-probe"):
            try:
                read_v2_artifact(
                    db_path,
                    run_id,
                    (
                        f"post-phase-13-round-4-{suffix}-v1"
                        if round_number == 4
                        else f"phase-7-round-{round_number}-{suffix}"
                    ),
                )
            except KeyError:
                continue
            completed_round = round_number
            break
        if completed_round == round_number:
            break
    # A live search-agent call is the planner for the next adaptive round. Its
    # plan artifact is only written after the model returns, so result artifacts
    # alone still point at the previous completed round while planning is active.
    if active_stage == "search_agent" and completed_round < 4:
        return completed_round + 1
    return completed_round


def _read_v2_directional_progress(
    db_path: str | Path | Connection,
    run_id: UUID,
    directions: ResearchDirections,
    status: RunStatus,
    terminal_status: str | None = None,
    historical_attempt_count: int = 0,
) -> tuple[ResearchProgress, ResearchProgress, int]:
    attempts = dict.fromkeys((ResearchDirection.SUPPORT, ResearchDirection.CHALLENGE), 0)
    unassigned = 0
    acquisition_present = False
    acquired: dict[ResearchDirection, int] = {
        ResearchDirection.SUPPORT: 0,
        ResearchDirection.CHALLENGE: 0,
    }
    survivors: dict[ResearchDirection, set[UUID]] = {
        ResearchDirection.SUPPORT: set(),
        ResearchDirection.CHALLENGE: set(),
    }
    for round_number in (1, 2, 3, 4):
        artifact_key = (
            V2_ACQUISITION_PROBE_ARTIFACT_KEY
            if round_number == 1
            else "post-phase-13-round-4-acquisition-probe-v1"
            if round_number == 4
            else f"phase-7-round-{round_number}-acquisition-probe"
        )
        try:
            artifact = read_v2_artifact(db_path, run_id, artifact_key)
        except KeyError:
            continue
        acquisition_present = True
        output = V2AcquisitionProbeOutput.model_validate_json(artifact.payload_json)
        discovery_key = (
            V2_SCOUT_ARTIFACT_KEY
            if round_number == 1
            else "post-phase-13-round-4-discovery-scout-v1"
            if round_number == 4
            else f"phase-7-round-{round_number}-discovery-scout"
        )
        cluster_directions: dict[UUID, set[ResearchDirection]] = {}
        try:
            discovery_artifact = read_v2_artifact(db_path, run_id, discovery_key)
        except KeyError:
            pass
        else:
            discovery = V2DiscoveryScoutOutput.model_validate_json(discovery_artifact.payload_json)
            items = {item.item_id: item.direction for item in discovery.items}
            for cluster in discovery.clusters:
                # Missing members or mixed directions do not establish ownership.
                cluster_directions[cluster.cluster_id] = (
                    {items[item_id] for item_id in cluster.item_ids}
                    if cluster.item_ids and all(item_id in items for item_id in cluster.item_ids)
                    else set()
                )
        for source in output.acquisitions:
            acquired[source.direction] += 1
            if source.cluster_id not in cluster_directions:
                cluster_directions[source.cluster_id] = {source.direction}
            elif cluster_directions[source.cluster_id] != {source.direction}:
                cluster_directions[source.cluster_id] = set()
        # Count list entries, not unique clusters: fallback/retries are actual calls.
        for attempt in output.attempts:
            mapped = cluster_directions.get(attempt.cluster_id, set())
            if len(mapped) == 1:
                attempts[next(iter(mapped))] += 1
            else:
                unassigned += 1
        for survivor in output.survivors:
            survivors[survivor.direction].add(survivor.snapshot_id)

    # Some earlier terminal histories retain only their aggregate diagnostics.
    # Preserve that recorded count without inventing direction/round ownership.
    if not acquisition_present:
        unassigned = historical_attempt_count

    survivor_ids: dict[ResearchDirection, tuple[UUID, ...]] = {
        ResearchDirection.SUPPORT: (),
        ResearchDirection.CHALLENGE: (),
    }
    try:
        queue_artifact = _read_first_v2_artifact(
            db_path,
            run_id,
            (
                V2_SOURCE_SELECTION_COMPLETION_KEY,
                V2_SOURCE_SELECTION_LEGACY_COMPLETION_KEY,
            ),
        )
    except KeyError:
        pass
    else:
        from researchassistant.storage.historical_decode import decode_v2_artifact

        queue = decode_v2_artifact(queue_artifact, V2SourceSelectionQueueResult)
        survivor_ids = {
            direction: tuple(
                item.source_id for item in queue.input.survivors if item.direction is direction
            )
            for direction in (ResearchDirection.SUPPORT, ResearchDirection.CHALLENGE)
        }
    analyzed: dict[ResearchDirection, int] = {
        ResearchDirection.SUPPORT: 0,
        ResearchDirection.CHALLENGE: 0,
    }
    source_prefixes = (
        V2_EVIDENCE_ANALYST_SOURCE_ARTIFACT_PREFIX,
        V2_EVIDENCE_ANALYST_SOURCE_LEGACY_PREFIX,
        "phase-9-luna-evidence-analyst-source",
    )
    for direction, source_ids in survivor_ids.items():
        for source_id in source_ids:
            source_artifact = None
            for prefix in source_prefixes:
                try:
                    source_artifact = read_v2_artifact(
                        db_path,
                        run_id,
                        f"{prefix}-{source_id}",
                    )
                except KeyError:
                    continue
                break
            if source_artifact is None:
                continue
            source_result = V2EvidenceAnalystSourceResult.model_validate_json(
                source_artifact.payload_json
            )
            if source_result.state.value != "not_queued":
                analyzed[direction] += 1

    def build_progress(direction: ResearchDirection) -> ResearchProgress:
        enabled = directions.permits(direction)
        terminal = status is not RunStatus.RUNNING
        direction_status = (
            terminal_status
            if terminal and terminal_status is not None
            else ("completed" if terminal else "running")
        )
        return ResearchProgress(
            stance="supporting" if direction is ResearchDirection.SUPPORT else "opposing",
            status="disabled" if not enabled else direction_status,
            model_attempts=analyzed[direction],
            retrieval_attempts=attempts[direction],
            acquired_sources=acquired[direction],
            usable_snapshots=len(survivors[direction]),
            candidates=analyzed[direction],
        )

    return (
        build_progress(ResearchDirection.SUPPORT),
        build_progress(ResearchDirection.CHALLENGE),
        unassigned,
    )


def _v2_progress_percent(
    stage: Stage,
    current_round: int,
    diagnostics: V2RunDiagnostics,
    budget: V2BudgetSnapshot,
    supporting: ResearchProgress,
    opposing: ResearchProgress,
) -> int:
    stage_value = stage.value
    base = {
        "claim_planner": 4,
        "discovery": 12,
        "acquisition": 25,
        "gap_analysis": 39,
        "adaptive_search": 50,
        "source_selection": 63,
        "deep_analysis": 70,
        "evidence_analyst": 70,
        "evidence_admission": 85,
        "review": 85,
        "statement_reviewer": 85,
        "claim_ledger": 87,
        "debate_synthesizer": 92,
        "synthesis": 92,
        "final_renderer_validator": 97,
    }.get(stage_value, 5)
    analyzed = supporting.candidates + opposing.candidates
    if stage_value in {"adaptive_search", "source_selection"}:
        activity = min(9, budget.physical_calls_used // 2)
        return min(69 if stage_value == "source_selection" else 61, base + activity)
    if stage_value in {"deep_analysis", "evidence_analyst"}:
        queued = max(1, diagnostics.sources_queued_for_analysis)
        return min(84, base + round(14 * min(1.0, analyzed / queued)))
    if stage_value in {"evidence_admission", "statement_reviewer", "claim_ledger"}:
        return min(90, base + min(3, diagnostics.approved_evidence_records))
    if current_round > 1:
        return min(87, base + (current_round - 1) * 2)
    return base


def _research_round_and_progress(result: ProviderPipelineResult) -> tuple[int, int]:
    checkpoint_keys = {checkpoint.stage_key for checkpoint in result.checkpoints}
    if any(key.startswith("mvp11-round-three") for key in checkpoint_keys):
        current_round = 3
    elif any(key.startswith("mvp11-round-two") for key in checkpoint_keys):
        current_round = 2
    else:
        current_round = 1
    if result.status is not ProviderRunStatus.RUNNING:
        return current_round, 100
    if result.current_stage.value in {"debate_synthesizer", "final_renderer_validator"}:
        return (
            current_round,
            88 if result.current_stage.value == "debate_synthesizer" else 96,
        )
    stage_progress = {
        "claim_planner": 10,
        "supporting_researcher": 28,
        "opposing_researcher": 34,
        "evidence_analyst": 52,
        "evidence_admission": 58,
        "statement_reviewer": 58,
        "claim_ledger": 62,
    }.get(result.current_stage.value, 5)
    round_floor = {1: 0, 2: 62, 3: 76}[current_round]
    round_span = {1: 1.0, 2: 0.18, 3: 0.12}[current_round]
    return current_round, min(
        87, max(round_floor, round_floor + round(stage_progress * round_span))
    )


def _result_message(result: ProviderPipelineResult) -> str:
    if result.status is ProviderRunStatus.RELEASED:
        return "Released after deterministic validation. Human review is still required."
    if result.status is ProviderRunStatus.BLOCKED:
        return "Blocked by the deterministic final validator; no brief or hash was released."
    if result.status is ProviderRunStatus.CANCELLED:
        return (
            f"Cancelled at the cooperative {result.current_stage.value} boundary. "
            "An already active request was allowed to finish or reach its deadline."
        )
    if result.status is ProviderRunStatus.FAILED:
        return f"Failed in {result.current_stage.value}: {result.failure_reason}"
    if result.status is ProviderRunStatus.RUNNING:
        return f"Research is running in {result.current_stage.value}."
    raise ValueError(f"unsupported provider run status: {result.status!r}")


def adaptive_planning_message(
    db_path: str | Path | Connection,
    run_id: UUID,
    stage: Stage,
) -> str:
    """Expose bounded repair activity without query text or provider errors."""
    if stage is Stage.ADAPTIVE_SEARCH:
        for round_number in (3, 2):
            key = f"adaptive-reliability-round-{round_number}-attempt-2"
            try:
                started = read_v2_artifact(db_path, run_id, key)
            except KeyError:
                continue
            V2PlanningAttempt.model_validate_json(started.payload_json)
            try:
                read_v2_artifact(db_path, run_id, key + "-outcome")
            except KeyError:
                return "Refining follow-up searches."
    return f"Research is running in {stage.value}."


def _active_llm_stage(
    db_path: str | Path | Connection, run_id: UUID, *, since: datetime
) -> str | None:
    """Return a still-running model stage started during the current run-state interval."""
    audit = read_v2_physical_call_audit(db_path, run_id)
    active = [
        start
        for start, completion in zip(audit.starts, audit.completions, strict=True)
        if completion is None and start.started_at >= since
    ]
    return active[-1].stage if active else None


def _diagnostic_component(result: ProviderPipelineResult) -> str:
    if result.status is ProviderRunStatus.BLOCKED:
        return "validation"
    reason = (result.failure_reason or "").lower()
    if "searxng" in reason:
        return "searxng"
    if "wigolo" in reason:
        return "wigolo"
    if any(term in reason for term in ("retrieval", "acquisition", "source", "scrape")):
        return "retrieval"
    if any(term in reason for term in ("mimo", "xiaomi", "model", "llm")):
        return "mimo"
    if "validat" in reason:
        return "validation"
    return result.current_stage.value


def _read_v2_controls(
    source: Connection, run_id: UUID, fallback: ResearchControls
) -> ResearchControls:
    """Read frozen settings under the caller's validated request snapshot."""
    try:
        artifact = read_v2_artifact(source, run_id, V2_PRODUCTION_FINGERPRINT_KEY)
        fingerprint = V2ProductionFingerprint.model_validate_json(artifact.payload_json)
        payload = json.loads(fingerprint.canonical_payload_json)
        if "research_controls" in payload:
            return ResearchControls.model_validate(payload["research_controls"])
    except KeyError:
        pass
    return fallback


def snapshot_from_v2_progress(
    db_path: str,
    run_id: UUID,
    providers: tuple[DiscoveryProvider, ...],
    *,
    source: str | Path | Connection | None = None,
) -> LiveRunSnapshot:
    """Build a v2 live snapshot using only persisted run data."""
    read_source = source if source is not None else db_path
    from researchassistant.storage.store import (
        open_read_only_store,
        read_snapshot_connection,
    )

    if not isinstance(read_source, Connection):
        with open_read_only_store(read_source) as store:
            return snapshot_from_v2_progress(db_path, run_id, providers, source=store.connection)
    if not read_source.in_transaction:
        with read_snapshot_connection(read_source):
            return snapshot_from_v2_progress(db_path, run_id, providers, source=read_source)
    manifest = read_run(read_source, run_id)
    directions = _read_v2_directions(read_source, run_id)
    diagnostics = enrich_discovery_diagnostics(
        read_source,
        run_id,
        build_v2_run_diagnostics_or_empty(read_source, run_id, providers),
    )
    ceilings = _read_v2_ceilings(read_source, run_id)
    budget = _read_v2_budget_snapshot(read_source, run_id, ceilings=ceilings)
    terminal = manifest.status is not RunStatus.RUNNING
    usage = _read_v2_usage_summary(read_source, run_id, terminal=terminal)
    stage = infer_v2_stage(read_source, run_id, manifest.current_stage, False)
    display_stage = stage.value
    # A persisted open physical call is a more specific live stage than the
    # coarse orchestrator boundary. Completed historical calls never rewind it.
    active_stage = (
        _active_llm_stage(read_source, run_id, since=manifest.updated_at) if not terminal else None
    )
    if active_stage in {
        "planner",
        "scout",
        "gap_analysis",
        "search_agent",
        "source_selection",
        "extractor",
        "analyst",
        "reviewer",
        "synthesizer",
    }:
        display_stage = active_stage
    current_round = _v2_current_round(read_source, run_id, active_stage=active_stage)
    contract = None
    try:
        contract = read_provider_run_contract(read_source, run_id)
    except KeyError:
        pass
    classification: LiveClassification = {
        RunStatus.PLANNED: "starting",
        RunStatus.RUNNING: "running",
        RunStatus.COMPLETED: "released",
        RunStatus.BLOCKED: "blocked",
        RunStatus.CANCELLED: "cancelled",
        RunStatus.FAILED: "failed",
    }[manifest.status]
    exit_code = CLIExitCode.RUNNING if manifest.status is RunStatus.RUNNING else None
    if manifest.status is RunStatus.FAILED:
        exit_code = CLIExitCode.FAILED
    elif manifest.status is RunStatus.BLOCKED:
        exit_code = CLIExitCode.BLOCKED
    elif manifest.status is RunStatus.CANCELLED:
        exit_code = CLIExitCode.CANCELLED
    elif manifest.status is RunStatus.COMPLETED:
        exit_code = CLIExitCode.RELEASED
    supporting, opposing, unassigned = _read_v2_directional_progress(
        read_source,
        run_id,
        directions,
        manifest.status,
        terminal_status=classification if terminal else None,
    )
    return LiveRunSnapshot(
        run_id=run_id,
        db_path=db_path,
        raw_claim=manifest.raw_claim,
        classification=classification,
        exit_code=int(exit_code) if exit_code is not None else None,
        stage=display_stage,
        latest_checkpoint=stage.value,
        completed_checkpoints=0,
        total_checkpoints=10,
        current_research_round=current_round,
        progress_percent=_v2_progress_percent(
            stage, current_round, diagnostics, budget, supporting, opposing
        ),
        message=(
            adaptive_planning_message(read_source, run_id, stage)
            if manifest.status is RunStatus.RUNNING
            else f"Research is {classification}."
        ),
        diagnostic_component="v2-production",
        model_calls_used=usage.physical_calls_used,
        retrieval_attempts_used=supporting.retrieval_attempts
        + opposing.retrieval_attempts
        + unassigned,
        unassigned_retrieval_attempts_used=unassigned,
        total_tokens=usage.total_tokens,
        total_cost_usd=usage.total_cost_usd,
        known_token_subtotal=usage.known_token_subtotal,
        known_cost_subtotal_usd=usage.known_cost_subtotal_usd,
        token_usage_complete=usage.token_usage_complete,
        cost_usage_complete=usage.cost_usage_complete,
        conservative_reserved_tokens=usage.conservative_reserved_tokens,
        conservative_reserved_cost_usd=usage.conservative_reserved_cost_usd,
        cost_budget_limit_usd=(ceilings.max_total_cost_usd if ceilings is not None else None),
        model_usage_details=usage.model_usage_details,
        supporting=supporting,
        opposing=opposing,
        provider_identity=contract.provider_identity if contract is not None else None,
        model_identity=contract.model_identity if contract is not None else None,
        fingerprint=contract.fingerprint_sha256 if contract is not None else None,
        research_controls=_read_v2_controls(
            read_source,
            run_id,
            ResearchControls(
                research_mode=(
                    ResearchMode.BALANCED if directions.challenge_enabled else ResearchMode.FOCUSED
                ),
                discovery_providers=providers,
            ),
        ),
        v2_diagnostics=diagnostics,
    )


def snapshot_from_v2_result(
    result: V2ProductionPipelineResult,
    *,
    source: str | Path | Connection | None = None,
    db_path: str | None = None,
) -> LiveRunSnapshot:
    """Build a terminal v2 live snapshot without constructing runtime services."""
    read_source = source if source is not None else result.db_path
    from researchassistant.storage.store import (
        open_read_only_store,
        read_snapshot_connection,
    )

    if not isinstance(read_source, Connection):
        with open_read_only_store(read_source) as store:
            return snapshot_from_v2_result(result, source=store.connection, db_path=db_path)
    if not read_source.in_transaction:
        with read_snapshot_connection(read_source):
            return snapshot_from_v2_result(result, source=read_source, db_path=db_path)
    displayed_db_path = db_path if db_path is not None else result.db_path
    output = result.final_output
    if output is not None:
        from researchassistant.evidence.released_output import validate_saved_output
        from researchassistant.storage.store import read_run

        output = validate_saved_output(output, result.run_id, read_run(read_source, result.run_id))
    directions = (
        output.directions if output is not None else _read_v2_directions(read_source, result.run_id)
    )
    sources = output.all_surviving_sources if output is not None else ()
    terminal_status = {
        V2ProductionState.RELEASED: RunStatus.COMPLETED,
        V2ProductionState.BLOCKED: RunStatus.BLOCKED,
        V2ProductionState.FAILED: RunStatus.FAILED,
        V2ProductionState.CANCELLED: RunStatus.CANCELLED,
    }[result.state]
    classification: LiveClassification = result.state.value
    usage = _read_v2_usage_summary(read_source, result.run_id, terminal=True)
    ceilings = _read_v2_ceilings(read_source, result.run_id)
    diagnostics = result.diagnostics
    from researchassistant.storage.query_dispatch import query_dispatch_states

    if diagnostics is None or query_dispatch_states(read_source, result.run_id):
        providers = configured_v2_providers(read_source, result.run_id)
        if providers:
            diagnostics = build_v2_run_diagnostics_or_empty(
                read_source, result.run_id, providers, final_output=output
            )
    if diagnostics is not None:
        diagnostics = enrich_discovery_diagnostics(read_source, result.run_id, diagnostics)
    stage = infer_v2_stage(read_source, result.run_id, result.current_stage, output is not None)
    supporting, opposing, unassigned = _read_v2_directional_progress(
        read_source,
        result.run_id,
        directions,
        terminal_status,
        terminal_status=classification,
        historical_attempt_count=diagnostics.acquisition_attempts if diagnostics else 0,
    )
    if output is not None:
        # Final evidence supplies analyzed/usable metrics; provider attempts still
        # come from persisted acquisition rounds, including failed-only clusters.
        for stance in ("supporting", "opposing"):
            final_progress = _v2_research_progress(
                sources,
                stance,
                directions.support_enabled
                if stance == "supporting"
                else directions.challenge_enabled,
            )
            persisted = supporting if stance == "supporting" else opposing
            final_progress = final_progress.model_copy(
                update={
                    "retrieval_attempts": persisted.retrieval_attempts,
                    "acquired_sources": persisted.acquired_sources,
                }
            )
            if stance == "supporting":
                supporting = final_progress
            else:
                opposing = final_progress
    exit_code = {
        V2ProductionState.RELEASED: CLIExitCode.RELEASED,
        V2ProductionState.BLOCKED: CLIExitCode.BLOCKED,
        V2ProductionState.FAILED: CLIExitCode.FAILED,
        V2ProductionState.CANCELLED: CLIExitCode.CANCELLED,
    }[result.state]
    return LiveRunSnapshot(
        run_id=result.run_id,
        db_path=displayed_db_path,
        raw_claim=result.raw_claim,
        classification=classification,
        exit_code=int(exit_code),
        stage=stage.value,
        latest_checkpoint=V2_PRODUCTION_ARTIFACT_KEY,
        completed_checkpoints=10,
        total_checkpoints=10,
        current_research_round=(
            output.stopping.completed_rounds
            if output is not None
            else _v2_current_round(read_source, result.run_id)
        ),
        progress_percent=100,
        message=(
            "Research completed and passed release validation."
            if result.state is V2ProductionState.RELEASED
            else result.failure_reason or "Research stopped before release."
        ),
        diagnostic_component="v2-production",
        model_calls_used=usage.physical_calls_used,
        retrieval_attempts_used=supporting.retrieval_attempts
        + opposing.retrieval_attempts
        + unassigned,
        unassigned_retrieval_attempts_used=unassigned,
        total_tokens=usage.total_tokens,
        total_cost_usd=usage.total_cost_usd,
        known_token_subtotal=usage.known_token_subtotal,
        known_cost_subtotal_usd=usage.known_cost_subtotal_usd,
        token_usage_complete=usage.token_usage_complete,
        cost_usage_complete=usage.cost_usage_complete,
        conservative_reserved_tokens=usage.conservative_reserved_tokens,
        conservative_reserved_cost_usd=usage.conservative_reserved_cost_usd,
        cost_budget_limit_usd=(ceilings.max_total_cost_usd if ceilings is not None else None),
        model_usage_details=usage.model_usage_details,
        supporting=supporting,
        opposing=opposing,
        validation_errors=(
            tuple(error.message for error in output.release_validation.errors)
            if output is not None
            else ()
        ),
        final_brief=(
            render_v2_final_output(output)
            if output is not None and output.release_validation.valid
            else None
        ),
        rendered_brief_hash=(
            output.release_validation.rendered_output_hash if output is not None else None
        ),
        research_controls=_read_v2_controls(
            read_source,
            result.run_id,
            ResearchControls(
                research_mode=(
                    ResearchMode.BALANCED if directions.challenge_enabled else ResearchMode.FOCUSED
                ),
                discovery_providers=(
                    diagnostics.configured_providers
                    if diagnostics is not None
                    else DEFAULT_RESEARCH_CONTROLS.discovery_providers
                ),
            ),
        ),
        v2_diagnostics=diagnostics,
    )


def _v3_resume_settings(settings: V3Settings) -> V3ResumeSettings | None:
    """Recover only settings that the current start API can reproduce exactly."""
    controls = settings.product_controls
    directions = settings.directions
    # The desktop start request can reproduce only the product's currently
    # supported controls and citation policy. Older checkpoints retain their
    # history without presenting an approximate resume request.
    if controls is not None:
        from researchassistant.contracts.models import ResearchMode
        from researchassistant.providers.model_choices import V3StageModelSelections

        request_controls = ResearchControls(
            research_mode=(
                ResearchMode.BALANCED if directions.challenge_enabled else ResearchMode.FOCUSED
            ),
            sources_per_stance_per_round=controls.sources_per_stance_per_round,
            provider_request_limits=controls.provider_request_limits,
            metadata_depth=controls.metadata_depth,
            seed_expansion_enabled=controls.seed_expansion_enabled,
            scholarly_search_mode=controls.scholarly_search_mode,
            discovery_providers=controls.discovery_providers,
        )
        if (
            controls == request_controls
            and controls.metadata_depth is not None
            and controls.seed_expansion_enabled is not None
            and controls.scholarly_search_mode is not None
            and controls.sources_per_stance_per_round in (5, 10, 15, 20, 30)
        ):
            choices = {route.stage: route.choice for route in settings.routes}
            # Final stages inherit the Analyst and Director selections. Resume
            # only when the start API can reproduce those frozen routes.
            if choices.get("synthesizer", choices.get("analyst")) != choices.get(
                "analyst"
            ) or choices.get("reviewer", choices.get("research_director")) != choices.get(
                "research_director"
            ):
                return None
            return V3ResumeSettings(
                controls=controls,
                directions=directions,
                stage_models=V3StageModelSelections.model_validate(
                    {
                        stage: choice
                        for stage, choice in choices.items()
                        if stage in V3StageModelSelections.model_fields
                    }
                ),
                semantic_retrieval=settings.local_retrieval.embedding_enabled,
                citation_providers=tuple(
                    CitationProvider(name)
                    for name in sorted(
                        settings.expansion_permissions.citation_providers,
                        key=lambda name: next(
                            (
                                int(s.value)
                                for s in settings.ranking
                                if s.name == f"citation.priority.{name}"
                            ),
                            100,
                        ),
                    )
                    for name in ("pubmed_pmc" if name == "pubmed" else name,)
                ),
                firecrawl_max_cost_usd=next(
                    (
                        b.max_cost_usd
                        for b in settings.budgets.acquisition_budgets
                        if b.provider == "firecrawl"
                    ),
                    Decimal(0),
                ),
                max_tokens=settings.round_limits.model_tokens_per_run,
                max_llm_calls=settings.round_limits.physical_calls_per_run,
                max_cost_usd=settings.budgets.max_model_cost_usd,
            )
    return None


def snapshot_from_v3_checkpoint(
    db_path: str, manifest: RunManifest, saved: JournalSnapshot | ActiveSnapshot
) -> LiveRunSnapshot:
    """Project one validated checkpoint without executing or mutating research."""
    from researchassistant.api.application_services.v3_live import review_status
    from researchassistant.contracts.v3_transition import Stopping
    from researchassistant.providers.run_scheduler import waiting_for_capacity
    from researchassistant.providers.v3_budget import ServiceBound
    from researchassistant.storage.v3_metrics import metrics, terminal_status
    from researchassistant.storage.v3_projection import validated

    run_id = manifest.run_id
    if isinstance(saved, ActiveSnapshot):
        state, view, values = saved.state, saved.projection, saved.metrics
    else:
        state = replay_snapshot(saved).checkpoint()
        view = validated(state)
        values = metrics(state, view)
    status = terminal_status(state, manifest.status, view)
    publication = state.release.publication if state.release else None
    money = state.budget.balance("model/usd")
    tokens = state.budget.balance("model/tokens")
    failed = {f.physical_id for f in state.budget.finishes if f.state == "pre_dispatch_failure"}
    starts = [s for s in state.budget.starts if s.physical_id not in failed]
    models = {s.physical_id for s in starts if not isinstance(s.quote.work.bound, ServiceBound)}
    complete = not models.intersection((*state.budget.unresolved, *state.budget.unmeasured))
    captures = sum(s.quote.work.stage == "capture" for s in starts)
    directions = state.identity.settings.directions
    settings = state.identity.settings
    controls = settings.product_controls
    resume_settings = _v3_resume_settings(settings)
    released = manifest.status is RunStatus.COMPLETED and publication is not None
    stop = next((event for event in state.rounds if isinstance(event, Stopping)), None)
    diagnostic = (
        stop.detail
        if stop and stop.detail.startswith("Internal V3 execution failure (")
        else None
    )
    classification: LiveClassification = {
        RunStatus.PLANNED: "starting",
        RunStatus.RUNNING: "running",
        RunStatus.COMPLETED: "released" if released else "blocked",
        RunStatus.BLOCKED: "blocked",
        RunStatus.CANCELLED: "cancelled",
        RunStatus.FAILED: "failed",
    }[status]
    stage = manifest.current_stage.value
    if starts and not released:
        step = starts[-1].quote.work.stage
        stage = {"page": "discovery", "citation": "discovery", "capture": "acquisition"}.get(
            step, step
        )
    return LiveRunSnapshot(
        run_id=run_id,
        db_path=db_path,
        raw_claim=manifest.raw_claim,
        classification=classification,
        persisted_status=manifest.status.value,
        stage=stage,
        current_research_round=max(1, values.rounds),
        message=f"Research is {classification}." + (f" {diagnostic}" if diagnostic else ""),
        diagnostic_component="v3-production",
        progress_percent=100 if released else 0,
        exit_code={
            "released": CLIExitCode.RELEASED,
            "blocked": CLIExitCode.BLOCKED,
            "failed": CLIExitCode.FAILED,
            "cancelled": CLIExitCode.CANCELLED,
        }.get(classification),
        model_calls_used=len(models),
        retrieval_attempts_used=captures,
        unassigned_retrieval_attempts_used=captures,
        total_tokens=int(tokens.spent) if complete else None,
        total_cost_usd=money.spent if complete else None,
        known_token_subtotal=int(tokens.spent),
        known_cost_subtotal_usd=money.spent,
        cost_budget_limit_usd=money.limit,
        token_usage_complete=complete,
        cost_usage_complete=complete,
        conservative_reserved_tokens=int(tokens.spent + tokens.committed),
        conservative_reserved_cost_usd=add_usd(money.spent, money.committed),
        supporting=_empty_progress("supporting").model_copy(
            update={"status": "shared" if directions.support_enabled else "disabled"}
        ),
        opposing=_empty_progress("opposing").model_copy(
            update={"status": "shared" if directions.challenge_enabled else "disabled"}
        ),
        final_brief=publication.text if released else None,
        rendered_brief_hash=state.release.release_sha256 if released and state.release else None,
        research_controls=controls or DEFAULT_RESEARCH_CONTROLS,
        v3_metrics=values,
        v3_review_status=review_status(state, status.value),
        v3_review_issues=state.release.review_issues if state.release else (),
        v3_waiting_for_capacity=waiting_for_capacity(Path(db_path), run_id),
        v3_resume_settings=resume_settings,
    )
