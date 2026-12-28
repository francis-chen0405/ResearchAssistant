"""Offline identity tests for the V3 execution settings handoff."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from researchassistant.contracts.model_contracts import ResearchControls
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_common import fingerprint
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
)
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research.v3_settings import compose_v3_settings, resolved_stage_routes


def test_production_discovery_permissions_are_bounded_and_secret_free() -> None:
    from researchassistant.contracts.models import DiscoveryProvider
    from researchassistant.providers.v2_factory import (
        V2ProductionFactoryConfig,
        build_v2_production_bundle,
    )
    from researchassistant.research.v3_settings import (
        compose_production_v3_settings,
        packaged_prompt_identities,
        production_discovery_permissions,
    )

    providers = (DiscoveryProvider.ARXIV,)
    controls = ResearchControls(
        discovery_providers=providers,
        provider_request_limits={DiscoveryProvider.ARXIV: 2},
        seed_expansion_enabled=False,
    )
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "synthetic-secret", "MIMO_API_KEY": "synthetic-secret"},
        repository_revision="fixture",
        discovery_providers=providers,
        research_controls=controls,
        stage_models=V3StageModelSelections(),
    )
    bundle = build_v2_production_bundle(factory)
    permissions, budgets = production_discovery_permissions(
        controls=controls, factory=factory, bundle=bundle
    )
    assert permissions[0].request_limit == budgets[0].max_requests == 2
    assert permissions[0].configuration.sha256 == factory.semantic_fingerprint_sha256()
    assert "synthetic-secret" not in permissions[0].model_dump_json()
    assert any(p.name == "v3_findings_v1.md" for p in packaged_prompt_identities())
    expansion = V3ExpansionPermissions(
        seed_expansion_enabled=False,
        citation_enabled=False,
        original_source_tracing_enabled=False,
        citation_providers=(),
    )
    kwargs = dict(
        directions=ResearchDirections(support_enabled=True, challenge_enabled=False),
        controls=controls,
        factory=factory,
        bundle=bundle,
        expansion_permissions=expansion,
        retention_allowlist=frozenset(),
        acquisition_budgets=(
            V3ProviderBudget(provider="wigolo", max_cost_usd=Decimal("0"), max_requests=2),
        ),
        capture_settings=(V3Setting(name="capture.enabled", value=True),),
    )
    snapshot = compose_production_v3_settings(**kwargs)
    assert snapshot.budgets.provider_budgets[0].max_requests == 2
    assert snapshot.budgets.max_model_cost_usd == factory.ceilings.max_total_cost_usd
    assert snapshot.round_limits.physical_calls_per_run == factory.ceilings.max_physical_calls
    assert any(s.name == "FindingsResponse" for s in snapshot.schemas)
    assert {"Draft", "ReviewResponse", "CorrectionInput"} <= {s.name for s in snapshot.schemas}
    assert any(s.name == "discovery.arxiv.storage" and s.value is False for s in snapshot.ranking)
    assert "synthetic-secret" not in snapshot.model_dump_json()
    with pytest.raises(ValueError, match="retention allowlist"):
        compose_production_v3_settings(
            **(kwargs | {"retention_allowlist": frozenset({"discovery.exa"})})
        )
    with pytest.raises(ValueError, match="explicit acquisition"):
        compose_production_v3_settings(**(kwargs | {"acquisition_budgets": ()}))
    with pytest.raises(ValueError, match="factory controls"):
        production_discovery_permissions(
            controls=controls.model_copy(update={"seed_expansion_enabled": True}),
            factory=factory,
            bundle=bundle,
        )


def settings() -> V3Settings:
    identity = V3NamedIdentity(name="fixture", version="v1", sha256="a" * 64)
    controls = ResearchControls(seed_expansion_enabled=True)
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "synthetic-secret"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    return compose_v3_settings(
        directions=ResearchDirections(support_enabled=True, challenge_enabled=True),
        controls=controls,
        routing=routing,
        providers=tuple(
            sorted(
                (
                    V3ProviderPermission(
                        provider=provider.value,
                        enabled=True,
                        mode="lexical",
                        request_limit=3,
                        configuration=identity,
                    )
                    for provider in controls.discovery_providers
                ),
                key=lambda item: item.provider,
            )
        ),
        expansion_permissions=V3ExpansionPermissions(
            seed_expansion_enabled=True,
            citation_enabled=True,
            original_source_tracing_enabled=True,
            citation_providers=("openalex",),
        ),
        local_retrieval=V3LocalRetrieval(
            bm25_enabled=True,
            embedding_enabled=True,
            tokenizer=identity,
            embedding_model=identity,
            embedding_weights=identity,
        ),
        compiler=identity,
        prompts=(identity,),
        schemas=(identity,),
        code_resources=(identity,),
        ranking=(V3Setting(name="weight", value=0.5),),
        thresholds=(V3Setting(name="minimum", value=1),),
        budgets=V3BudgetCeilings(
            max_model_cost_usd=Decimal("0.20"),
            acquisition_budgets=(
                V3ProviderBudget(provider="fixture", max_cost_usd=Decimal("0"), max_requests=6),
            ),
            provider_budgets=tuple(
                V3ProviderBudget(provider=p.value, max_cost_usd=Decimal("0.10"), max_requests=3)
                for p in sorted(controls.discovery_providers, key=lambda p: p.value)
            ),
        ),
        round_limits=V3RoundLimits(),
    )


def test_settings_round_trip_and_fingerprint_changes() -> None:
    original = settings()
    assert V3Settings.model_validate_json(original.model_dump_json()) == original
    assert len(original.routes) == 9
    assert "secret" not in original.model_dump_json()
    variants = (
        original.model_copy(
            update={
                "routes": (
                    original.routes[0].model_copy(update={"model": "other"}),
                    *original.routes[1:],
                )
            }
        ),
        original.model_copy(update={"ranking": (V3Setting(name="weight", value=0.6),)}),
        original.model_copy(
            update={
                "local_retrieval": original.local_retrieval.model_copy(
                    update={"tokenizer": original.compiler.model_copy(update={"sha256": "c" * 64})}
                )
            }
        ),
        original.model_copy(
            update={
                "providers": (
                    original.providers[0].model_copy(update={"enabled": False}),
                    *original.providers[1:],
                )
            }
        ),
        original.model_copy(
            update={"prompts": (original.prompts[0].model_copy(update={"sha256": "d" * 64}),)}
        ),
    )
    assert all(fingerprint(value) != fingerprint(original) for value in variants)


def test_settings_reject_duplicate_names_and_nonfinite_values() -> None:
    original = settings().model_dump()
    original["ranking"] = (V3Setting(name="weight", value=0.5),) * 2
    with pytest.raises(ValidationError):
        V3Settings.model_validate(original)
    with pytest.raises(ValidationError):
        V3Setting(name="weight", value=float("nan"))


def test_reject_legacy_routes_and_missing_retrieval_resources() -> None:
    with pytest.raises(ValidationError):
        V3LocalRetrieval(
            bm25_enabled=True,
            embedding_enabled=True,
            tokenizer=None,
            embedding_model=None,
            embedding_weights=None,
        )
    old = V2RoutingConfig.from_environment(
        {
            "MIMO_API_KEY": "synthetic",
            "MIMO_V25_MODEL": "mimo-v2.5",
            "MIMO_V25_INPUT_USD_PER_TOKEN": "0.000001",
            "MIMO_V25_OUTPUT_USD_PER_TOKEN": "0.000002",
            "LUNA_API_KEY": "synthetic",
            "LUNA_BASE_URL": "https://luna.example.test/v1",
            "LUNA_MODEL": "fixture-model",
            "LUNA_INPUT_USD_PER_TOKEN": "0.000003",
            "LUNA_OUTPUT_USD_PER_TOKEN": "0.000004",
        },
        repository_revision="fixture",
    )
    with pytest.raises(ValueError, match="fresh V3"):
        resolved_stage_routes(old)


def test_each_catalog_choice_binds_the_resolved_transport() -> None:
    from researchassistant.providers.model_choices import V3_MODEL_OPTIONS

    original = settings()
    identities = set()
    for option in V3_MODEL_OPTIONS:
        choices = V3StageModelSelections(planner=option.id)
        config = V2RoutingConfig.from_environment(
            {"LUNA_API_KEY": "fake-openai-key", "MIMO_API_KEY": "fake-mimo-key"},
            repository_revision="fixture",
            stage_models=choices,
        )
        routes = resolved_stage_routes(config)
        snapshot = V3Settings.model_validate(original.model_copy(update={"routes": routes}))
        assert V3Settings.model_validate_json(snapshot.model_dump_json()) == snapshot
        planner = next(item for item in routes if item.stage == "planner")
        assert planner.fixed_thinking == option.fixed_thinking
        assert planner.effort == option.reasoning_effort
        assert planner.provider == ("xiaomi-mimo" if option.provider == "mimo" else "openai")
        assert "fake-" not in snapshot.model_dump_json()
        identities.add(fingerprint(snapshot))
    assert len(identities) == len(V3_MODEL_OPTIONS)
