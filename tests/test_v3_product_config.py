"""Product settings must bind actual capture behavior without inventing limits."""

from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from researchassistant.contracts.model_contracts import ResearchControls
from researchassistant.contracts.models import DiscoveryProvider
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.platform_support.desktop_settings import (
    CitationProvider,
    V3InterfaceSettings,
)
from researchassistant.providers.config import CaptureConfig, FirecrawlConfig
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
    keyword = compose_product_v3_settings(
        **(kwargs | {"preferences": preferences.model_copy(update={"semanticRetrieval": False})})
    )
    assert keyword.local_retrieval.bm25_enabled and not keyword.local_retrieval.embedding_enabled
    assert snapshot.local_retrieval.embedding_enabled
    with pytest.raises(ValueError, match="capture settings"):
        compose_product_v3_settings(**(kwargs | {"capture": CaptureConfig(max_words=124)}))
    with pytest.raises(ValueError, match="acquisition budget"):
        compose_product_v3_settings(**(kwargs | {"acquisition_budgets": ()}))


def test_citation_opt_ins_freeze_order_and_budgets() -> None:
    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.ARXIV,), seed_expansion_enabled=True
    )
    preferences = V3InterfaceSettings(
        seedExpansionEnabled=True,
        citationProviders=(CitationProvider.PUBMED_PMC, CitationProvider.OPENALEX),
    )
    capture = CaptureConfig()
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
    ranking = {s.name: s.value for s in snapshot.ranking}
    assert ranking["citation.priority.pubmed"] == 0
    assert ranking["citation.priority.openalex"] == 1
    assert ranking["citation.openalex.normalized_v1"] is True
    assert ranking["citation.openalex.storage"] is False
    assert {b.provider for b in snapshot.budgets.provider_budgets} == {
        "arxiv",
        "openalex",
        "pubmed",
    }
    firecrawl = FirecrawlConfig.from_environment({"FIRECRAWL_API_KEY": "firecrawl-secret"})
    assert firecrawl is not None
    paid_factory = factory.model_copy(update={"firecrawl": firecrawl})
    paid = compose_product_v3_settings(
        **(
            kwargs
            | {
                "factory": paid_factory,
                "bundle": build_v2_production_bundle(paid_factory),
                "preferences": preferences.model_copy(update={"firecrawlMaxCostUsd": "0.02"}),
            }
        )
    )
    assert any(
        b.provider == "firecrawl" and b.max_requests == 10 and b.max_cost_usd == Decimal("0.02")
        for b in paid.budgets.acquisition_budgets
    )
    assert any(s.name == "firecrawl.adapter_version" for s in paid.thresholds)
    assert "firecrawl-secret" not in paid.model_dump_json()
    with pytest.raises(ValueError, match="unavailable"):
        compose_product_v3_settings(
            **(
                kwargs
                | {
                    "preferences": preferences.model_copy(
                        update={"citationProviders": (CitationProvider.SEMANTIC_SCHOLAR,)}
                    )
                }
            )
        )


def test_product_citation_dispatch_uses_key_without_persisting_wire_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_v3_findings as fixtures
    from test_v3_lookups import KEY, SEED, linked_report

    from researchassistant.contracts.v3_lookup import CitationReceipt
    from researchassistant.research.v3_lookups import lookup
    from researchassistant.storage.v3_transactions import read_checkpoint

    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.ARXIV,), seed_expansion_enabled=True
    )
    preferences = V3InterfaceSettings(
        seedExpansionEnabled=True,
        semanticRetrieval=False,
        citationProviders=(CitationProvider.OPENALEX,),
    )
    capture = CaptureConfig(provider_name="fixture")
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "synthetic-secret", "MIMO_API_KEY": "synthetic-secret"},
        repository_revision="fixture",
        discovery_providers=controls.discovery_providers,
        research_controls=controls,
        stage_models=V3StageModelSelections(),
        wigolo=capture,
    )
    config = compose_product_v3_settings(
        directions=ResearchDirections(support_enabled=True, challenge_enabled=False),
        controls=controls,
        preferences=preferences,
        factory=factory,
        bundle=build_v2_production_bundle(factory),
        capture=capture,
        retention_allowlist=frozenset(),
        acquisition_budgets=(
            V3ProviderBudget(provider="fixture", max_cost_usd=Decimal("0.008"), max_requests=2),
        ),
    )
    monkeypatch.setattr(fixtures, "settings", lambda: config)
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.params["api_key"] == KEY["OPENALEX_API_KEY"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/W34",
                        "title": "A study",
                        "referenced_works": ["https://openalex.org/W12"],
                        "unretained_field": "wire-only-marker",
                    }
                ]
            },
            headers={"x-ratelimit-credits-used": "1"},
        )

    path, run_id = tmp_path / "product-citations.db", uuid4()
    with linked_report(path, monkeypatch, run_id) as (budget, assignment):
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            result = lookup(budget, assignment.source, SEED, "citing", KEY, client=client)
        assert result.status == "accepted" and len(calls) == 1
        checkpoint = read_checkpoint(path, run_id)
        finish = next(
            f
            for f in checkpoint.budget.finishes
            if f.result_json and '"v3-citation-receipt-1"' in f.result_json
        )
        receipt = CitationReceipt.model_validate_json(finish.result_json)
        assert receipt.targets == result.targets
        assert "wire-only-marker" not in checkpoint.model_dump_json()
        assert KEY["OPENALEX_API_KEY"] not in checkpoint.model_dump_json()
