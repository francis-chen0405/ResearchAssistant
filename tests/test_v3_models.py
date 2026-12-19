"""V3 routing, preflight and dispatch through the production owners, offline."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from test_stage_model_choices import _request

from researchassistant.api.live_contracts import LiveRunRequest
from researchassistant.api.profile_preflight import check_v3_start_reservation, v3_stage_checks
from researchassistant.contracts.models import (
    DiscoveryProvider,
    ResearchControls,
    ResearchDirections,
    V2GapAnalysisModelOutput,
)
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.llm import LLMStage, ModelAlias
from researchassistant.providers.mimo import MimoProviderError
from researchassistant.providers.model_choices import (
    V3_MODEL_OPTIONS,
    V3SavedStageModels,
    V3StageModelSelections,
)
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research import v2_orchestrator as owner
from researchassistant.runtime.cli import parse_v3_stage_models

ENV = {"LUNA_API_KEY": "fake-test-openai", "MIMO_API_KEY": "fake-test-mimo"}
PROVIDERS = (DiscoveryProvider.ARXIV,)


def _live(tmp_path: Path) -> LiveRunRequest:
    return LiveRunRequest(
        raw_claim="A public claim",
        db_path=str(tmp_path / "new.sqlite3"),
        max_tokens=500_000,
        research_controls=ResearchControls(discovery_providers=PROVIDERS),
    )


@pytest.mark.parametrize(
    "model,expected", [("gpt-6.3-astra-max", "0.98304"), ("gpt-6.2-sol-high", "0.24576")]
)
def test_unaffordable_director_blocks_without_sending(
    tmp_path: Path, model: str, expected: str
) -> None:
    selected = parse_v3_stage_models([f"research_director={model}"])
    checks = v3_stage_checks(selected, V2RunCeilings(), ENV)
    assert checks[2].status == "blocked" and checks[2].resource == "cost"
    assert checks[2].output_reservation_usd == Decimal(expected)
    assert Decimal(40) * 16384 / 1_000_000 == Decimal("0.65536")
    with pytest.raises(ValueError, match="Research Director.*16,384.*0.20.*cheaper"):
        check_v3_start_reservation(_live(tmp_path), ENV, selected)
    with pytest.raises(ValueError, match="Research Director.*cheaper"):
        V2ProductionFactoryConfig.from_environment(
            ENV, repository_revision="test", discovery_providers=PROVIDERS, stage_models=selected
        )
    assert not list(tmp_path.iterdir())


def test_conditional_input_is_checked_at_dispatch(tmp_path: Path) -> None:
    selections = parse_v3_stage_models(["gap_analysis=gpt-6.1-terra-max"])
    check = v3_stage_checks(selections, V2RunCeilings(), ENV)[2]
    assert check.status == "conditional" and check.resource == "cost"
    assert check_v3_start_reservation(_live(tmp_path), ENV, selections).input_tokens > 1000
    config = V2ProductionFactoryConfig.from_environment(
        ENV, repository_revision="test", discovery_providers=PROVIDERS, stage_models=selections
    )
    sent = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        decision = V2GapAnalysisModelOutput(
            coverage_summary="Offline example",
            material_gaps=(),
            continue_research=False,
            stop_reason="No remaining gaps in this fixture.",
            new_search_directions=(),
            discovered_terms=(),
        )
        return httpx.Response(
            200,
            json={
                "model": "gpt-6.1-terra",
                "service_tier": "default",
                "choices": [
                    {"finish_reason": "stop", "message": {"content": decision.model_dump_json()}}
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 50,
                    "total_tokens": 1050,
                    "prompt_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 100},
                },
            },
        )

    with httpx.Client(
        base_url="https://api.openai.com/v1", transport=httpx.MockTransport(respond)
    ) as client:
        bundle = build_v2_production_bundle(config, clients=ProviderClients(llm=client))
        small = _request(LLMStage.GAP_ANALYSIS, selections.research_director).model_copy(
            update={"requested_output_type": V2GapAnalysisModelOutput}
        )
        with pytest.raises(MimoProviderError, match="ceiling"):
            bundle.llm.generate(small.model_copy(update={"rendered_prompt": "a" * 100000}))
        assert not sent
        result = bundle.llm.generate(small)
        assert isinstance(result, V2GapAnalysisModelOutput) and not result.continue_research
        usage = bundle.llm.usage_for(small, result, None)
        assert usage is not None and usage.cost_usd == Decimal("0.001085")
    assert len(sent) == 1 and sent[0]["model"] == "gpt-6.1-terra"
    assert sent[0]["reasoning_effort"] == "max" and sent[0]["max_completion_tokens"] == 16384


def test_v3_catalog_and_credential_and_token_diagnostics(tmp_path: Path) -> None:
    assert len({o.id for o in V3_MODEL_OPTIONS}) == 22
    selected = V3StageModelSelections()
    with pytest.raises(ValueError, match="Planner.*OpenAI key"):
        check_v3_start_reservation(_live(tmp_path), {}, selected)
    with pytest.raises(ValueError, match="Research Director.*token limit"):
        check_v3_start_reservation(
            _live(tmp_path).model_copy(update={"max_tokens": 10000}), ENV, selected
        )
    with pytest.raises(ValueError, match="Planner.*token limit"):
        check_v3_start_reservation(
            _live(tmp_path).model_copy(update={"max_tokens": 17000, "raw_claim": "z" * 10000}),
            ENV,
            selected,
        )
    with pytest.raises(ValueError, match="repeated"):
        parse_v3_stage_models(["gap_analysis=gpt-6-luna-high", "research_director=gpt-6-luna-max"])
    saved = V3SavedStageModels(gap_analysis="gpt-6-sol-high")
    assert v3_stage_checks(saved, V2RunCeilings(), ENV)[2].resource == "model"
    for alias in (
        "gpt-6-sol-high",
        "gpt-5.6-terra-high",
        "gpt-6-luna-none",
        "gpt-6.3-astra-persistent",
        "mimo-v2.6-pro-high",
    ):
        with pytest.raises(ValidationError):
            V3StageModelSelections(analyst=alias)


def test_exact_resume_includes_catalog_and_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = uuid4()

    def fingerprint(choice: ModelAlias) -> owner.V2ProductionFingerprint:
        routing = V2RoutingConfig.from_environment(
            ENV, repository_revision="test", stage_models=V3StageModelSelections(planner=choice)
        )
        assert "fake-test" not in str(routing.fingerprint_payload())
        return owner._production_fingerprint(
            run_id,
            ResearchDirections(),
            PROVIDERS,
            V2RunCeilings(),
            routing,
            "fixture",
            datetime.now(UTC),
        )

    saved = fingerprint(ModelAlias.GPT_6_LUNA_XHIGH)
    monkeypatch.setattr(
        owner, "read_v2_artifact", lambda *_: SimpleNamespace(payload_json=saved.model_dump_json())
    )
    owner._persist_or_validate_fingerprint("fixture", saved)
    with pytest.raises(ValueError, match="fingerprint changed"):
        owner._persist_or_validate_fingerprint("fixture", fingerprint(ModelAlias.GPT_6_LUNA_MAX))


def test_envelope_and_per_source_ceiling_are_part_of_offline_preflight() -> None:
    selected = V3StageModelSelections()
    checks = v3_stage_checks(selected, V2RunCeilings(max_total_tokens=16400), ENV)
    assert checks[2].status == "blocked"
    assert checks[2].resource == "tokens"
    assert checks[2].max_input_tokens == 16
    analyst = v3_stage_checks(selected, V2RunCeilings(), ENV)[-1]
    assert analyst.status == "conditional" and analyst.max_input_tokens == 60_000 - 16_384
