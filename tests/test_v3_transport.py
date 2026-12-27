"""Offline tests for the injected V3 adapter and accounting boundary."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr
from test_stage_model_choices import _request

from researchassistant.contracts.models import DiscoveryProvider
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.config import MimoChoiceConfig, OpenAIChoiceConfig
from researchassistant.providers.llm import LLMStage
from researchassistant.providers.mimo import (
    MimoFailureCode,
    MimoProviderError,
    XiaomiMimoAdapter,
    _request_payload,
    v3_input_tokens,
)
from researchassistant.providers.model_choices import (
    ACTIVE_MODEL_STAGES,
    V3_MODEL_OPTIONS,
    V3ModelOption,
    V3StageModelSelections,
    completion_limit_for,
    v3_stage_key,
)
from researchassistant.providers.pricing import v3_price_cap
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.providers.v3_admission import _failure_state


def _config(option: V3ModelOption, *, output: int = 8192) -> MimoChoiceConfig | OpenAIChoiceConfig:
    cls = OpenAIChoiceConfig if option.provider == "openai" else MimoChoiceConfig
    return cls(api_key=SecretStr("fixture"), model=option.model, max_completion_tokens=output)


@pytest.mark.parametrize("option", V3_MODEL_OPTIONS, ids=lambda option: option.id.value)
@pytest.mark.parametrize("stage", ACTIVE_MODEL_STAGES)
def test_v3_payload_matches_exact_choice(option: V3ModelOption, stage: LLMStage) -> None:
    request = _request(stage, option.id)
    config = _config(option, output=completion_limit_for(stage))
    payload = _request_payload(request, config, option)
    assert payload["model"] == option.model
    assert payload["response_format"]["type"] == option.json_mode
    assert payload["max_completion_tokens"] == completion_limit_for(stage)
    assert "temperature" not in payload
    if option.provider == "openai":
        assert payload["reasoning_effort"] == option.reasoning_effort
        assert payload["service_tier"] == "default"
    else:
        assert payload["thinking"] == {"type": "enabled"}
    assert v3_input_tokens(request, config, option) >= len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    )

    # Also walk the factory and observe the bytes at an injected network boundary.
    observed: list[httpx.Request] = []

    def capture(outgoing: httpx.Request) -> httpx.Response:
        observed.append(outgoing)
        return httpx.Response(401, json={})

    selected = V3StageModelSelections.model_validate({v3_stage_key(stage): option.id})
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "fake-openai", "MIMO_API_KEY": "fake-mimo"},
        repository_revision="offline",
        discovery_providers=(DiscoveryProvider.ARXIV,),
        stage_models=selected,
        ceilings=V2RunCeilings(max_total_cost_usd=Decimal("20")),
    )
    with httpx.Client(transport=httpx.MockTransport(capture)) as double:
        bundle = build_v2_production_bundle(factory, clients=ProviderClients(llm=double))
        with pytest.raises(MimoProviderError):
            bundle.llm.generate(request)
    assert len(observed) == 1
    assert str(observed[0].url) == option.base_url + option.endpoint
    assert json.loads(observed[0].content) == payload
    assert ("authorization" in observed[0].headers) == (option.provider == "openai")
    assert ("api-key" in observed[0].headers) == (option.provider == "mimo")


def test_alternate_schema_is_counted_in_full() -> None:
    option = V3_MODEL_OPTIONS[0].model_copy(update={"json_mode": "json_schema"})
    request = _request(ACTIVE_MODEL_STAGES[0], option.id)
    config = _config(option)
    payload = _request_payload(request, config, option)
    assert payload["response_format"]["json_schema"]["strict"] is False
    assert v3_input_tokens(request, config, option) >= len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    )


@pytest.mark.parametrize("model", ["gpt-6.3-astra", "gpt-6.2-sol"])
def test_v3_budget_blocks_before_transport(model: str) -> None:
    option = next(o for o in V3_MODEL_OPTIONS if o.model == model)
    request = _request(LLMStage.GAP_ANALYSIS, option.id)
    sends = []
    with httpx.Client(transport=httpx.MockTransport(lambda req: sends.append(req))) as client:
        adapter = XiaomiMimoAdapter(
            _config(option, output=16384),
            client=client,
            price_cap=v3_price_cap(option.model, price_version=option.price_version),
            max_call_cost_usd=Decimal("0.20"),
            expected_model_alias=option.id,
            v3_transport=option,
        )
        with pytest.raises(MimoProviderError) as exc:
            adapter.generate(request)
        assert exc.value.code is MimoFailureCode.BUDGET
        assert _failure_state(exc.value, False) == "pre_dispatch_failure"
    assert sends == []


@pytest.mark.parametrize("measured", [False, True])
def test_post_response_budget_violation_keeps_exposure(measured: bool) -> None:
    error = MimoProviderError(
        MimoFailureCode.BUDGET, "reported usage exceeds ceiling", retryable=False
    )
    assert _failure_state(error, measured) == "unknown"


def test_model_rejects_pathological_content_length() -> None:
    option = V3_MODEL_OPTIONS[0]
    request = _request(LLMStage.GAP_ANALYSIS, option.id)
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers={"content-length": "9" * 5000}, content=b"x")
        )
    ) as client:
        adapter = XiaomiMimoAdapter(
            _config(option, output=completion_limit_for(LLMStage.GAP_ANALYSIS)),
            client=client,
            price_cap=v3_price_cap(option.model, price_version=option.price_version),
            max_call_cost_usd=Decimal("20"),
            expected_model_alias=option.id,
            v3_transport=option,
        )
        with pytest.raises(MimoProviderError) as exc:
            adapter.generate(request)
        assert exc.value.code is MimoFailureCode.MALFORMED_RESPONSE


@pytest.mark.parametrize("inner", [False, True])
def test_model_rejects_deeply_nested_json(inner: bool) -> None:
    option = V3_MODEL_OPTIONS[0]
    request = _request(LLMStage.GAP_ANALYSIS, option.id)
    nested = "[" * 10000 + "0" + "]" * 10000

    def respond(_: httpx.Request) -> httpx.Response:
        if not inner:
            return httpx.Response(200, content=nested)
        return httpx.Response(
            200,
            json={
                "model": option.model,
                "choices": [{"message": {"content": nested}, "finish_reason": "stop"}],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        adapter = XiaomiMimoAdapter(
            _config(option, output=completion_limit_for(LLMStage.GAP_ANALYSIS)),
            client=client,
            price_cap=v3_price_cap(option.model, price_version=option.price_version),
            max_call_cost_usd=Decimal("20"),
            expected_model_alias=option.id,
            v3_transport=option,
        )
        with pytest.raises(MimoProviderError) as exc:
            adapter.generate(request)
        assert exc.value.code is (
            MimoFailureCode.MALFORMED_JSON if inner else MimoFailureCode.MALFORMED_RESPONSE
        )


@pytest.mark.parametrize(
    "model,details,expected_usage",
    [
        (None, {"cached_tokens": 90}, False),
        ("wrong-model", {"cached_tokens": 90}, False),
        ("gpt-6-luna", {"cached_tokens": 90, "cache_write_tokens": -1}, True),
    ],
)
def test_failed_response_usage_requires_matching_model_and_conservative_cache_metadata(
    model: str | None, details: dict[str, int], expected_usage: bool
) -> None:
    option = next(o for o in V3_MODEL_OPTIONS if o.model == "gpt-6-luna")
    request = _request(ACTIVE_MODEL_STAGES[0], option.id)
    cap = v3_price_cap(option.model, price_version=option.price_version)
    body = {
        "model": model,
        "service_tier": "default",
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_tokens_details": details,
        },
    }
    with httpx.Client(
        base_url=option.base_url,
        transport=httpx.MockTransport(lambda req: httpx.Response(401, json=body)),
    ) as client:
        adapter = XiaomiMimoAdapter(
            _config(option),
            client=client,
            price_cap=cap,
            max_call_cost_usd=Decimal("20"),
            expected_model_alias=option.id,
            v3_transport=option,
        )
        with pytest.raises(MimoProviderError):
            adapter.generate(request)
        usage = adapter.failure_usage_for()
    assert (usage is not None) is expected_usage
    if usage is not None:
        assert usage.cost_usd == cap.upper_bound(100, 10)


def test_invalid_allowance_and_unsupported_mimo_schema_fail_closed() -> None:
    option = next(o for o in V3_MODEL_OPTIONS if o.provider == "mimo")
    request = _request(LLMStage.PLANNER, option.id)
    with pytest.raises(MimoProviderError, match="validated model route"):
        _request_payload(request, _config(option, output=4096), option)
    with pytest.raises(MimoProviderError, match="JSON response mode is unavailable"):
        _request_payload(
            request, _config(option), option.model_copy(update={"json_mode": "json_schema"})
        )
