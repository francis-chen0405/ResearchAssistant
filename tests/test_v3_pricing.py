"""V3 tariff bounds and cache accounting remain separate from V2."""

from decimal import Decimal

import pytest

from providers.pricing import v3_cache_prices_for_route, v3_price_cap


@pytest.mark.parametrize(
    ("model", "input_cap", "output_cap"),
    [
        ("gpt-6-luna", "0.25", "0.75"),
        ("gpt-6.1-terra", "2.50", "7.50"),
        ("gpt-6.2-sol", "5.00", "15.00"),
        ("gpt-6.3-astra", "20.00", "60.00"),
    ],
)
def test_gpt_caps_preserve_margins(model: str, input_cap: str, output_cap: str) -> None:
    cap = v3_price_cap(model)
    assert cap.input_usd_per_token * 1_000_000 == Decimal(input_cap)
    assert cap.output_usd_per_token * 1_000_000 == Decimal(output_cap)
    extended = v3_price_cap(model, cache_retention="12h")
    assert extended.input_usd_per_token == cap.input_usd_per_token * 2
    assert extended.output_usd_per_token == cap.output_usd_per_token


def test_long_context_and_cache_write_rates() -> None:
    short = v3_cache_prices_for_route("https://api.openai.com/v1", "gpt-6-luna")
    extended = v3_cache_prices_for_route(
        "https://api.openai.com/v1", "gpt-6-luna", cache_retention="12h"
    )
    assert short is not None and extended is not None
    assert short.estimate(prompt=272000, cached=0, output=1000, cache_writes=None) == Decimal(
        "0.034500000"
    )
    assert short.estimate(prompt=272001, cached=0, output=1000, cache_writes=None) == Decimal(
        "0.068750250"
    )
    assert extended.estimate(prompt=1000, cached=500, output=0, cache_writes=100) == Decimal(
        "0.000070000"
    )
    with pytest.raises(ValueError):
        short.estimate(prompt=1000, cached=800, output=1, cache_writes=201)


def test_fail_closed_for_unknown_or_stale_tariffs() -> None:
    with pytest.raises(ValueError, match="stale"):
        v3_price_cap("gpt-6-luna", price_version="old")
    with pytest.raises(ValueError, match="No current"):
        v3_price_cap("unknown")
    with pytest.raises(ValueError, match="service tier"):
        v3_price_cap("gpt-6-luna", service_tier="priority")
    with pytest.raises(ValueError, match="retention"):
        v3_price_cap("gpt-6-luna", cache_retention="1y")
    assert v3_cache_prices_for_route("https://example.test/v1", "gpt-6-luna") is None


def test_output_only_bounds() -> None:
    assert v3_price_cap("gpt-6.3-astra").upper_bound(0, 16384) == Decimal("0.983040000")
    assert v3_price_cap("gpt-6.2-sol").upper_bound(0, 16384) == Decimal("0.245760000")


@pytest.mark.parametrize("model", ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.3-astra"])
@pytest.mark.parametrize("retention", ["30m", "12h"])
@pytest.mark.parametrize("prompt", [272000, 272001])
def test_cap_covers_all_input_as_cache_writes(model: str, retention: str, prompt: int) -> None:
    rates = v3_cache_prices_for_route("https://api.openai.com/v1", model, cache_retention=retention)
    assert rates is not None
    actual = rates.estimate(prompt=prompt, cached=0, output=16384, cache_writes=None)
    assert v3_price_cap(model, cache_retention=retention).upper_bound(prompt, 16384) >= actual


@pytest.mark.parametrize("model", ["mimo-v2.6-pro", "mimo-v2.6-flash"])
def test_mimo_keeps_existing_caps_and_cache_prices(model: str) -> None:
    cap = v3_price_cap(model)
    rates = v3_cache_prices_for_route("https://api.xiaomimimo.com/v1", model)
    assert rates is not None
    assert cap.upper_bound(1000, 1000) >= rates.estimate(
        prompt=1000, cached=0, output=1000, cache_writes=None
    )
    with pytest.raises(ValueError, match="retention"):
        v3_price_cap(model, cache_retention="12h")
