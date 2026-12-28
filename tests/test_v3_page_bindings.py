"""Offline parity between normalized page bindings and physical adapters."""

import json

import httpx
import pytest
from test_v2_depth_provider_adapters import _action, _PageObserver, _request

from researchassistant.contracts.model_contracts import DiscoveryProvider as P
from researchassistant.providers.arxiv import ArxivSearchAdapter
from researchassistant.providers.config import (
    ArxivConfig,
    ExaConfig,
    OpenAlexConfig,
    PubMedConfig,
    SerpSearchConfig,
)
from researchassistant.providers.discovery_transport import observe_physical_requests
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.openalex import OpenAlexSearchAdapter
from researchassistant.providers.pubmed import PubMedSearchAdapter
from researchassistant.providers.serper_scholar import SerperScholarAdapter
from researchassistant.providers.serpsearch import SerpSearchAdapter
from researchassistant.providers.v3_page_bindings import (
    physical_results_digest,
    provider_descriptor,
    results_digest,
)
from researchassistant.providers.web_search import WebSearchAdapter, WebSearchConfig


@pytest.mark.parametrize("provider", list(P))
def test_physical_page_binding_matches_adapter(provider: P) -> None:
    item = {
        "url": "https://example.org/a",
        "link": "https://example.org/a",
        "title": "Example",
        "description": "Description",
        "snippet": "Description",
    }
    body = {
        P.ARXIV: b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        b"<id>https://arxiv.org/abs/2401.00001</id><title>Example</title>"
        b"<summary>Description</summary></entry></feed>",
        P.PUBMED: {"result": {"123": {"title": "Example", "pubdate": "2025 Jan"}}},
        P.OPENALEX: {
            "results": [{"id": "https://openalex.org/W123", "title": "Example"}],
            "meta": {"next_cursor": "cursor"},
        },
        P.EXA: {"results": [item]},
        P.SERPSEARCH: {"organic_results": [item]},
        P.BRAVE: {"web": {"results": [item]}},
        P.SERPER: {"organic": [item]},
        P.SERPER_SCHOLAR: {"organic": [item]},
    }[provider]
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    configs = {
        P.ARXIV: (ArxivSearchAdapter, ArxivConfig()),
        P.PUBMED: (PubMedSearchAdapter, PubMedConfig()),
        P.OPENALEX: (OpenAlexSearchAdapter, OpenAlexConfig(api_key="fake")),
        P.EXA: (ExaSearchAdapter, ExaConfig(api_key="fake")),
        P.SERPSEARCH: (SerpSearchAdapter, SerpSearchConfig(api_key="fake")),
    }
    base_url = configs[provider][1].base_url if provider in configs else "https://example.org"

    def handler(request: httpx.Request) -> httpx.Response:
        if provider == P.PUBMED and request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["123"]}})
        return httpx.Response(200, content=raw)

    with httpx.Client(base_url=base_url, transport=httpx.MockTransport(handler)) as client:
        if provider in configs:
            adapter_type, config = configs[provider]
            kwargs = {"sleep": lambda _: None} if provider == P.PUBMED else {}
            adapter = adapter_type(config, client=client, **kwargs)
        else:
            adapter_type = (
                SerperScholarAdapter if provider == P.SERPER_SCHOLAR else WebSearchAdapter
            )
            adapter = adapter_type(
                WebSearchConfig(provider=provider, api_key="fake"), client=client
            )
        request = _request(_action(provider), page_number=1)
        with observe_physical_requests(_PageObserver()):
            response = adapter.search(request)

    assert physical_results_digest(request, raw, pubmed_ids=("123",)) == results_digest(
        response.results, response.next_cursor
    )
    assert provider_descriptor(provider.value) == (
        response.provider_name,
        response.provider_version,
        response.adapter_version,
    )
