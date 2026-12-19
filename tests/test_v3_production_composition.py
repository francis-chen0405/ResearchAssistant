"""Offline production factory -> locked run -> durable release and export."""

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from test_v3_coordinator import concepts
from test_v3_grouped import judgment
from test_v3_handoffs import NOW

from researchassistant.contracts.model_contracts import DiscoveryProvider, ResearchControls
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.evidence.brief_export import BriefExportFormat, export_released_brief
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.research.v2_orchestrator import _run_injected_v3_production
from researchassistant.storage.v3_transactions import read_checkpoint


def test_factory_to_offline_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("external network must not be used")

    monkeypatch.setattr("socket.socket.connect", no_network)
    calls: Counter[str] = Counter()

    def model(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        message = payload["messages"][0]["content"]
        kind = message.split("Requested Pydantic artifact: ", 1)[1].splitlines()[0]
        data = json.loads(
            message.split("<APPLICATION_CONTROLLED_STAGE_INPUT>\n", 1)[1].split(
                "\n</APPLICATION_CONTROLLED_STAGE_INPUT>", 1
            )[0]
        )
        calls[kind] += 1
        if kind == "V2InitialPlannerConceptsOutput":
            answer = dict(
                queries=[
                    concepts(lane["strategy"].replace("_", " ")).model_dump(mode="json")
                    for lane in data["search_lanes"]
                ]
            )
        elif kind == "ScoutBatch":
            answer = dict(
                run_id=data["run_id"],
                items=[
                    dict(item_id=c["item_id"], decision="retrieve", rationale="Relevant fixture")
                    for c in data["candidates"]
                ],
            )
        elif kind == "FindingsResponse":
            answer = dict(
                candidates=[
                    dict(
                        measurement="effect",
                        period="study period",
                        scope="sites",
                        kind="observed",
                        proposition="The study measured an effect across sites.",
                        primary=dict(sentence_id=2, end_id=2),
                        supporting=None,
                        contextual=None,
                        material=False,
                        pointers=[],
                    )
                ]
            )
        elif kind == "AnalysisResponse":
            answer = dict(
                assessments=[
                    judgment(fid) | {"relationship": "supports"} for fid, _ in data["findings"]
                ]
            )
        elif kind == "DirectorDecision":
            answer = dict(
                sufficient=False,
                priorities=[],
                strategy="No further funded work",
                intent="stop",
                stop_reason="Fixture limit",
                override_id=None,
                justification=None,
                extension=None,
            )
        else:
            raise AssertionError(kind)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "service_tier": "default",
                "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200},
            },
        )

    def search(req: httpx.Request) -> httpx.Response:
        calls["page"] += 1
        assert json.loads(req.content)["numResults"] == 10
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": "https://example.org/report", "title": "Exact Claim study"}],
            },
        )

    def source(req: httpx.Request) -> httpx.Response:
        calls["capture"] += 1
        html = (
            "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
            "participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
            + "The groups were similar at baseline. " * 50
            + "</p>"
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.EXA,),
        metadata_depth=10,
        provider_request_limits={DiscoveryProvider.EXA: 1},
        seed_expansion_enabled=False,
    )
    prefs = V3InterfaceSettings(seedExpansionEnabled=False)
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "fixture", "EXA_API_KEY": "fixture"},
        repository_revision="fixture",
        discovery_providers=controls.discovery_providers,
        research_controls=controls,
        stage_models=V3StageModelSelections(),
        wigolo=CaptureConfig(),
    )
    with (
        httpx.Client(
            base_url="https://api.openai.com/v1", transport=httpx.MockTransport(model)
        ) as llm,
        httpx.Client(base_url="https://api.exa.ai", transport=httpx.MockTransport(search)) as page,
        httpx.Client(transport=httpx.MockTransport(source)) as capture,
    ):
        bundle = build_v2_production_bundle(
            factory,
            clients=ProviderClients(
                llm=llm,
                search=page,
                source=capture,
                host_resolver=lambda _: ("93.184.216.34",),
            ),
        )
        path, rid = tmp_path / "run.db", uuid4()
        kwargs = dict(
            db_path=path,
            run_id=rid,
            directions=ResearchDirections(challenge_enabled=False),
            controls=controls,
            preferences=prefs,
            factory=factory,
            bundle=bundle,
            retention_allowlist=frozenset({"discovery.exa"}),
            acquisition_budgets=(
                V3ProviderBudget(provider="wigolo", max_cost_usd=Decimal(0), max_requests=1),
            ),
            clock=lambda: NOW,
        )
        with pytest.raises(IncompatibleRun, match="retention permission"):
            _run_injected_v3_production(
                "Exact Claim", **(kwargs | {"retention_allowlist": frozenset()})
            )
        assert not path.exists() and not calls
        result = _run_injected_v3_production("Exact Claim", **kwargs)

        assert result.release is not None, (
            tuple(
                (type(r).__name__, getattr(r, "reason", None), getattr(r, "outcome", None))
                for r in result.rounds
            ),
            calls,
            result.reviews,
        )
        assert result == read_checkpoint(path, rid)
        assert not result.budget.holds and not result.budget.unresolved
        assert calls["page"] == calls["capture"] == 1
        assert calls["V2InitialPlannerConceptsOutput"] == calls["ScoutBatch"] == 1
        assert calls["FindingsResponse"] == calls["AnalysisResponse"] == 1
        assert result.budget.balance("model/usd").spent <= Decimal("0.20")
        assert result.budget.balance("provider/exa/usd").spent == Decimal("0.007")
        before = calls.copy()
        with pytest.raises(IncompatibleRun):
            _run_injected_v3_production("Exact Claim", **kwargs)
        assert calls == before
        exported = tmp_path / "report.md"
        export_released_brief(
            path, str(rid), exported, BriefExportFormat.MARKDOWN, generated_at=NOW
        )
        assert "Exact Claim" in exported.read_text()
