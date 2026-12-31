"""Resolve existing stage configuration into a secret-free V3 settings handoff."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from researchassistant.common.resources import PROMPT_NAMES, prompt_resource
from researchassistant.contracts.model_contracts import (
    DiscoveryProvider,
    ResearchControls,
)
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_rounds import V3RoundLimits
from researchassistant.contracts.v3_settings import (
    V3BudgetCeilings,
    V3ExpansionPermissions,
    V3LocalRetrieval,
    V3NamedIdentity,
    V3ProviderBudget,
    V3ProviderPermission,
    V3Setting,
    V3Settings,
    V3StageRoute,
)
from researchassistant.providers.model_choices import (
    V3StageModelSelections,
    completion_limit_for,
    v3_option_for,
    v3_stage_key,
)
from researchassistant.providers.pricing import v3_price_cap
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
)
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research.product_discovery import resolve_product_discovery
from researchassistant.research.query_execution import query_provider_budgets

if TYPE_CHECKING:
    from researchassistant.platform_support.desktop_settings import V3InterfaceSettings


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def packaged_prompt_identities() -> tuple[V3NamedIdentity, ...]:
    """Hash the executable prompt bytes actually available in this installation."""
    return tuple(
        V3NamedIdentity(
            name=name,
            version="packaged-v1",
            sha256=hashlib.sha256(prompt_resource(name).read_bytes()).hexdigest(),
        )
        for name in sorted(PROMPT_NAMES)
    )


def production_discovery_permissions(
    *,
    controls: ResearchControls,
    factory: V2ProductionFactoryConfig,
    bundle: V2ProductionProviderBundle,
) -> tuple[tuple[V3ProviderPermission, ...], tuple[V3ProviderBudget, ...]]:
    """Freeze actual discovery configuration and its provider-owned limits."""
    if factory.research_controls is not None and factory.research_controls != controls:
        raise ValueError("factory controls differ from resolved product controls")
    policy, modes = resolve_product_discovery(controls, factory.discovery_providers)
    if set(bundle.search_providers) != set(factory.discovery_providers):
        raise ValueError("provider bundle differs from factory configuration")
    actual = query_provider_budgets(
        factory.discovery_providers,
        bundle.search_providers,
        modes,
        discovery_policy=policy,
        request_limits=controls.provider_request_limits,
    )
    identity = V3NamedIdentity(
        name="production-provider-configuration",
        version="v2-factory-v1",
        sha256=factory.semantic_fingerprint_sha256(),
    )
    permissions = tuple(
        sorted(
            (
                V3ProviderPermission(
                    provider=b.provider.value,
                    enabled=True,
                    mode=modes[b.provider],
                    request_limit=b.max_requests,
                    configuration=identity,
                )
                for b in actual
            ),
            key=lambda item: item.provider,
        )
    )
    budgets = tuple(
        sorted(
            (
                V3ProviderBudget(
                    provider=b.provider.value,
                    max_cost_usd=b.max_cost_usd,
                    max_requests=b.max_requests,
                )
                for b in actual
            ),
            key=lambda item: item.provider,
        )
    )
    return permissions, budgets


def compose_production_v3_settings(
    *,
    directions: ResearchDirections,
    controls: ResearchControls,
    factory: V2ProductionFactoryConfig,
    bundle: V2ProductionProviderBundle,
    expansion_permissions: V3ExpansionPermissions,
    retention_allowlist: frozenset[str],
    acquisition_budgets: tuple[V3ProviderBudget, ...],
    capture_settings: tuple[V3Setting, ...],
    citation_budgets: tuple[V3ProviderBudget, ...] = (),
    citation_preferences: tuple[V3Setting, ...] = (),
    normalized_citations: bool = False,
    source_root: Path | None = None,
    normalized_pages: bool = False,
    semantic_retrieval: bool = True,
) -> V3Settings:
    """Compose a fresh snapshot from production inputs; never activate a run.

    Retention entries use ``discovery.<provider>`` or ``citation.<provider>``.
    Acquisition budgets and capture settings must be explicitly authorized by
    the caller; this function does not establish provider terms or licenses.
    """
    from researchassistant.common.resources import retrieval_directory
    from researchassistant.common.retrieval import retrieval_settings
    from researchassistant.contracts.query_compiler import V3_QUERY_COMPILER_ID
    from researchassistant.contracts.query_planning import (
        V2InitialPlannerConceptsOutput,
    )
    from researchassistant.contracts.research_discovery import ScoutBatch
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
    )
    from researchassistant.contracts.v3_analysis import AnalysisResponse
    from researchassistant.contracts.v3_director import DirectorDecision
    from researchassistant.contracts.v3_discovery import V3ScoutBatch
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.contracts.v3_synthesis import (
        CorrectionInput,
        Draft,
        ReviewResponse,
    )
    from researchassistant.contracts.v3_transition import SearchAnswer
    from researchassistant.providers.v3_citations import METHODS
    from researchassistant.runtime.application_runtime import repository_identity

    if not acquisition_budgets or not capture_settings:
        raise ValueError("explicit acquisition budgets and capture settings are required")
    if any(not setting.name.startswith(("capture.", "firecrawl.")) for setting in capture_settings):
        raise ValueError("capture settings must use capture.* or firecrawl.* names")
    permissions, discovery_budgets = production_discovery_permissions(
        controls=controls, factory=factory, bundle=bundle
    )
    discovery = {item.provider for item in permissions}
    citations = set(expansion_permissions.citation_providers)
    if any(name not in METHODS or not METHODS[name].available for name in citations):
        raise ValueError("citation provider is unavailable")
    allowed_retention = {f"discovery.{p}" for p in discovery} | {f"citation.{p}" for p in citations}
    if not retention_allowlist <= allowed_retention:
        raise ValueError("retention allowlist contains an unconfigured provider")
    extra = {b.provider: b for b in citation_budgets}
    if len(extra) != len(citation_budgets) or set(extra) != citations - discovery:
        raise ValueError("citation budgets must cover exactly the non-discovery citation providers")
    provider_budgets = tuple(
        sorted((*discovery_budgets, *citation_budgets), key=lambda b: b.provider)
    )
    retrieval = retrieval_settings(semantic_retrieval)
    root = retrieval_directory()
    for name, identity in (
        ("manifest.json", retrieval.embedding_model),
        ("tokenizer.json", retrieval.tokenizer),
        ("model_quantized.onnx", retrieval.embedding_weights),
    ):
        assert identity is not None
        with root.joinpath(name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != identity.sha256:
                raise ValueError(f"retrieval resource mismatch: {name}")
    source_hash = repository_identity(source_root).removeprefix("source-sha256:")
    source = V3NamedIdentity(name="runtime-source", version="source-sha256-v1", sha256=source_hash)
    compiler = V3NamedIdentity(
        name=V3_QUERY_COMPILER_ID, version=V3_QUERY_COMPILER_ID, sha256=source_hash
    )
    schemas = tuple(
        sorted(
            (
                V3NamedIdentity(
                    name=cls.__name__,
                    version="json-schema-v1",
                    sha256=_digest(cls.model_json_schema()),
                )
                for cls in (
                    V2InitialPlannerConceptsOutput,
                    ScoutBatch,
                    V3ScoutBatch,
                    DirectorDecision,
                    SearchAnswer,
                    V2SourceSelectionModelOutput,
                    FindingsResponse,
                    AnalysisResponse,
                    Draft,
                    ReviewResponse,
                    CorrectionInput,
                )
            ),
            key=lambda item: item.name,
        )
    )
    flags = tuple(
        V3Setting(
            name=f"{namespace}.{name}.storage",
            value=f"{namespace}.{name}" in retention_allowlist,
        )
        for namespace, names in (("discovery", discovery), ("citation", citations))
        for name in names
    )
    flags += (
        V3Setting(name="scout.claim_fit_v1", value=True),
        V3Setting(name="source.parallel_v1", value=True),
        V3Setting(name="release.review_required_v1", value=True),
    )
    flags += tuple(s for s in citation_preferences if s.name.startswith("citation.priority."))
    if normalized_citations:
        flags += tuple(
            V3Setting(name=f"citation.{provider}.normalized_v1", value=True)
            for provider in citations
        )
    if normalized_pages:
        if retention_allowlist:
            raise ValueError("normalized discovery cannot retain raw pages")
        flags += tuple(
            V3Setting(name=f"discovery.{provider}.normalized_v1", value=True)
            for provider in discovery
        )
        # Freeze the new collection and Exa request policy only for new executions.
        flags += (V3Setting(name="discovery.collection_v1", value=True),)
        if DiscoveryProvider.EXA.value in discovery:
            flags += tuple(
                V3Setting(name=f"discovery.exa.{field}", value=True)
                for field in (
                    "extras",
                    "capability_verified",
                    "price_verified",
                    "exclusions_v1",
                )
            )
    ranking = tuple(
        sorted(
            (*flags, V3Setting(name="ranking.top_three_weights", value="60,25,15")),
            key=lambda item: item.name,
        )
    )
    discovery_policy, _ = resolve_product_discovery(controls, factory.discovery_providers)
    thresholds = tuple(
        sorted(
            (
                *capture_settings,
                V3Setting(name="policy.rounds.max", value=6),
                V3Setting(name="policy.metadata_depth", value=discovery_policy.metadata_depth),
                V3Setting(
                    name="policy.sources_per_direction_per_round",
                    value=discovery_policy.sources_per_direction_per_round,
                ),
            ),
            key=lambda item: item.name,
        )
    )
    return compose_v3_settings(
        save_controls=normalized_pages,
        directions=directions,
        controls=controls,
        routing=factory.routing,
        providers=permissions,
        expansion_permissions=expansion_permissions,
        local_retrieval=retrieval,
        compiler=compiler,
        prompts=packaged_prompt_identities(),
        schemas=schemas,
        code_resources=(source,),
        ranking=ranking,
        thresholds=thresholds,
        budgets=V3BudgetCeilings(
            max_model_cost_usd=factory.ceilings.max_total_cost_usd,
            provider_budgets=provider_budgets,
            acquisition_budgets=tuple(sorted(acquisition_budgets, key=lambda b: b.provider)),
        ),
        round_limits=V3RoundLimits(
            physical_calls_per_run=factory.ceilings.max_physical_calls,
            model_tokens_per_run=factory.ceilings.max_total_tokens,
        ),
    )


def resolved_stage_routes(routing: V2RoutingConfig) -> tuple[V3StageRoute, ...]:
    """Freeze actual V3 routes and prices without adapter credentials."""
    if not isinstance(routing.stage_models, V3StageModelSelections):
        raise ValueError("V3 execution requires fresh V3 stage selections")
    result = []
    for stage, route in routing.preflight().routing:
        option = v3_option_for(routing.stage_models.for_stage(stage))
        if (
            route.logical_alias != option.id
            or route.physical_model != option.model
            or route.adapter_version != option.adapter_identity
            or route.provider_name != routing.configuration_for_stage(stage).config.provider_name
            or route.base_url != option.base_url
            or route.max_completion_tokens != completion_limit_for(stage)
            or route.price_cap != v3_price_cap(option.model, price_version=option.price_version)
        ):
            raise ValueError("resolved stage route differs from the selected V3 catalog option")
        url = urlsplit(route.base_url)
        if url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValueError("route URL cannot contain credentials, query or fragment")
        result.append(
            V3StageRoute(
                stage=v3_stage_key(stage),
                choice=route.logical_alias.value,
                provider=route.provider_name,
                adapter=route.adapter_version,
                model=route.physical_model,
                effort=option.reasoning_effort,
                fixed_thinking=option.fixed_thinking,
                completion_tokens=route.max_completion_tokens,
                route_sha256=_digest(route.model_dump(mode="json")),
                pricing_sha256=_digest(route.price_cap.model_dump(mode="json")),
            )
        )
    return tuple(sorted(result, key=lambda item: item.stage))


def compose_v3_settings(
    *,
    directions: ResearchDirections,
    controls: ResearchControls,
    routing: V2RoutingConfig,
    providers: tuple[V3ProviderPermission, ...],
    expansion_permissions: V3ExpansionPermissions,
    local_retrieval: V3LocalRetrieval,
    compiler: V3NamedIdentity,
    prompts: tuple[V3NamedIdentity, ...],
    schemas: tuple[V3NamedIdentity, ...],
    code_resources: tuple[V3NamedIdentity, ...],
    ranking: tuple[V3Setting, ...],
    thresholds: tuple[V3Setting, ...],
    budgets: V3BudgetCeilings,
    round_limits: V3RoundLimits,
    save_controls: bool = False,
) -> V3Settings:
    """Compose an internal snapshot; supplied future resource identities must be complete."""
    if controls.seed_expansion_enabled is None:
        raise ValueError("discovery expansion settings must be explicitly resolved")
    if controls.seed_expansion_enabled != expansion_permissions.seed_expansion_enabled:
        raise ValueError("expansion permission conflicts with resolved product controls")
    enabled = {item.provider for item in providers if item.enabled}
    if enabled != {item.value for item in controls.discovery_providers}:
        raise ValueError("provider permissions conflict with resolved product controls")
    limits = controls.provider_request_limits or {}
    for item in providers:
        if item.enabled and item.provider in limits and item.request_limit > limits[item.provider]:
            raise ValueError("provider permission exceeds configured ceiling")
    return V3Settings(
        directions=directions,
        providers=providers,
        expansion_permissions=expansion_permissions,
        local_retrieval=local_retrieval,
        routes=resolved_stage_routes(routing),
        routing_fingerprint=_digest(routing.fingerprint_payload()),
        controls_fingerprint=_digest(controls.model_dump(mode="json")),
        product_controls_json=controls.canonical_json() if save_controls else None,
        compiler=compiler,
        prompts=prompts,
        schemas=schemas,
        code_resources=code_resources,
        ranking=ranking,
        thresholds=thresholds,
        budgets=budgets,
        round_limits=round_limits,
    )


def citation_permissions(
    preferences: V3InterfaceSettings, *, allow_storage: frozenset[str]
) -> tuple[V3ExpansionPermissions, tuple[V3Setting, ...]]:
    """Resolve saved opt-ins independently of the ordinary search lanes.

    The caller supplies cleared retention policies and must provide one budget
    for each enabled service. PubMed and PMC share the text provider balance.
    """
    services = tuple(
        "pubmed" if p.value == "pubmed_pmc" else p.value
        for p in preferences.active_citation_providers()
    )
    enabled = preferences.seedExpansionEnabled
    flags = tuple(
        sorted(
            (
                setting
                for index, name in enumerate(services)
                for setting in (
                    V3Setting(name=f"citation.priority.{name}", value=index),
                    V3Setting(name=f"citation.{name}.storage", value=name in allow_storage),
                )
            ),
            key=lambda s: s.name,
        )
    )
    permissions = V3ExpansionPermissions(
        seed_expansion_enabled=enabled,
        citation_enabled=enabled,
        original_source_tracing_enabled=enabled,
        citation_providers=tuple(sorted(services)),
    )
    return permissions, flags
