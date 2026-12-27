"""Offline Firecrawl transport boundaries."""

import httpx
import pytest

from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.providers.config import FirecrawlConfig
from researchassistant.providers.firecrawl import FirecrawlAcquisitionAdapter
from researchassistant.providers.scraper import ScraperProviderError


def test_firecrawl_rejects_wrong_origin_before_sending_credentials() -> None:
    calls = []
    client = httpx.Client(
        base_url="https://other.invalid",
        transport=httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200)),
    )
    adapter = FirecrawlAcquisitionAdapter(
        FirecrawlConfig(api_key="offline"),
        client=client,
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with pytest.raises(ScraperProviderError):
        adapter.scrape(ScrapeRequest(url="https://example.org/study", timeout_seconds=10))
    assert not calls


@pytest.mark.parametrize("length", ["999999999", "9" * 5000])
def test_firecrawl_rejects_oversized_response_without_reading(length: str) -> None:
    client = httpx.Client(
        base_url="https://api.firecrawl.dev",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers={"content-length": length}, content=b"x")
        ),
        follow_redirects=True,
    )
    adapter = FirecrawlAcquisitionAdapter(
        FirecrawlConfig(api_key="offline"),
        client=client,
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with pytest.raises(ScraperProviderError, match="bounds"):
        adapter.scrape(ScrapeRequest(url="https://example.org/study", timeout_seconds=10))


def test_firecrawl_does_not_follow_redirects_with_credentials() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(307, headers={"location": "https://other.invalid/"})

    client = httpx.Client(
        base_url="https://api.firecrawl.dev",
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    )
    adapter = FirecrawlAcquisitionAdapter(
        FirecrawlConfig(api_key="offline"),
        client=client,
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with pytest.raises(ScraperProviderError):
        adapter.scrape(ScrapeRequest(url="https://example.org/study", timeout_seconds=10))
    assert len(calls) == 1
