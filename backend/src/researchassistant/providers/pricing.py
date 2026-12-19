"""Conservative provider price-cap arithmetic for fail-closed reservations."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_UP, Decimal

from pydantic import ConfigDict, Field

from researchassistant.contracts.models import StrictModel
from researchassistant.providers.model_choices import MODEL_OPTIONS, V3_PRICE_VERSION, V3ModelOption

DIRECT_MIMO_PRICING_POLICY_VERSION = "xiaomi-mimo-price-cap-2026-08-10-v2"


class ModelPriceCap(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str
    input_usd_per_token: Decimal = Field(gt=0)
    output_usd_per_token: Decimal = Field(gt=0)

    def upper_bound(self, input_tokens: int, output_tokens: int) -> Decimal:
        value = (
            Decimal(input_tokens) * self.input_usd_per_token
            + Decimal(output_tokens) * self.output_usd_per_token
        )
        return value.quantize(Decimal("0.000000001"), rounding=ROUND_UP)


class CacheTokenPrices(StrictModel):
    """Published standard text-token rates; immutable and separate from reservations."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    input_per_million: Decimal = Field(gt=0)
    cached_per_million: Decimal = Field(gt=0)
    output_per_million: Decimal = Field(gt=0)
    cache_write_multiplier: Decimal = Field(default=Decimal("1"), ge=1)
    long_context_threshold: int | None = Field(default=None, gt=0)

    def estimate(
        self, *, prompt: int, cached: int, output: int, cache_writes: int | None
    ) -> Decimal:
        # Missing write counts are not evidence of free writes. MiMo's multiplier
        # is 1 because its published cache-miss tariff has no additional write fee.
        uncached = prompt - cached
        writes = uncached if cache_writes is None else cache_writes
        if min(prompt, cached, output, writes) < 0 or cached + writes > prompt:
            raise ValueError("cache token counts must partition input tokens")
        input_cost = (
            Decimal(cached) * self.cached_per_million
            + Decimal(uncached - writes) * self.input_per_million
            + Decimal(writes) * self.input_per_million * self.cache_write_multiplier
        )
        output_cost = Decimal(output) * self.output_per_million
        if self.long_context_threshold is not None and prompt > self.long_context_threshold:
            input_cost *= 2
            output_cost *= Decimal("1.5")
        return ((input_cost + output_cost) / Decimal(1_000_000)).quantize(
            Decimal("0.000000001"), rounding=ROUND_UP
        )


def cache_prices_for_route(base_url: str, model: str) -> CacheTokenPrices | None:
    """No published discount is inferred for custom endpoints or unknown models.

    Reviewed 2026-09-25 for the selected OpenAI and MiMo models. Source URLs and
    fallback rules are in docs/model-settings.md.
    """
    for option in MODEL_OPTIONS:
        official_url = (
            "https://api.openai.com/v1"
            if option.provider == "openai"
            else "https://api.xiaomimimo.com/v1"
        )
        if base_url == official_url and model == option.model:
            return CacheTokenPrices(
                input_per_million=option.input_per_million,
                cached_per_million=option.cached_input_per_million,
                output_per_million=option.output_per_million,
                cache_write_multiplier=(
                    Decimal("1.25") if option.provider == "openai" else Decimal("1")
                ),
                long_context_threshold=(272_000 if option.provider == "openai" else None),
            )
    if base_url == "https://api.xiaomimimo.com/v1":
        if model == "mimo-v2.5-pro":
            return CacheTokenPrices(
                input_per_million=Decimal("0.435"),
                cached_per_million=Decimal("0.0036"),
                output_per_million=Decimal("0.87"),
            )
        if model == "mimo-v2.5":
            return CacheTokenPrices(
                input_per_million=Decimal("0.14"),
                cached_per_million=Decimal("0.0028"),
                output_per_million=Decimal("0.28"),
            )
    # Historical Standard profiles still use this model outside the active choice catalog.
    if base_url == "https://api.openai.com/v1" and model == "gpt-5.6-luna":
        return CacheTokenPrices(
            input_per_million=Decimal("0.20"),
            cached_per_million=Decimal("0.02"),
            output_per_million=Decimal("1.20"),
            cache_write_multiplier=Decimal("1.25"),
            long_context_threshold=272_000,
        )
    return None


COMPATIBILITY_PRICE_CAPS = {
    "mimo-v2.5-pro": ModelPriceCap(
        model="mimo-v2.5-pro",
        input_usd_per_token=Decimal("0.000005"),
        output_usd_per_token=Decimal("0.000020"),
    ),
    "minimax-m3": ModelPriceCap(
        model="minimax-m3",
        input_usd_per_token=Decimal("0.000005"),
        output_usd_per_token=Decimal("0.000020"),
    ),
}


# Official overseas pay-as-you-go prices on 2026-07-15 were USD 0.435/M
# cache-miss input tokens and USD 0.87/M output tokens. These deliberately rounded-up
# caps fail closed and do not rely on cache-hit discounts.
DIRECT_MIMO_PRICE_CAP = ModelPriceCap(
    model="mimo-v2.5-pro",
    input_usd_per_token=Decimal("0.0000005"),
    output_usd_per_token=Decimal("0.000001"),
)


def price_cap_from_environment(
    environment: Mapping[str, str],
    *,
    model: str,
    environment_prefix: str,
) -> ModelPriceCap:
    """Load explicit v2 pricing; unknown routes never receive a zero-cost fallback."""
    input_name = f"{environment_prefix}_INPUT_USD_PER_TOKEN"
    output_name = f"{environment_prefix}_OUTPUT_USD_PER_TOKEN"
    input_value = environment.get(input_name, "").strip()
    output_value = environment.get(output_name, "").strip()
    if not input_value or not output_value:
        raise ValueError(
            f"{input_name} and {output_name} are required for deterministic route pricing"
        )
    try:
        return ModelPriceCap(
            model=model,
            input_usd_per_token=Decimal(input_value),
            output_usd_per_token=Decimal(output_value),
        )
    except Exception as exc:
        raise ValueError(
            f"{environment_prefix} route pricing must be positive decimal USD-per-token values"
        ) from exc


def conservative_token_estimate(text: str) -> int:
    """Return a deliberately conservative UTF-8 input estimate (one token/byte)."""
    return max(1, len(text.encode("utf-8")))


def _v3_price_option(model: str, price_version: str) -> V3ModelOption:
    # Consult the catalog at call time; historical V2 prices remain separate.
    from researchassistant.providers.model_choices import V3_MODEL_OPTIONS

    if price_version != V3_PRICE_VERSION:
        raise ValueError("V3 pricing version is stale or unsupported; refresh the model catalog")
    for option in V3_MODEL_OPTIONS:
        if option.model == model and option.price_version == price_version:
            return option
    raise ValueError(f"No current V3 pricing for model {model!r}")


def _validate_v3_tariff(provider: str, cache_retention: str, service_tier: str) -> None:
    if service_tier != "default":
        raise ValueError("Only the default V3 service tier is priced")
    if cache_retention not in ("30m", "12h"):
        raise ValueError("Unsupported V3 cache retention")
    if provider != "openai" and cache_retention != "30m":
        raise ValueError("Extended cache retention is not priced for this provider")


def v3_price_cap(
    model: str,
    *,
    price_version: str = V3_PRICE_VERSION,
    cache_retention: str = "30m",
    service_tier: str = "default",
) -> ModelPriceCap:
    """Conservative V3 reservation independent of any assumed cache hits.

    Catalog caps cover the full-input long-context and write rates and retain
    the existing output margin; the extended write tariff doubles input.
    """
    option = _v3_price_option(model, price_version)
    _validate_v3_tariff(option.provider, cache_retention, service_tier)
    input_multiplier = Decimal(2) if cache_retention == "12h" else Decimal(1)
    return ModelPriceCap(
        model=model,
        input_usd_per_token=option.input_cap_per_million * input_multiplier / Decimal(1_000_000),
        output_usd_per_token=option.output_cap_per_million / Decimal(1_000_000),
    )


def v3_cache_prices_for_route(
    base_url: str,
    model: str,
    *,
    price_version: str = V3_PRICE_VERSION,
    cache_retention: str = "30m",
    service_tier: str = "default",
) -> CacheTokenPrices | None:
    """Return exact standard rates only for a verified V3 endpoint and tariff."""
    option = _v3_price_option(model, price_version)
    _validate_v3_tariff(option.provider, cache_retention, service_tier)
    if base_url != option.base_url:
        return None
    write_multiplier = Decimal("1.25") if option.provider == "openai" else Decimal(1)
    if cache_retention == "12h":
        write_multiplier *= 2
    return CacheTokenPrices(
        input_per_million=option.input_per_million,
        cached_per_million=option.cached_input_per_million,
        output_per_million=option.output_per_million,
        cache_write_multiplier=write_multiplier,
        long_context_threshold=272_000 if option.provider == "openai" else None,
    )
