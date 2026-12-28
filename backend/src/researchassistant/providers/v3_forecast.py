"""Offline, secret-free V3 forecasts; these estimates never authorize transport.

Sparse stages conservatively default to the complete configured output maximum.
History is supplied newest first, with each physical call represented once.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator

from researchassistant.common.money import add_usd
from researchassistant.contracts.v3_common import Digest, Text, V3Model
from researchassistant.contracts.v3_settings import V3StageRoute
from researchassistant.providers.config import LunaConfig, MimoConfig, MimoRouteConfig
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.providers.mimo import (
    _request_payload,
    v3_input_tokens,
    v3_minimum_input_tokens,
)
from researchassistant.providers.model_choices import (
    ACTIVE_MODEL_STAGES,
    V3ModelOption,
    completion_limit_for,
    v3_stage_key,
)
from researchassistant.providers.pricing import v3_cache_prices_for_route, v3_price_cap
from researchassistant.providers.v2_routing import V2PhysicalModelRoute


class RequestBound(V3Model):
    route: V3StageRoute
    endpoint: Text
    context: int = Field(gt=0)
    price_version: Text
    cache_retention: Literal["30m"] = "30m"
    service_tier: Literal["default"] = "default"
    request_sha256: Digest
    input_tokens: int = Field(gt=0)
    output_tokens: int = Field(gt=0)
    max_cost_usd: Decimal = Field(gt=0)


class ForecastIdentity(V3Model):
    stage: Text
    model: Text
    effort: str | None
    prompt_family: Text
    workload_size: int = Field(gt=0)
    endpoint: Text
    context: int = Field(gt=0)
    context_band: Literal["short", "long"]
    price_version: Text
    cache_retention: Text
    service_tier: Text
    route_sha256: Digest
    pricing_sha256: Digest


class ForecastObservation(V3Model):
    call_id: Text
    identity: ForecastIdentity
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    unknown_exposure_usd: Decimal = Field(default=Decimal(0), ge=0)

    @model_validator(mode="after")
    def valid_measurement(self) -> ForecastObservation:
        if (self.input_tokens is None) != (self.output_tokens is None):
            raise ValueError("partial usage is unknown and must not enter statistics")
        if self.input_tokens is None and self.unknown_exposure_usd <= 0:
            raise ValueError("unknown usage requires retained exposure")
        if self.input_tokens is not None and self.unknown_exposure_usd != 0:
            raise ValueError("measured usage cannot also be unknown exposure")
        return self


class StageForecast(V3Model):
    sample_size: int = Field(ge=0, le=50)
    basis: Literal["compatible_p90", "sparse_maximum_default", "maximum_default"]
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(gt=0)
    cost_usd: Decimal = Field(ge=0)
    unknown_exposure_usd: Decimal = Field(ge=0)
    unknown_count: int = Field(ge=0)


@lru_cache(maxsize=32)
def _price_digest(model: str, version: str) -> str:
    cap = v3_price_cap(model, price_version=version)
    payload = json.dumps(
        cap.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(payload.encode()).hexdigest()


@lru_cache(maxsize=128)
def _route_digest(option: V3ModelOption, output_tokens: int) -> str:
    route = V2PhysicalModelRoute(
        logical_alias=option.id,
        provider_name="openai" if option.provider == "openai" else "xiaomi-mimo",
        adapter_version=option.adapter_identity,
        base_url=option.base_url,
        physical_model=option.model,
        max_completion_tokens=output_tokens,
        price_cap=v3_price_cap(option.model, price_version=option.price_version),
    )
    payload = json.dumps(
        route.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def request_bound(
    request: LLMRequest,
    config: MimoConfig | MimoRouteConfig | LunaConfig,
    option: V3ModelOption,
    route: V3StageRoute,
) -> RequestBound:
    """Bound the exact adapter payload without retaining its potentially private text."""
    if (
        route.stage != v3_stage_key(request.stage)
        or route.choice != option.id.value
        or route.model != option.model
        or route.effort != option.reasoning_effort
        or route.fixed_thinking != option.fixed_thinking
        or route.adapter != option.adapter_identity
        or route.provider != config.provider_name
        or route.completion_tokens != config.max_completion_tokens
        or route.route_sha256 != _route_digest(option, route.completion_tokens)
        or route.pricing_sha256 != _price_digest(option.model, option.price_version)
    ):
        raise ValueError("request differs from the frozen V3 route")
    payload = _request_payload(request, config, option)
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    inputs = v3_input_tokens(request, config, option)
    outputs = route.completion_tokens
    if inputs > option.max_input_tokens or inputs + outputs > option.context_window:
        raise ValueError("complete request exceeds the selected model context")
    bound = RequestBound(
        route=route,
        endpoint=option.base_url + option.endpoint,
        context=option.context_window,
        price_version=option.price_version,
        request_sha256=hashlib.sha256(encoded).hexdigest(),
        input_tokens=inputs,
        output_tokens=outputs,
        max_cost_usd=v3_price_cap(option.model, price_version=option.price_version).upper_bound(
            inputs, outputs
        ),
    )
    validate_request_bound(bound, route)
    return bound


def validate_request_bound(bound: RequestBound, route: V3StageRoute) -> None:
    """Validate a persisted bound against its frozen route and current tariff.

    The durable owner must authenticate its persisted bound and request digest; the
    original private payload is deliberately unavailable to this replay check.
    """
    from researchassistant.providers.model_choices import V3_MODEL_OPTIONS

    options = [o for o in V3_MODEL_OPTIONS if o.id.value == route.choice]
    if len(options) != 1:
        raise ValueError("unknown V3 route")
    option = options[0]
    cap = v3_price_cap(option.model, price_version=bound.price_version)
    stages = [
        stage
        for stage in (*ACTIVE_MODEL_STAGES, LLMStage.SYNTHESIZER, LLMStage.REVIEWER)
        if v3_stage_key(stage) == route.stage
    ]
    if (
        len(stages) != 1
        or route.completion_tokens != completion_limit_for(stages[0])
        or route.provider != ("openai" if option.provider == "openai" else "xiaomi-mimo")
        or bound.route != route
        or route.model != option.model
        or route.effort != option.reasoning_effort
        or route.fixed_thinking != option.fixed_thinking
        or route.adapter != option.adapter_identity
        or route.route_sha256 != _route_digest(option, route.completion_tokens)
        or route.pricing_sha256 != _price_digest(option.model, option.price_version)
        or bound.price_version != option.price_version
        or bound.endpoint != option.base_url + option.endpoint
        or bound.context != option.context_window
        or bound.output_tokens != route.completion_tokens
        or bound.output_tokens > option.max_output_tokens
        or bound.input_tokens < v3_minimum_input_tokens(option, bound.output_tokens)
        or bound.input_tokens > option.max_input_tokens
        or bound.input_tokens + bound.output_tokens > bound.context
        or bound.max_cost_usd != cap.upper_bound(bound.input_tokens, bound.output_tokens)
    ):
        raise ValueError("persisted V3 request bound does not match the selected route")


def forecast_identity(
    bound: RequestBound, prompt_family: str, workload_size: int
) -> ForecastIdentity:
    route = bound.route
    return ForecastIdentity(
        stage=route.stage,
        model=route.model,
        effort=route.effort,
        prompt_family=prompt_family,
        workload_size=workload_size,
        endpoint=bound.endpoint,
        context=bound.context,
        context_band="long"
        if route.provider == "openai" and bound.input_tokens > 272_000
        else "short",
        price_version=bound.price_version,
        cache_retention=bound.cache_retention,
        service_tier=bound.service_tier,
        route_sha256=route.route_sha256,
        pricing_sha256=route.pricing_sha256,
    )


def forecast_stage(
    identity: ForecastIdentity, bound: RequestBound, observations: Sequence[ForecastObservation]
) -> StageForecast:
    """Reprice latest complete compatible calls at the new complete input bound."""
    validate_request_bound(bound, bound.route)
    if identity != forecast_identity(bound, identity.prompt_family, identity.workload_size):
        raise ValueError("forecast identity does not match request bound")
    seen: dict[str, ForecastObservation] = {}
    complete: list[int] = []
    unknown = Decimal(0)
    unknown_count = 0
    for observation in observations:
        prior = seen.get(observation.call_id)
        if prior is not None:
            if prior != observation:
                raise ValueError("conflicting records for a physical call")
            continue
        seen[observation.call_id] = observation
        if observation.identity != identity:
            continue
        if observation.output_tokens is None:
            unknown = add_usd(unknown, observation.unknown_exposure_usd)
            unknown_count += 1
        elif len(complete) < 50:
            complete.append(min(observation.output_tokens, bound.output_tokens))
    n = len(complete)
    if n >= 10:
        outputs = sorted(complete)[(9 * n + 9) // 10 - 1]
        basis = "compatible_p90"
    else:
        outputs = bound.output_tokens
        basis = "sparse_maximum_default" if n else "maximum_default"
    if n >= 10:
        base_url = bound.endpoint.removesuffix("/chat/completions")
        prices = v3_cache_prices_for_route(
            base_url, identity.model, price_version=identity.price_version
        )
        if prices is None:
            raise ValueError("unpriced forecast route")
        cost = prices.estimate(
            prompt=bound.input_tokens, cached=0, output=outputs, cache_writes=bound.input_tokens
        )
    else:
        cost = bound.max_cost_usd
    return StageForecast(
        sample_size=n,
        basis=basis,
        output_tokens=outputs,
        total_tokens=bound.input_tokens + outputs,
        cost_usd=cost,
        unknown_exposure_usd=unknown,
        unknown_count=unknown_count,
    )
