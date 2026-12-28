"""Fresh-v2 Phase-5 bounded acquisition, immutable snapshots, and deterministic Probe.

This module deliberately reuses the established scraper adapters.  It never reaches around
their URL, redirect, media-type, PDF, normalization, or Firecrawl fallback boundaries.
Probe is source-text prioritization only: it does not call an LLM or create evidence claims.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from time import monotonic
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ConfigDict, Field

from researchassistant.agents.v2_discovery import _provider_full_text_locations
from researchassistant.common.utils import count_words
from researchassistant.contracts.acquisition_capture import (
    V2AcquisitionCaptureCompletion as V2AcquisitionCaptureCompletion,
)
from researchassistant.contracts.acquisition_capture import (
    V2AcquisitionCaptureResponse as V2AcquisitionCaptureResponse,
)
from researchassistant.contracts.acquisition_capture import (
    V2AcquisitionCaptureStart as V2AcquisitionCaptureStart,
)
from researchassistant.contracts.acquisition_ranking import (
    V2AcquisitionRankingAudit,
    V2ClusterAcquisitionDisposition,
)
from researchassistant.contracts.artifact_keys import (
    V2_ACQUISITION_PROBE_ARTIFACT_KEY as V2_ACQUISITION_PROBE_ARTIFACT_KEY,
)
from researchassistant.contracts.artifact_keys import discovery_round_keys
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id, normalize_doi
from researchassistant.contracts.metadata_ranking import V2MetadataRankingArtifact
from researchassistant.contracts.model_research import (
    V2_CLAIM_PREVIEW_PROBE_POLICY_IDENTITY,
    V2_USABLE_CAPTURE_PROBE_POLICY_IDENTITY,
)
from researchassistant.contracts.models import (
    V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY,
    V2_ACQUISITION_PROBE_POLICY_IDENTITY,
    NormalizedDiscoveryItem,
    ResearchDirection,
    ResearchDirections,
    ScoutItem,
    SourceCluster,
    SourceSnapshot,
    StrictModel,
    V2AcquiredSource,
    V2AcquisitionAttempt,
    V2AcquisitionPolicy,
    V2AcquisitionProbeOutput,
    V2AcquisitionProvider,
    V2DiscoveryScoutOutput,
    V2ProbePassage,
    V2ProbeResult,
    V2SurvivingSource,
)
from researchassistant.contracts.query_compiler import RANKED_QUERY_COMPILER_IDS
from researchassistant.contracts.research_policy import (
    V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY,
)
from researchassistant.contracts.scraping import (
    ScrapeRequest,
    ScrapeResponse,
    VerifiedAcquisitionPreflight,
)
from researchassistant.evidence.evidence_core import (
    CURRENT_QUOTE_LENGTH_POLICY,
    build_source_snapshot,
    fresh_sentence_spans,
    has_statistical_markers,
)
from researchassistant.evidence.paper_identity import (
    confirmed_paper_anchor,
    fuller_paper_capture,
    paper_title_key,
)
from researchassistant.providers.acquisition import AcquisitionFailureCode
from researchassistant.providers.dispatch_intent import defer_intent
from researchassistant.providers.ranking import canonical_discovery_url
from researchassistant.providers.scraper import ScraperProvider, ScraperProviderError
from researchassistant.providers.v2_budget import V2CancellationRequested
from researchassistant.research.metadata_ranking import CLAIM_RANKING_IDENTITIES, fair_ranked_ids
from researchassistant.research.metadata_ranking import RANKING_IDENTITY as RANKING_IDENTITY
from researchassistant.research.source_preview import (
    build_capture_windows,
    build_claim_preview,
    capture_content_classification,
    capture_is_usable,
)
from researchassistant.storage.discovery_store import read_discovery_binding
from researchassistant.storage.query_retrieval_store import raw_hit_counts
from researchassistant.storage.store import (
    insert_v2_artifact,
    insert_v2_artifact_batch,
    read_v2_artifact,
)

_CONCLUSION_RE = re.compile(r"\b(conclusion|conclude|summary|in summary|overall|therefore)\b", re.I)
_CITATION_RE = re.compile(r"\[[0-9,;\- ]+\]|\b(references?|citations?)\b", re.I)
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")
_URL_TEXT_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_PAGE_CHROME_RE = re.compile(
    r"\b(?:skip to content|table of contents|cookie settings|sign in|log in|"
    r"next page|previous page|share this page|page\s+\d+\s+of\s+\d+|"
    r"click here to (?:read|view|continue)|contact us|about us|privacy policy|"
    r"terms of use|accessibility statement|all rights reserved|powered by)\b",
    re.I,
)
_PAGE_ERROR_RE = re.compile(
    r"\b(?:required part of (?:this|the) site (?:couldn[’']t|could not) load|"
    r"this may be due to a browser extension.{0,100}network issues.{0,100}browser settings|"
    r"error loading (?:the )?(?:page|site|content)|"
    r"failed to load (?:the )?(?:page|site|content)|"
    r"couldn[’']t load (?:the )?(?:page|site|content)|"
    r"please check your connection.{0,160}disable (?:any )?ad blockers.{0,160}"
    r"(?:try using|use) a different browser)\b",
    re.I,
)
_FALLBACK_FAILURE_CODES = frozenset(
    {
        AcquisitionFailureCode.WIGOLO_CONNECTION,
        AcquisitionFailureCode.WIGOLO_TIMEOUT,
        AcquisitionFailureCode.MALFORMED,
        AcquisitionFailureCode.EXTRACTION,
        AcquisitionFailureCode.CHALLENGE,
        AcquisitionFailureCode.AUTHENTICATION,
        AcquisitionFailureCode.PAYWALL,
    }
)

# V2 product policy currently permits at most sixty acquisition attempts per round.
# Keep this local hard ceiling if a future policy raises its configured bound.
_MAX_RANKED_SOURCE_ATTEMPTS = 60


class V2AcquisitionProbeRunResult(StrictModel):
    """A small explicit return object without exposing mutable persistence internals."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    output: V2AcquisitionProbeOutput
    resumed: bool


class V2AcquisitionInputBinding(StrictModel):
    """Freeze all acquisition controls that affect a run before external reads begin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    round_number: int
    discovery_sha256: str
    policy: V2AcquisitionPolicy
    exact_claim: str | None
    asserted_components: tuple[str, ...]
    target_gaps: tuple[str, ...]
    excluded_cluster_ids: tuple[UUID, ...]
    excluded_capture_urls: tuple[str, ...] = Field(default=(), exclude_if=lambda urls: not urls)


def run_v2_acquisition_probe(
    *,
    db_path: str,
    discovery_output: V2DiscoveryScoutOutput,
    wigolo_provider: ScraperProvider | None,
    firecrawl_provider: ScraperProvider | None = None,
    policy: V2AcquisitionPolicy | None = None,
    exact_claim: str | None = None,
    asserted_components: tuple[str, ...] = (),
    target_gaps: tuple[str, ...] = (),
    excluded_cluster_ids: frozenset[UUID] = frozenset(),
    excluded_capture_urls: frozenset[str] = frozenset(),
    cancellation_requested: Callable[[], bool] | None = None,
    clock: Callable[[], datetime] | None = None,
    completed_captures: dict[UUID, V2AcquisitionProbeOutput] | None = None,
) -> V2AcquisitionProbeRunResult:
    """Acquire ordered Scout candidates once, snapshot them, Probe them, and persist audit data."""
    now = clock or _utc_now
    policy = policy or V2AcquisitionPolicy()
    if (
        policy.policy_identity
        in {
            V2_CLAIM_PREVIEW_PROBE_POLICY_IDENTITY,
            V2_USABLE_CAPTURE_PROBE_POLICY_IDENTITY,
            V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY,
        }
        and not exact_claim
    ):
        raise ValueError("claim-aware acquisition requires the frozen exact claim")
    completed_at = now()
    _require_aware(completed_at, "clock result")
    round_number = _discovery_round(discovery_output)
    artifact_key = acquisition_artifact_key(round_number)
    binding_key = f"{artifact_key}-input-binding"
    binding = V2AcquisitionInputBinding(
        run_id=discovery_output.run_id,
        round_number=round_number,
        discovery_sha256=sha256(discovery_output.model_dump_json().encode("utf-8")).hexdigest(),
        policy=policy,
        exact_claim=exact_claim,
        asserted_components=asserted_components,
        target_gaps=target_gaps,
        excluded_cluster_ids=tuple(sorted(excluded_cluster_ids, key=str)),
        excluded_capture_urls=tuple(sorted(excluded_capture_urls)),
    )
    try:
        existing = read_v2_artifact(db_path, discovery_output.run_id, artifact_key)
    except KeyError:
        existing = None
    try:
        existing_binding = read_v2_artifact(db_path, discovery_output.run_id, binding_key)
    except KeyError:
        existing_binding = None
    if existing_binding is not None:
        stored_binding = V2AcquisitionInputBinding.model_validate_json(
            existing_binding.payload_json
        )
        if stored_binding != binding:
            raise ValueError("persisted acquisition input identity changed; use a new run")
    if existing is not None:
        output = V2AcquisitionProbeOutput.model_validate_json(existing.payload_json)
        if policy.policy_identity in {
            V2_CLAIM_PREVIEW_PROBE_POLICY_IDENTITY,
            V2_USABLE_CAPTURE_PROBE_POLICY_IDENTITY,
            V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY,
        }:
            if output.policy_identity != policy.policy_identity or any(
                probe.preview is None
                or probe.preview.request.exact_claim != exact_claim
                or probe.preview.request.asserted_components != asserted_components
                or probe.preview.request.target_gaps != target_gaps
                for probe in output.probes
            ):
                raise ValueError("claim-aware acquisition identity changed; use a new run")
        if output.directions != discovery_output.directions:
            raise ValueError("persisted acquisition output directions do not match Scout output")
        return V2AcquisitionProbeRunResult(output=output, resumed=True)
    if existing_binding is None:
        insert_v2_artifact(db_path, binding_key, binding, completed_at)
    try:
        prior_audit = read_v2_artifact(
            db_path, discovery_output.run_id, f"metadata-acquisition-v2-round-{round_number}"
        )
    except KeyError:
        prior_audit = None
    if prior_audit is not None:
        if prior_audit.artifact_type != "V2AcquisitionRankingAudit":
            raise ValueError("partial acquisition audit has an unexpected type")
        completed_at = prior_audit.created_at

    decisions = {
        item.item_id: item.decision.value
        for batch in discovery_output.scout_batches
        for item in batch.items
    }
    item_by_id = {item.item_id: item for item in discovery_output.items}
    ordered_clusters = sorted(
        discovery_output.clusters,
        key=lambda cluster: _cluster_order(cluster, item_by_id, decisions),
    )
    ranking: V2MetadataRankingArtifact | None = None
    claim_aware_ranking = False
    ranked_attempt_limit = policy.max_clusters
    selected_items: dict[UUID, UUID] = {}
    try:
        binding = read_discovery_binding(db_path, discovery_output.run_id)
    except KeyError:
        binding = None
    if binding is not None and binding.compiler_identity in RANKED_QUERY_COMPILER_IDS:
        ranking = V2MetadataRankingArtifact.model_validate_json(
            read_v2_artifact(
                db_path, discovery_output.run_id, f"phase-3-metadata-ranking-round-{round_number}"
            ).payload_json
        )
        if (
            ranking.run_id != discovery_output.run_id
            or ranking.round_number != round_number
            or {item.item_id for item in ranking.ranks} != set(item_by_id)
            or (
                binding.ranking_identity in CLAIM_RANKING_IDENTITIES
                and ranking.ranking_identity != binding.ranking_identity
            )
        ):
            raise ValueError("acquisition ranking sidecar differs from its discovery pool")
        claim_aware_ranking = ranking.ranking_identity in CLAIM_RANKING_IDENTITIES
        candidate_ids = _capture_candidate_ids(discovery_output, ranking)
        cluster_by_item = {
            item_id: cluster
            for cluster in discovery_output.clusters
            for item_id in cluster.item_ids
        }
        chosen_clusters = []
        chosen_ids = set()
        for item_id in candidate_ids:
            cluster = cluster_by_item[item_id]
            if cluster.cluster_id in chosen_ids or cluster.cluster_id in excluded_cluster_ids:
                continue
            chosen_ids.add(cluster.cluster_id)
            chosen_clusters.append(cluster)
            selected_items[cluster.cluster_id] = item_id
        ranked_attempt_limit = min(
            policy.max_clusters,
            binding.policy.max_acquisition_per_round,
            _MAX_RANKED_SOURCE_ATTEMPTS,
        )
        ordered_clusters = (
            chosen_clusters if claim_aware_ranking else chosen_clusters[:ranked_attempt_limit]
        )
    attempts: list[V2AcquisitionAttempt] = []
    acquired: list[V2AcquiredSource] = []
    probes: list[V2ProbeResult] = []
    survivors: list[V2SurvivingSource] = []
    acquired_urls: set[str] = set()
    tried_urls: set[str] = set()
    capture_aware = policy.policy_identity in {
        V2_USABLE_CAPTURE_PROBE_POLICY_IDENTITY,
        V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY,
    }
    duplicate_cluster_ids: set[UUID] = set()
    shortlisted_cluster_ids: set[UUID] = set()
    usable_by_direction: dict[ResearchDirection, int] = {}
    direction_target = (
        getattr(binding.policy, "sources_per_direction_per_round", None)
        if ranking is not None and binding is not None
        else None
    )

    if completed_captures is not None:
        if not capture_aware or not claim_aware_ranking:
            raise ValueError("overlapped captures require the current capture and ranking policy")
        if len(completed_captures) > ranked_attempt_limit or set(completed_captures) - {
            cluster.cluster_id for cluster in ordered_clusters
        }:
            raise ValueError("overlapped captures exceed the ranked acquisition plan")
        for cluster in ordered_clusters:
            captured = completed_captures.get(cluster.cluster_id)
            if captured is None:
                continue
            if captured.policy_identity != policy.policy_identity:
                raise ValueError("overlapped capture policy differs from acquisition")
            shortlisted_cluster_ids.add(cluster.cluster_id)
            if not captured.attempts:
                duplicate_cluster_ids.add(cluster.cluster_id)
            attempts.extend(captured.attempts)
            acquired.extend(captured.acquisitions)
            probes.extend(captured.probes)
            survivors.extend(captured.survivors)

    serial_clusters = (
        ()
        if completed_captures is not None
        else ordered_clusters
        if claim_aware_ranking
        else ordered_clusters[: policy.max_clusters]
    )
    for cluster in serial_clusters:
        if len(shortlisted_cluster_ids) >= ranked_attempt_limit:
            break
        _raise_if_cancelled(cancellation_requested)
        if cluster.cluster_id in excluded_cluster_ids:
            continue
        selected_item = item_by_id.get(selected_items.get(cluster.cluster_id))
        direction = (
            selected_item.direction
            if claim_aware_ranking and selected_item is not None
            else _cluster_direction(cluster, item_by_id, decisions)
        )
        if direction is None:
            # Scout skip remains an audit-preserved discovery decision, not an acquisition.
            continue
        if (
            direction_target is not None
            and usable_by_direction.get(direction, 0) >= direction_target
        ):
            continue
        shortlisted_cluster_ids.add(cluster.cluster_id)
        if (
            not capture_aware
            and {cluster.preferred_url, cluster.canonical_url, *cluster.alternate_urls}
            & acquired_urls
        ):
            duplicate_cluster_ids.add(cluster.cluster_id)
            continue
        acquire = _acquire_cluster_usable if capture_aware else _acquire_cluster
        source, cluster_attempts = acquire(
            run_id=discovery_output.run_id,
            cluster=cluster,
            direction=direction,
            primary=wigolo_provider,
            fallback=firecrawl_provider,
            policy=policy,
            retrieved_at=completed_at,
            cancellation_requested=cancellation_requested,
            preferred_locations=_capture_locations(
                cluster, item_by_id, selected_item if claim_aware_ranking else None
            )
            if ranking is not None
            else (),
            **{
                "db_path": db_path,
                "artifact_key": artifact_key,
                "tried_urls": tried_urls,
                "excluded_capture_urls": excluded_capture_urls,
            }
            if capture_aware
            else {},
        )
        if capture_aware and not cluster_attempts:
            duplicate_cluster_ids.add(cluster.cluster_id)
        attempts.extend(cluster_attempts)
        if source is None:
            continue
        acquired_urls.update(
            {source.snapshot.source_url}
            if capture_aware
            else {
                cluster.preferred_url,
                cluster.canonical_url,
                *cluster.alternate_urls,
                source.snapshot.source_url,
            }
        )
        acquired.append(source)
        probe, survivor = _probe_acquired_source(
            source,
            discovery_output.directions,
            policy.policy_identity,
            exact_claim,
            asserted_components,
            target_gaps,
        )
        probes.append(probe)
        if survivor is not None:
            survivors.append(survivor)
            usable_by_direction[direction] = usable_by_direction.get(direction, 0) + 1
    if capture_aware:
        _raise_if_cancelled(cancellation_requested)
    output = V2AcquisitionProbeOutput(
        run_id=discovery_output.run_id,
        directions=discovery_output.directions,
        acquisitions=tuple(acquired),
        attempts=tuple(attempts),
        probes=tuple(probes),
        survivors=tuple(survivors),
        policy_identity=policy.policy_identity,
        completed_at=completed_at,
    )
    if ranking is not None:
        if not capture_aware:
            duplicate_cluster_ids.update(
                cluster.cluster_id
                for cluster in discovery_output.clusters
                if cluster.cluster_id not in excluded_cluster_ids
                and {cluster.preferred_url, cluster.canonical_url, *cluster.alternate_urls}
                & acquired_urls
            )
        shortlisted = shortlisted_cluster_ids
        fetched = {item.cluster_id for item in acquired}
        usable = {item.cluster_id for item in survivors}
        dispositions = tuple(
            V2ClusterAcquisitionDisposition(
                cluster_id=cluster.cluster_id,
                shortlisted=cluster.cluster_id in shortlisted,
                disposition="usable"
                if cluster.cluster_id in usable
                else "fetched_unusable"
                if cluster.cluster_id in fetched
                else "duplicate"
                if cluster.cluster_id in duplicate_cluster_ids
                else "unavailable"
                if cluster.cluster_id in shortlisted
                else "excluded_prior"
                if cluster.cluster_id in excluded_cluster_ids
                else "not_scouted"
                if not any(item_id in decisions for item_id in cluster.item_ids)
                else "scout_skipped"
                if not any(
                    decisions.get(item_id) in {"retrieve", "maybe"} for item_id in cluster.item_ids
                )
                else "cap_prevented",
            )
            for cluster in discovery_output.clusters
        )
        audit = V2AcquisitionRankingAudit(
            run_id=discovery_output.run_id,
            ranking_identity=ranking.ranking_identity,
            round_number=round_number,
            raw_hits=raw_hit_counts(db_path, discovery_output.run_id).get(round_number, 0),
            deduplicated_works=len(discovery_output.clusters),
            scouted_candidates=len(decisions),
            acquisition_shortlisted_clusters=len(shortlisted),
            fetched_documents=len(acquired),
            usable_survivors=len(survivors),
            dispositions=dispositions,
        )
        if (
            prior_audit is not None
            and V2AcquisitionRankingAudit.model_validate_json(prior_audit.payload_json) != audit
        ):
            raise ValueError("partial acquisition audit differs from its saved captures")
        artifacts = (
            (f"metadata-acquisition-v2-round-{round_number}", audit, completed_at),
            (artifact_key, output, completed_at),
        )
    else:
        if prior_audit is not None:
            raise ValueError("partial acquisition audit requires its ranked discovery input")
        artifacts = ((artifact_key, output, completed_at),)
    insert_v2_artifact_batch(db_path, artifacts)
    return V2AcquisitionProbeRunResult(output=output, resumed=False)


def _probe_acquired_source(
    source: V2AcquiredSource,
    directions: ResearchDirections,
    policy_identity: str,
    exact_claim: str | None,
    asserted_components: tuple[str, ...],
    target_gaps: tuple[str, ...],
) -> tuple[V2ProbeResult, V2SurvivingSource | None]:
    try:
        if policy_identity == V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY:
            probe = probe_snapshot(
                snapshot=source.snapshot,
                cluster_id=source.cluster_id,
                policy_identity=policy_identity,
            )
        else:
            probe = probe_snapshot(
                snapshot=source.snapshot,
                cluster_id=source.cluster_id,
            )
    except Exception as exc:
        probe = V2ProbeResult(
            cluster_id=source.cluster_id,
            snapshot_id=source.snapshot.snapshot_id,
            snapshot_sha256=source.snapshot.snapshot_sha256,
            succeeded=False,
            failure=f"{type(exc).__name__}: {exc}"[:500],
        )
    if policy_identity in {
        V2_CLAIM_PREVIEW_PROBE_POLICY_IDENTITY,
        V2_USABLE_CAPTURE_PROBE_POLICY_IDENTITY,
        V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY,
    }:
        require_body = policy_identity == V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY
        key = f"acquisition-preview/{source.cluster_id}/{source.snapshot.snapshot_id}"
        request = V2PreviewRequest(
            run_id=source.snapshot.run_id,
            artifact_id=discovery_id(source.snapshot.run_id, "V2PreviewRequest", key),
            identity_key=key,
            exact_claim=exact_claim,
            direction=source.direction,
            directions=directions,
            source_id=source.cluster_id,
            snapshot_id=source.snapshot.snapshot_id,
            snapshot_hash=source.snapshot.snapshot_sha256,
            preview_identity="source-claim-preview-v2",
            asserted_components=asserted_components,
            target_gaps=target_gaps,
        )
        preview = build_claim_preview(request, source.snapshot, require_body=require_body)
        abstract_only = require_body and preview.content_classification == "abstract_only"
        if abstract_only or not preview.capture_usable:
            probe = V2ProbeResult(
                cluster_id=source.cluster_id,
                snapshot_id=source.snapshot.snapshot_id,
                snapshot_sha256=source.snapshot.snapshot_sha256,
                succeeded=False,
                failure="abstract_only" if abstract_only else preview.reason,
                preview=preview,
            )
        else:
            capture_spans = build_capture_windows(
                source.snapshot, allow_abstract_only=not require_body
            )
            capture_text = " ".join(span.text for span in capture_spans)
            minimum_words = (
                CURRENT_QUOTE_LENGTH_POLICY.statistical_min_words
                if has_statistical_markers(capture_text)
                else CURRENT_QUOTE_LENGTH_POLICY.non_statistical_min_words
            )
            useful = bool(capture_spans) and count_words(capture_text) >= minimum_words
            selected = (
                tuple(
                    span for span in preview.spans if not require_body or span.section != "abstract"
                )
                or capture_spans
            )
            probe = V2ProbeResult(
                cluster_id=source.cluster_id,
                snapshot_id=source.snapshot.snapshot_id,
                snapshot_sha256=source.snapshot.snapshot_sha256,
                succeeded=useful,
                failure=None
                if useful
                else "acquired snapshot cannot meet the minimum quote length",
                preview=preview,
                passages=tuple(
                    V2ProbePassage(
                        passage_id=str(
                            uuid5(
                                NAMESPACE_URL,
                                f"researchassistant-v2-probe-v3::{source.snapshot.snapshot_id}::{span.start}::{span.end}",
                            )
                        ),
                        snapshot_id=source.snapshot.snapshot_id,
                        snapshot_sha256=source.snapshot.snapshot_sha256,
                        source_cluster_id=source.cluster_id,
                        start_char=span.start,
                        end_char=span.end,
                        text=span.text,
                        score=preview.relevance_score,
                        signals=span.relevance_signals,
                    )
                    for span in selected
                )
                if useful
                else (),
            )
    survivor = (
        V2SurvivingSource(
            cluster_id=source.cluster_id,
            direction=source.direction,
            snapshot_id=source.snapshot.snapshot_id,
            snapshot_sha256=source.snapshot.snapshot_sha256,
            passage_ids=tuple(passage.passage_id for passage in probe.passages),
        )
        if probe.succeeded and probe.passages
        else None
    )
    return probe, survivor


def acquisition_artifact_key(round_number: int) -> str:
    return (
        V2_ACQUISITION_PROBE_ARTIFACT_KEY
        if round_number == 1
        else "post-phase-13-round-4-acquisition-probe-v1"
        if round_number == 4
        else f"phase-7-round-{round_number}-acquisition-probe"
    )


def _discovery_round(output: V2DiscoveryScoutOutput) -> int:
    rounds = {item.round_number for item in output.items}
    if not rounds:
        raise ValueError("v2 discovery output requires at least one item")
    if len(rounds) != 1:
        raise ValueError("v2 discovery output cannot mix research rounds")
    round_number = rounds.pop()
    if round_number < 1 or round_number > 4:
        raise ValueError("v2 acquisition permits only research rounds 1 through 4")
    return round_number


def probe_snapshot(
    *,
    snapshot: SourceSnapshot,
    cluster_id: UUID,
    policy_identity: Literal[
        "researchassistant-v2-phase-5-acquisition-probe-v1",
        "researchassistant-v2-phase-5-acquisition-probe-v2",
    ] = V2_ACQUISITION_PROBE_POLICY_IDENTITY,
) -> V2ProbeResult:
    """Return two to five exact, cheaply ranked snapshot passages when text permits."""
    if policy_identity not in {
        V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY,
        V2_ACQUISITION_PROBE_POLICY_IDENTITY,
    }:
        raise ValueError("unsupported v2 acquisition Probe policy identity")
    spans = fresh_sentence_spans(snapshot.normalized_text)
    if not spans:
        return V2ProbeResult(
            cluster_id=cluster_id,
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
            succeeded=policy_identity == V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY,
            failure=(
                None
                if policy_identity == V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY
                else "acquired snapshot has no selectable sentences"
            ),
        )
    candidates = [
        (score, start, end, text, signals)
        for index, (start, end, text) in enumerate(
            (span.start_char, span.end_char, span.text) for span in spans
        )
        for score, signals in (_passage_score(text=text, index=index, total=len(spans)),)
    ]
    substantive_candidates = [
        item
        for item in candidates
        if _is_substantive_passage(item[3], policy_identity=policy_identity)
    ]
    if substantive_candidates:
        candidates = substantive_candidates
    elif policy_identity != V2_ACQUISITION_PROBE_LEGACY_POLICY_IDENTITY:
        return V2ProbeResult(
            cluster_id=cluster_id,
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
            succeeded=False,
            failure="acquired snapshot contains no substantive passages",
        )
    if policy_identity == V2_ACQUISITION_PROBE_POLICY_IDENTITY:
        quoteable_text = " ".join(item[3] for item in substantive_candidates)
        minimum_words = (
            CURRENT_QUOTE_LENGTH_POLICY.statistical_min_words
            if has_statistical_markers(quoteable_text)
            else CURRENT_QUOTE_LENGTH_POLICY.non_statistical_min_words
        )
        if count_words(quoteable_text) < minimum_words:
            return V2ProbeResult(
                cluster_id=cluster_id,
                snapshot_id=snapshot.snapshot_id,
                snapshot_sha256=snapshot.snapshot_sha256,
                succeeded=False,
                failure="acquired snapshot cannot meet the minimum quote length",
            )
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    selected = sorted(candidates[: min(5, len(candidates))], key=lambda item: item[1])
    passages = tuple(
        V2ProbePassage(
            passage_id=str(
                uuid5(
                    NAMESPACE_URL,
                    f"researchassistant-v2-probe::{snapshot.snapshot_id}::{start}::{end}",
                )
            ),
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
            source_cluster_id=cluster_id,
            start_char=start,
            end_char=end,
            text=text,
            score=score,
            signals=signals,
        )
        for score, start, end, text, signals in selected
    )
    return V2ProbeResult(
        cluster_id=cluster_id,
        snapshot_id=snapshot.snapshot_id,
        snapshot_sha256=snapshot.snapshot_sha256,
        succeeded=True,
        passages=passages,
    )


def _acquire_cluster(
    *,
    run_id: UUID,
    cluster: SourceCluster,
    direction: ResearchDirection,
    primary: ScraperProvider | None,
    fallback: ScraperProvider | None,
    policy: V2AcquisitionPolicy,
    retrieved_at: datetime,
    cancellation_requested: Callable[[], bool] | None,
    preferred_locations: tuple[str, ...] = (),
) -> tuple[V2AcquiredSource | None, tuple[V2AcquisitionAttempt, ...]]:
    attempts: list[V2AcquisitionAttempt] = []
    urls = tuple(
        dict.fromkeys((*preferred_locations, cluster.preferred_url, *cluster.alternate_urls))
    )[: policy.max_urls_per_cluster]
    for url in urls:
        _raise_if_cancelled(cancellation_requested)
        response: ScrapeResponse | None = None
        primary_error: ScraperProviderError | None = None
        if primary is None:
            attempts.append(
                _failed_attempt(
                    cluster.cluster_id,
                    url,
                    V2AcquisitionProvider.WIGOLO,
                    "unavailable",
                    "Wigolo is unavailable",
                )
            )
        else:
            try:
                _raise_if_cancelled(cancellation_requested)
                response = primary.scrape(
                    ScrapeRequest(url=url, timeout_seconds=policy.timeout_seconds)
                )
                _require_response(response)
                attempts.append(
                    _successful_attempt(cluster.cluster_id, url, V2AcquisitionProvider.WIGOLO)
                )
            except ScraperProviderError as exc:
                response = None
                primary_error = exc
                attempts.append(
                    _failed_attempt(
                        cluster.cluster_id,
                        url,
                        V2AcquisitionProvider.WIGOLO,
                        exc.code,
                        str(exc) or exc.code,
                    )
                )
            except Exception as exc:
                response = None
                attempts.append(
                    _failed_attempt(
                        cluster.cluster_id,
                        url,
                        V2AcquisitionProvider.WIGOLO,
                        type(exc).__name__,
                        str(exc) or "Wigolo acquisition failed",
                    )
                )
        if response is None and _can_fallback(primary_error, fallback, policy):
            try:
                _raise_if_cancelled(cancellation_requested)
                response = fallback.scrape(  # type: ignore[union-attr]
                    ScrapeRequest(
                        url=url,
                        timeout_seconds=policy.timeout_seconds,
                        verified_preflight=primary_error.verified_preflight,
                    )
                )
                _require_response(response)
                attempts.append(
                    _successful_attempt(cluster.cluster_id, url, V2AcquisitionProvider.FIRECRAWL)
                )
            except ScraperProviderError as exc:
                response = None
                attempts.append(
                    _failed_attempt(
                        cluster.cluster_id,
                        url,
                        V2AcquisitionProvider.FIRECRAWL,
                        exc.code,
                        str(exc) or exc.code,
                    )
                )
            except Exception as exc:
                response = None
                attempts.append(
                    _failed_attempt(
                        cluster.cluster_id,
                        url,
                        V2AcquisitionProvider.FIRECRAWL,
                        type(exc).__name__,
                        str(exc) or "Firecrawl acquisition failed",
                    )
                )
        if response is not None:
            snapshot = _snapshot_from_response(run_id, cluster, url, response, retrieved_at)
            return (
                V2AcquiredSource(
                    cluster_id=cluster.cluster_id,
                    direction=direction,
                    snapshot=snapshot,
                    provider=(
                        V2AcquisitionProvider.FIRECRAWL
                        if attempts[-1].provider is V2AcquisitionProvider.FIRECRAWL
                        else V2AcquisitionProvider.WIGOLO
                    ),
                ),
                tuple(attempts),
            )
    return None, tuple(attempts)


def _capture_is_readable(
    snapshot: SourceSnapshot,
    *,
    allow_abstract_only: bool = True,
) -> bool:
    """Use only observable source text, independently of claim terms or conclusions."""
    if not capture_is_usable(snapshot, allow_abstract_only=allow_abstract_only):
        return False
    spans = build_capture_windows(snapshot, allow_abstract_only=allow_abstract_only)
    text = " ".join(span.text for span in spans)
    minimum_words = (
        CURRENT_QUOTE_LENGTH_POLICY.statistical_min_words
        if has_statistical_markers(text)
        else CURRENT_QUOTE_LENGTH_POLICY.non_statistical_min_words
    )
    return bool(spans) and count_words(text) >= minimum_words


def _capture_attempt(
    *,
    db_path: str,
    key: str,
    start: V2AcquisitionCaptureStart,
    cluster: SourceCluster,
    provider: ScraperProvider | None,
    cancellation_requested: Callable[[], bool] | None,
    clock: Callable[[], datetime] | None = None,
) -> V2AcquisitionCaptureCompletion | None:
    try:
        saved_start = V2AcquisitionCaptureStart.model_validate_json(
            read_v2_artifact(db_path, start.run_id, f"{key}/start").payload_json
        )
    except KeyError:
        saved_start = None
    allow_abstract_only = start.policy_identity != V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY
    captured_response: V2AcquisitionCaptureResponse | None = None
    if saved_start is not None:
        # Restart timestamps may differ; dispatch controls and ownership may not.
        if saved_start.model_copy(update={"started_at": start.started_at}) != start:
            raise ValueError("acquisition dispatch identity changed; use a new run")
        start = saved_start
        try:
            completed = V2AcquisitionCaptureCompletion.model_validate_json(
                read_v2_artifact(db_path, start.run_id, f"{key}/completion").payload_json
            )
        except KeyError:
            try:
                captured_response = V2AcquisitionCaptureResponse.model_validate_json(
                    read_v2_artifact(db_path, start.run_id, f"{key}/response").payload_json
                )
            except KeyError as exc:
                if clock is None:
                    raise ValueError(
                        "acquisition attempt outcome is unknown; use a new run"
                    ) from exc
                return V2AcquisitionCaptureCompletion(
                    run_id=start.run_id,
                    start=start,
                    attempt=_failed_attempt(
                        start.cluster_id,
                        start.url,
                        start.provider,
                        "unknown_outcome",
                        "Interrupted capture remains consumed",
                    ),
                )
            if captured_response.start != saved_start or captured_response.run_id != start.run_id:
                raise ValueError("acquisition response differs from persisted dispatch") from None
        else:
            if completed.start != saved_start:
                raise ValueError("acquisition completion differs from persisted dispatch")
            if completed.source is not None and completed.readable != _capture_is_readable(
                completed.source.snapshot, allow_abstract_only=allow_abstract_only
            ):
                raise ValueError("persisted capture readability differs from snapshot")
            return completed

    if captured_response is None:
        if provider is None:
            return None
        _raise_if_cancelled(cancellation_requested)

        def write_intent() -> None:
            insert_v2_artifact(db_path, f"{key}/start", start, start.started_at)

        defer_intent(provider, write_intent)
        timer = monotonic()
        response: ScrapeResponse | None = None
        context: VerifiedAcquisitionPreflight | None = None
        try:
            response = provider.scrape(
                ScrapeRequest(
                    url=start.url,
                    timeout_seconds=start.timeout_seconds,
                    verified_preflight=start.verified_preflight,
                    reuse_verified_html=start.reuse_verified_html,
                )
            )
            _require_response(response)
            attempt = _successful_attempt(start.cluster_id, start.url, start.provider)
        except V2CancellationRequested:
            # Cancellation during invocation may have unknown physical exposure.
            raise
        except ScraperProviderError as exc:
            context = exc.verified_preflight
            attempt = _failed_attempt(
                start.cluster_id, start.url, start.provider, exc.code, str(exc) or exc.code
            )
        except Exception as exc:
            response = None
            attempt = _failed_attempt(
                start.cluster_id,
                start.url,
                start.provider,
                type(exc).__name__,
                str(exc) or "acquisition failed",
            )
        captured_response = V2AcquisitionCaptureResponse(
            run_id=start.run_id,
            start=start,
            attempt=attempt,
            response=response,
            verified_preflight=context,
            finished_at=clock() if clock is not None else None,
            latency_ms=(monotonic() - timer) * 1000 if clock is not None else None,
        )
        insert_v2_artifact(
            db_path,
            f"{key}/response",
            captured_response,
            captured_response.finished_at or start.started_at,
        )
    response = captured_response.response
    attempt = captured_response.attempt
    context = captured_response.verified_preflight
    source = None
    if response is not None and response.text.strip():
        snapshot = _snapshot_from_response(
            start.run_id, cluster, start.url, response, start.started_at
        )
        # Different locations/methods may return identical text or redirect targets.
        # Each attempted capture owns a separate immutable snapshot identity.
        snapshot = snapshot.model_copy(
            update={
                "snapshot_id": uuid5(NAMESPACE_URL, f"{start.run_id}::{key}::snapshot"),
                "retrieval_attempt_id": uuid5(NAMESPACE_URL, f"{start.run_id}::{key}::retrieval"),
            }
        )
        source = V2AcquiredSource(
            cluster_id=start.cluster_id,
            direction=start.direction,
            snapshot=snapshot,
            provider=start.provider,
        )
    completed = V2AcquisitionCaptureCompletion(
        run_id=start.run_id,
        start=start,
        attempt=attempt,
        response=response,
        source=source,
        readable=source is not None
        and _capture_is_readable(source.snapshot, allow_abstract_only=allow_abstract_only),
        verified_preflight=context,
        finished_at=captured_response.finished_at,
        latency_ms=captured_response.latency_ms,
    )
    insert_v2_artifact(
        db_path, f"{key}/completion", completed, clock() if clock is not None else start.started_at
    )
    return completed


def _acquire_cluster_usable(
    *,
    db_path: str,
    artifact_key: str,
    tried_urls: set[str],
    run_id: UUID,
    cluster: SourceCluster,
    direction: ResearchDirection,
    primary: ScraperProvider | None,
    fallback: ScraperProvider | None,
    policy: V2AcquisitionPolicy,
    retrieved_at: datetime,
    cancellation_requested: Callable[[], bool] | None,
    preferred_locations: tuple[str, ...] = (),
    excluded_capture_urls: frozenset[str] = frozenset(),
    clock: Callable[[], datetime] | None = None,
    planned_locations: tuple[str, ...] | None = None,
) -> tuple[V2AcquiredSource | None, tuple[V2AcquisitionAttempt, ...]]:
    attempts: list[V2AcquisitionAttempt] = []
    last_capture: V2AcquiredSource | None = None
    abstract_capture: V2AcquiredSource | None = None
    require_body = policy.policy_identity == V2_ARTICLE_BODY_PROBE_POLICY_IDENTITY
    urls = (
        planned_locations
        if planned_locations is not None
        else tuple(
            url
            for url in dict.fromkeys(
                (*preferred_locations, cluster.preferred_url, *cluster.alternate_urls)
            )
            if not excluded_capture_urls
            or canonical_discovery_url(url) not in excluded_capture_urls
        )[: policy.max_urls_per_cluster]
    )
    for url in urls:
        _raise_if_cancelled(cancellation_requested)
        if url in tried_urls:
            continue
        tried_urls.add(url)
        context = None
        for method, provider in (
            (V2AcquisitionProvider.WIGOLO, primary),
            (V2AcquisitionProvider.FIRECRAWL, fallback),
        ):
            start = V2AcquisitionCaptureStart(
                run_id=run_id,
                cluster_id=cluster.cluster_id,
                direction=direction,
                url=url,
                provider=method,
                timeout_seconds=policy.timeout_seconds,
                policy_identity=policy.policy_identity,
                started_at=clock() if clock is not None else retrieved_at,
                verified_preflight=context,
                reuse_verified_html=clock is not None and method is V2AcquisitionProvider.WIGOLO,
            )
            location_hash = sha256(url.encode()).hexdigest()
            key = f"{artifact_key}/captures/{cluster.cluster_id}/{location_hash}/{method.value}"
            captured = _capture_attempt(
                db_path=db_path,
                key=key,
                start=start,
                cluster=cluster,
                provider=provider,
                cancellation_requested=cancellation_requested,
                clock=clock,
            )
            if captured is None:
                if method is V2AcquisitionProvider.WIGOLO:
                    attempts.append(
                        _failed_attempt(
                            cluster.cluster_id, url, method, "unavailable", "Wigolo is unavailable"
                        )
                    )
                break
            attempts.append(captured.attempt)
            if captured.response is not None:
                tried_urls.add(captured.response.resolved_url)
            if captured.source is not None:
                last_capture = captured.source
            if captured.readable:
                return captured.source, tuple(attempts)
            if (
                require_body
                and abstract_capture is None
                and captured.source is not None
                and capture_content_classification(captured.source.snapshot) == "abstract_only"
            ):
                abstract_capture = captured.source
            # Fallback stays optional and needs independently verified HTML identity.
            # A shell is an extraction failure, never a claim-relevance failure.
            context = captured.verified_preflight
            if captured.response is not None:
                provenance = captured.response.media_type_provenance
                if (
                    provenance.verified_media_type == "text/html"
                    and provenance.verified_source_url == captured.response.resolved_url
                ):
                    context = VerifiedAcquisitionPreflight(
                        original_url=captured.response.original_url or url,
                        resolved_url=captured.response.resolved_url,
                        canonical_url=captured.response.canonical_url,
                        media_type="text/html",
                    )
            error = ScraperProviderError(
                AcquisitionFailureCode.EXTRACTION
                if captured.response is not None
                else captured.attempt.failure_code or "unknown",
                "capture is unreadable",
                verified_preflight=context,
            )
            if not (
                policy.allow_firecrawl_fallback
                and error.code in _FALLBACK_FAILURE_CODES
                and context is not None
            ):
                break
    return abstract_capture or last_capture, tuple(attempts)


def _raise_if_cancelled(callback: Callable[[], bool] | None) -> None:
    if callback is not None and callback():
        raise V2CancellationRequested("v2 cancellation was observed before acquisition work")


def _snapshot_from_response(
    run_id: UUID,
    cluster: SourceCluster,
    requested_url: str,
    response: ScrapeResponse,
    retrieved_at: datetime,
) -> SourceSnapshot:
    if not response.text.strip():
        raise ValueError("acquisition returned empty normalized text")
    snapshot_id = uuid5(
        NAMESPACE_URL,
        "researchassistant-v2-snapshot::"
        f"{run_id}::{cluster.cluster_id}::{response.resolved_url}::"
        f"{response.snapshot_sha256 or response.text}",
    )
    return build_source_snapshot(
        run_id=run_id,
        retrieval_attempt_id=uuid5(
            NAMESPACE_URL,
            f"researchassistant-v2-retrieval::{run_id}::{cluster.cluster_id}::{requested_url}",
        ),
        snapshot_id=snapshot_id,
        source_url=response.resolved_url,
        original_url=response.original_url or requested_url,
        canonical_url=response.canonical_url,
        retrieved_at=retrieved_at,
        normalized_text=response.text,
        truncated=response.truncated,
        normalization_version=response.normalization_version,
        acquisition_version=response.acquisition_version,
        provider_name=response.provider_name,
        provider_version=response.provider_version,
        media_type_provenance=response.media_type_provenance,
        created_at=retrieved_at,
    )


def _cluster_order(
    cluster: SourceCluster, item_by_id: dict[UUID, object], decisions: dict[UUID, str]
) -> tuple[int, int, str]:
    decision_order = {"retrieve": 0, "maybe": 1, "skip": 2}
    members = [item_by_id[item_id] for item_id in cluster.item_ids]
    return (
        min(decision_order.get(decisions.get(member.item_id, "skip"), 2) for member in members),
        min(member.provider_rank for member in members),
        cluster.canonical_url,
    )


def prior_publication_clusters(
    db_path: str,
    discovery: V2DiscoveryScoutOutput,
    round_number: int,
    *,
    recover_incomplete: bool,
) -> tuple[frozenset[UUID], frozenset[UUID], frozenset[str]]:
    """Return adequate matches, incomplete matches, and previously attempted locations."""
    current = _publication_keys(discovery)
    candidates = set(current.values())
    captured: dict[tuple[str, str], SourceSnapshot] = {}
    attempted_urls: set[str] = set()
    for number in range(1, round_number):
        discovery_key, acquisition_key = discovery_round_keys(number)
        prior = V2DiscoveryScoutOutput.model_validate_json(
            read_v2_artifact(db_path, discovery.run_id, discovery_key).payload_json
        )
        acquisition = V2AcquisitionProbeOutput.model_validate_json(
            read_v2_artifact(db_path, discovery.run_id, acquisition_key).payload_json
        )
        if prior.run_id != discovery.run_id or acquisition.run_id != discovery.run_id:
            raise ValueError("prior publication lookup cannot mix runs")
        prior_keys = _publication_keys(prior)
        snapshots = {
            source.snapshot.snapshot_id: source.snapshot for source in acquisition.acquisitions
        }
        attempted_urls.update(canonical_discovery_url(item.url) for item in acquisition.attempts)
        attempted_urls.update(
            canonical_discovery_url(snapshot.source_url) for snapshot in snapshots.values()
        )
        for survivor in sorted(
            acquisition.survivors,
            key=lambda row: (-snapshots[row.snapshot_id].word_count, str(row.cluster_id)),
        ):
            key = prior_keys.get(survivor.cluster_id)
            if key is not None and key in candidates:
                doi, title = key
                snapshot = snapshots[survivor.snapshot_id]
                if confirmed_paper_anchor(snapshot, title, (doi,)):
                    first = captured.get(key)
                    if first is None or (
                        canonical_discovery_url(first.source_url)
                        != canonical_discovery_url(snapshot.source_url)
                        and fuller_paper_capture(first, snapshot)
                    ):
                        captured[key] = snapshot
    adequate, incomplete = set(), set()
    for cluster_id, key in current.items():
        if key in captured:
            destination = incomplete if recover_incomplete and captured[key].truncated else adequate
            destination.add(cluster_id)
    return frozenset(adequate), frozenset(incomplete), frozenset(attempted_urls)


def _publication_keys(discovery: V2DiscoveryScoutOutput) -> dict[UUID, tuple[str, str]]:
    items = {item.item_id: item for item in discovery.items}
    keys = {}
    for cluster in discovery.clusters:
        members = tuple(items[item_id] for item_id in cluster.item_ids)
        titles = {paper_title_key(member.title) for member in members} - {""}
        try:
            dois = {normalize_doi(member.doi) for member in members if member.doi}
        except ValueError:
            continue
        if len(dois) == len(titles) == 1 and len(title := next(iter(titles))) >= 24:
            keys[cluster.cluster_id] = (next(iter(dois)), title)
    return keys


def _capture_scout_decisions(discovery: V2DiscoveryScoutOutput) -> dict[UUID, ScoutItem]:
    scout = {item.item_id: item for batch in discovery.scout_batches for item in batch.items}
    for link in discovery.late_mirrors:
        owner = scout.get(link.scouted_item_id)
        if owner is not None:
            scout[link.item_id] = owner.model_copy(update={"item_id": link.item_id})
    return scout


def _capture_candidate_ids(
    discovery: V2DiscoveryScoutOutput, ranking: V2MetadataRankingArtifact
) -> tuple[UUID, ...]:
    scout = _capture_scout_decisions(discovery)
    eligible = sorted(
        (
            rank
            for rank in ranking.ranks
            if rank.item_id in scout and scout[rank.item_id].decision.value != "skip"
        ),
        key=lambda rank: (scout[rank.item_id].decision.value == "maybe", rank.rank),
    )
    if ranking.ranking_identity not in CLAIM_RANKING_IDENTITIES:
        reranked = tuple(
            rank.model_copy(update={"rank": index}) for index, rank in enumerate(eligible, 1)
        )
        return fair_ranked_ids(reranked, len(reranked))
    if not eligible:
        return ()

    # Give one strong counterevidence lead and one strong gap lead early chances.
    # Both use the existing cap. Unsupported tags confer no priority.
    first = eligible[0].item_id
    counter = next(
        (
            rank.item_id
            for rank in eligible
            if scout[rank.item_id].decision.value == "retrieve"
            and scout[rank.item_id].rationale.casefold().startswith("counterevidence:")
            and (rank.directness or 0) >= 0.65
            and (rank.method_fit or 0) >= 0.8
        ),
        None,
    )
    gap = next(
        (
            rank.item_id
            for rank in eligible
            if scout[rank.item_id].decision.value == "maybe"
            and scout[rank.item_id].rationale.casefold().startswith("material gap:")
            and (rank.directness or 0) >= 0.6
            and (rank.method_fit or 0) >= 0.8
        ),
        None,
    )
    return tuple(
        dict.fromkeys(
            (
                first,
                *(item for item in (counter, gap) if item is not None),
                *(rank.item_id for rank in eligible),
            )
        )
    )


def _capture_locations(
    cluster: SourceCluster,
    items: dict[UUID, NormalizedDiscoveryItem],
    selected: NormalizedDiscoveryItem | None,
) -> tuple[str, ...]:
    members = (
        tuple(dict.fromkeys((selected.item_id, *cluster.item_ids)))
        if selected
        else cluster.item_ids
    )
    locations = {cluster.preferred_url, *cluster.alternate_urls}
    return tuple(
        dict.fromkeys(
            url
            for pdf_only in ((True, False) if selected else (True,))
            for item_id in members
            for url in _provider_full_text_locations(items[item_id], pdf_only=pdf_only)
            if url in locations
        )
    )


def _cluster_direction(
    cluster: SourceCluster, item_by_id: dict[UUID, object], decisions: dict[UUID, str]
) -> ResearchDirection | None:
    ranked = sorted(
        (item_by_id[item_id] for item_id in cluster.item_ids),
        key=lambda item: (
            {"retrieve": 0, "maybe": 1, "skip": 2}.get(decisions.get(item.item_id, "skip"), 2),
            item.provider_rank,
            str(item.item_id),
        ),
    )
    if not ranked or decisions.get(ranked[0].item_id, "skip") == "skip":
        return None
    return ranked[0].direction


def _can_fallback(
    error: ScraperProviderError | None,
    fallback: ScraperProvider | None,
    policy: V2AcquisitionPolicy,
) -> bool:
    return bool(
        policy.allow_firecrawl_fallback
        and fallback is not None
        and error is not None
        and error.code in _FALLBACK_FAILURE_CODES
        and error.verified_preflight is not None
    )


def _is_substantive_passage(text: str, *, policy_identity: str) -> bool:
    if _PAGE_CHROME_RE.search(text):
        return False
    if policy_identity == V2_ACQUISITION_PROBE_POLICY_IDENTITY and _PAGE_ERROR_RE.search(text):
        return False
    without_urls = _URL_TEXT_RE.sub(" ", text)
    words = re.findall(r"\b[\w'-]+\b", without_urls)
    if len(words) < 5:
        return False
    if re.fullmatch(
        r"\s*(?:home|menu|search|print|close|back|next|previous)\s*[.!]?\s*", text, re.I
    ):
        return False
    return any(character.isalpha() for character in without_urls)


def _passage_score(*, text: str, index: int, total: int) -> tuple[int, tuple[str, ...]]:
    signals: list[str] = ["opening" if index < 2 else "body"]
    score = 1
    if index >= max(0, total - 2) or _CONCLUSION_RE.search(text):
        score += 3
        signals.append("conclusion")
    if _NUMBER_RE.search(text):
        score += 2
        signals.append("numeric")
    if _CITATION_RE.search(text):
        score += 2
        signals.append("citation")
    score += min(3, len(text.split()) // 20)
    return score, tuple(signals)


def _successful_attempt(
    cluster_id: UUID, url: str, provider: V2AcquisitionProvider
) -> V2AcquisitionAttempt:
    return V2AcquisitionAttempt(cluster_id=cluster_id, url=url, provider=provider, succeeded=True)


def _failed_attempt(
    cluster_id: UUID, url: str, provider: V2AcquisitionProvider, code: str, message: str
) -> V2AcquisitionAttempt:
    return V2AcquisitionAttempt(
        cluster_id=cluster_id,
        url=url,
        provider=provider,
        succeeded=False,
        failure_code=code,
        failure_message=message,
    )


def _require_response(response: ScrapeResponse) -> None:
    if not isinstance(response, ScrapeResponse):
        raise TypeError("acquisition provider returned a non-ScrapeResponse value")
    if not response.text.strip():
        raise ScraperProviderError("empty_capture", "acquisition returned empty normalized text")


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _utc_now() -> datetime:
    return datetime.now(UTC)
