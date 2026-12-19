"""Forecasts use bounded physical observations and never authorize a request."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from test_stage_model_choices import _request

from researchassistant.providers.llm import LLMStage
from researchassistant.providers.model_choices import V3StageModelSelections, v3_option_for
from researchassistant.providers.pricing import v3_cache_prices_for_route
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_forecast import (
    ForecastObservation,
    RequestBound,
    StageForecast,
    forecast_identity,
    forecast_stage,
    request_bound,
    validate_request_bound,
)
from researchassistant.research.v3_settings import resolved_stage_routes


def bound_fixture() -> RequestBound:
    stage = LLMStage.SCOUT
    choices = V3StageModelSelections()
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fixture", "MIMO_API_KEY": "fixture"},
        repository_revision="fixture",
        stage_models=choices,
    )
    option = v3_option_for(choices.for_stage(stage))
    route = next(r for r in resolved_stage_routes(routing) if r.stage == "scout")
    return request_bound(
        _request(stage, option.id), routing.configuration_for_stage(stage).config, option, route
    )


def test_bound_roundtrip_and_integrity() -> None:
    bound = bound_fixture()
    validate_request_bound(RequestBound.model_validate_json(bound.model_dump_json()), bound.route)
    assert "Test" not in bound.model_dump_json()
    for modified in (
        bound.model_copy(update={"input_tokens": 1}),
        bound.model_copy(update={"max_cost_usd": Decimal("0.000000001")}),
        bound.model_copy(update={"endpoint": "https://example.test/chat/completions"}),
    ):
        with pytest.raises(ValueError):
            validate_request_bound(modified, bound.route)
    with pytest.raises(ValidationError):
        RequestBound.model_validate({**bound.model_dump(), "service_tier": "priority"})


def test_history_p90_latest_50_and_deduplicate() -> None:
    bound = bound_fixture()
    identity = forecast_identity(bound, "scout-v3", 5)
    history = [
        ForecastObservation(call_id=str(i), identity=identity, input_tokens=400, output_tokens=i)
        for i in range(51)
    ]
    history.insert(0, history[0])
    result = forecast_stage(identity, bound, history)
    assert result.sample_size == 50
    assert result.output_tokens == 44
    assert result.total_tokens == bound.input_tokens + 44
    prices = v3_cache_prices_for_route(
        bound.endpoint.removesuffix("/chat/completions"), identity.model
    )
    assert prices is not None
    assert result.cost_usd == prices.estimate(
        prompt=bound.input_tokens, cached=0, output=44, cache_writes=bound.input_tokens
    )
    assert StageForecast.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValueError, match="conflicting"):
        forecast_stage(
            identity, bound, history + [history[0].model_copy(update={"output_tokens": 999})]
        )


def test_sparse_unknown_and_identity_isolation() -> None:
    bound = bound_fixture()
    identity = forecast_identity(bound, "scout-v3", 5)
    other = forecast_identity(bound, "other-family", 5)
    records = [
        ForecastObservation(call_id=str(i), identity=identity, input_tokens=40, output_tokens=1)
        for i in range(9)
    ]
    records.extend(
        [
            ForecastObservation(
                call_id="unknown", identity=identity, unknown_exposure_usd=Decimal("0.03")
            ),
            ForecastObservation(call_id="other", identity=other, input_tokens=40, output_tokens=1),
        ]
    )
    result = forecast_stage(identity, bound, records)
    assert result.basis == "sparse_maximum_default"
    assert result.sample_size == 9
    assert result.cost_usd == bound.max_cost_usd
    assert result.unknown_exposure_usd == Decimal("0.03")
    assert result.unknown_count == 1
    assert forecast_stage(identity, bound, []).basis == "maximum_default"
    with pytest.raises(ValidationError):
        ForecastObservation(call_id="bad", identity=identity, input_tokens=10)
