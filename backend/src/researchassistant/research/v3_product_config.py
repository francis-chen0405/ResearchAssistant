"""Strict product-to-V3 settings boundary; does not authorize or start work."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path

from researchassistant.contracts.model_contracts import ResearchControls
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_settings import (
    V3ProviderBudget,
    V3Setting,
    V3Settings,
)
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig, FirecrawlConfig
from researchassistant.providers.firecrawl import FirecrawlAcquisitionAdapter
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
)
from researchassistant.providers.v3_citations import METHODS
from researchassistant.research.v3_settings import (
    citation_permissions,
    compose_production_v3_settings,
)

# Six nominated seeds, each with up to three graph relations or resolutions.
CITATION_REQUEST_LIMIT = 18
FIRECRAWL_REQUEST_LIMIT = 10


def capture_settings(config: CaptureConfig) -> tuple[V3Setting, ...]:
    """Freeze every actual capture parameter, including individual deadlines."""
    values = config.model_dump(mode="json")
    deadlines = values.pop("deadlines")
    return tuple(
        sorted(
            (
                V3Setting(name=f"capture.{name}", value=value)
                for name, value in (
                    *values.items(),
                    *((f"deadlines.{k}", v) for k, v in deadlines.items()),
                )
            ),
            key=lambda item: item.name,
        )
    )


def firecrawl_settings(config: FirecrawlConfig) -> tuple[V3Setting, ...]:
    """Freeze the configured acquisition adapter without its API key."""
    values = config.model_dump(mode="json", exclude={"api_key"})
    deadlines = values.pop("deadlines")
    return tuple(
        sorted(
            (
                V3Setting(name=f"firecrawl.{name}", value=value)
                for name, value in (
                    *values.items(),
                    *((f"deadlines.{k}", v) for k, v in deadlines.items()),
                )
            ),
            key=lambda item: item.name,
        )
    )


ACADEMIC_PROVIDERS = frozenset({"ncbi", "openalex", "unpaywall", "openalex_content"})


def academic_budgets(
    credentials: Mapping[str, str], max_sources: int
) -> tuple[V3ProviderBudget, ...]:
    """Freeze free lookup limits and any explicitly authorized content allowance."""
    budgets = [
        V3ProviderBudget(provider="ncbi", max_requests=3 * max_sources, max_cost_usd=Decimal(0))
    ]
    if credentials.get("OPENALEX_API_KEY", "").strip():
        budgets.append(
            V3ProviderBudget(provider="openalex", max_requests=max_sources, max_cost_usd=Decimal(0))
        )
        raw = credentials.get("OPENALEX_CONTENT_MAX_COST_USD", "").strip()
        if raw:
            try:
                cost = Decimal(raw)
            except InvalidOperation as exc:
                raise ValueError("Invalid OpenAlex content budget") from exc
            if not cost.is_finite() or cost < 0:
                raise ValueError("Invalid OpenAlex content budget")
            count = int(min(Decimal(max_sources * 2) * Decimal("0.01"), cost) / Decimal("0.01"))
            if count:
                budgets.append(
                    V3ProviderBudget(
                        provider="openalex_content",
                        max_requests=count,
                        max_cost_usd=Decimal("0.01") * count,
                    )
                )
    if credentials.get("UNPAYWALL_EMAIL", "").strip():
        budgets.append(
            V3ProviderBudget(
                provider="unpaywall", max_requests=max_sources, max_cost_usd=Decimal(0)
            )
        )
    return tuple(sorted(budgets, key=lambda b: b.provider))


def compose_product_v3_settings(
    *,
    directions: ResearchDirections,
    controls: ResearchControls,
    preferences: V3InterfaceSettings,
    factory: V2ProductionFactoryConfig,
    bundle: V2ProductionProviderBundle,
    capture: CaptureConfig,
    retention_allowlist: frozenset[str],
    acquisition_budgets: tuple[V3ProviderBudget, ...],
    source_root: Path | None = None,
    normalized_pages: bool = False,
) -> V3Settings:
    """Create an executable identity only from explicit, supported product inputs.

    Retention and acquisition limits are caller-owned authorizations, not defaults.
    Citation services use bounded normalized receipts and explicit provider
    ceilings. Raw provider responses are never retained by the dispatcher.
    """
    if (
        not isinstance(factory.wigolo, CaptureConfig)
        or factory.wigolo != capture
        or type(bundle.wigolo) is not WigoloAcquisitionAdapter
        or bundle.wigolo._config != capture
    ):
        raise ValueError("capture settings differ from actual factory and adapter")
    if preferences.seedExpansionEnabled != controls.seed_expansion_enabled:
        raise ValueError("saved expansion preference differs from product controls")
    if factory.routing.stage_models.model_dump(mode="json") != preferences.stageModels.model_dump(
        mode="json"
    ):
        raise ValueError("saved stage models differ from factory routes")
    names = {budget.provider for budget in acquisition_budgets}
    if capture.provider_name not in names or names - {capture.provider_name} - ACADEMIC_PROVIDERS:
        raise ValueError("unsupported acquisition budget")
    for budget in acquisition_budgets:
        if budget.provider in ACADEMIC_PROVIDERS:
            expected = (
                Decimal("0.01") * budget.max_requests
                if budget.provider == "openalex_content"
                else Decimal(0)
            )
            if budget.max_cost_usd != expected:
                raise ValueError("academic acquisition budget differs from its request price")
    permissions, citation_flags = citation_permissions(preferences, allow_storage=frozenset())
    if any(not METHODS[name].available for name in permissions.citation_providers):
        raise ValueError("citation provider is unavailable")
    discovery = {p.value for p in controls.discovery_providers}
    citation_budgets = tuple(
        V3ProviderBudget(
            provider=name,
            max_requests=CITATION_REQUEST_LIMIT,
            max_cost_usd=METHODS[name].ceiling * CITATION_REQUEST_LIMIT,
        )
        for name in permissions.citation_providers
        if name not in discovery
    )
    firecrawl = factory.firecrawl
    firecrawl_cost = Decimal(preferences.firecrawlMaxCostUsd)
    if firecrawl_cost < 0:
        raise ValueError("Firecrawl budget must be nonnegative")
    extra_settings: tuple[V3Setting, ...] = ()
    if firecrawl_cost:
        if (
            firecrawl is None
            or type(bundle.firecrawl) is not FirecrawlAcquisitionAdapter
            or bundle.firecrawl._config != firecrawl
        ):
            raise ValueError("Firecrawl budget requires its configured acquisition adapter")
        acquisition_budgets += (
            V3ProviderBudget(
                provider="firecrawl",
                max_requests=FIRECRAWL_REQUEST_LIMIT,
                max_cost_usd=firecrawl_cost,
            ),
        )
        extra_settings = firecrawl_settings(firecrawl)
    elif firecrawl is not None or bundle.firecrawl is not None:
        raise ValueError("Firecrawl requires an explicit positive acquisition budget")
    return compose_production_v3_settings(
        directions=directions,
        controls=controls,
        factory=factory,
        bundle=bundle,
        expansion_permissions=permissions,
        retention_allowlist=retention_allowlist,
        acquisition_budgets=acquisition_budgets,
        capture_settings=(*capture_settings(capture), *extra_settings),
        citation_budgets=citation_budgets,
        citation_preferences=citation_flags,
        normalized_citations=True,
        source_root=source_root,
        normalized_pages=normalized_pages,
        semantic_retrieval=preferences.semanticRetrieval,
    )
