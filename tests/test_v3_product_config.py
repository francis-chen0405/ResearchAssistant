"""Product settings must bind actual capture behavior without inventing limits."""

from decimal import Decimal

import pytest

from researchassistant.contracts.model_contracts import ResearchControls
from researchassistant.contracts.models import DiscoveryProvider
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.research.v3_product_config import (
    capture_settings,
    compose_product_v3_settings,
)


def test_capture_settings_follow_config() -> None:
    config = CaptureConfig(max_words=123, max_pdf_pages=42)
    settings = {s.name: s.value for s in capture_settings(config)}
    assert settings["capture.max_words"] == 123
    assert settings["capture.max_pdf_pages"] == 42
    assert settings["capture.deadlines.pdf_fetch_seconds"] == config.deadlines.pdf_fetch_seconds
    assert len(settings) == len(type(config).model_fields) - 1 + len(
        type(config.deadlines).model_fields
    )


def test_product_snapshot_and_unsupported_preferences() -> None:
    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.ARXIV,), seed_expansion_enabled=False
    )
    preferences = V3InterfaceSettings(seedExpansionEnabled=False)
    capture = CaptureConfig(max_words=123)
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "synthetic-secret", "MIMO_API_KEY": "synthetic-secret"},
        repository_revision="fixture",
        discovery_providers=controls.discovery_providers,
        research_controls=controls,
        stage_models=V3StageModelSelections(),
        wigolo=capture,
    )
    kwargs = dict(
        directions=ResearchDirections(support_enabled=True, challenge_enabled=False),
        controls=controls,
        preferences=preferences,
        factory=factory,
        bundle=build_v2_production_bundle(factory),
        capture=capture,
        retention_allowlist=frozenset(),
        acquisition_budgets=(
            V3ProviderBudget(provider="wigolo", max_cost_usd=Decimal("0"), max_requests=2),
        ),
    )
    snapshot = compose_product_v3_settings(**kwargs)
    assert any(s.name == "capture.max_words" and s.value == 123 for s in snapshot.thresholds)
    assert "synthetic-secret" not in snapshot.model_dump_json()
    with pytest.raises(ValueError, match="semantic retrieval"):
        compose_product_v3_settings(
            **(
                kwargs
                | {"preferences": preferences.model_copy(update={"semanticRetrieval": False})}
            )
        )
    with pytest.raises(ValueError, match="capture settings"):
        compose_product_v3_settings(**(kwargs | {"capture": CaptureConfig(max_words=124)}))
    with pytest.raises(ValueError, match="acquisition budget"):
        compose_product_v3_settings(**(kwargs | {"acquisition_budgets": ()}))
