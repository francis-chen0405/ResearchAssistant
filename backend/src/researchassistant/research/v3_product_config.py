"""Strict product-to-V3 settings boundary; does not authorize or start work."""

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
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
)
from researchassistant.research.v3_settings import (
    citation_permissions,
    compose_production_v3_settings,
)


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
) -> V3Settings:
    """Create an executable identity only from explicit, supported product inputs.

    Retention and acquisition limits are caller-owned authorizations, not defaults.
    Citation services are rejected until their ordered preferences, budgets and
    execution adapters can all be bound to the product dispatcher.
    """
    if (
        not isinstance(factory.wigolo, CaptureConfig)
        or factory.wigolo != capture
        or type(bundle.wigolo) is not WigoloAcquisitionAdapter
        or bundle.wigolo._config != capture
    ):
        raise ValueError("capture settings differ from actual factory and adapter")
    if not preferences.semanticRetrieval:
        raise ValueError(
            "disabling semantic retrieval is not supported by production V3 composition"
        )
    if preferences.active_citation_providers():
        raise ValueError("citation providers are not yet supported by the production V3 dispatcher")
    if preferences.seedExpansionEnabled != controls.seed_expansion_enabled:
        raise ValueError("saved expansion preference differs from product controls")
    if factory.routing.stage_models.model_dump(mode="json") != preferences.stageModels.model_dump(
        mode="json"
    ):
        raise ValueError("saved stage models differ from factory routes")
    if {budget.provider for budget in acquisition_budgets} != {capture.provider_name}:
        raise ValueError("acquisition budget must cover exactly the capture provider")
    permissions, _ = citation_permissions(preferences, allow_storage=frozenset())
    return compose_production_v3_settings(
        directions=directions,
        controls=controls,
        factory=factory,
        bundle=bundle,
        expansion_permissions=permissions,
        retention_allowlist=retention_allowlist,
        acquisition_budgets=acquisition_budgets,
        capture_settings=capture_settings(capture),
        source_root=source_root,
    )
