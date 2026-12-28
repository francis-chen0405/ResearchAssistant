"""Offline Serper Scholar transport, configuration and accounting checks."""

import json
from pathlib import Path

import httpx
import pytest
from test_query_execution import _action, _clock, _freeze, _round_one_query
from test_v2_depth_provider_adapters import _action as depth_action
from test_v2_depth_provider_adapters import _PageObserver, _request

from researchassistant.contracts.model_contracts import DiscoveryProvider as P
from researchassistant.providers.config import ProviderConfigurationError
from researchassistant.providers.discovery_transport import observe_physical_requests
from researchassistant.providers.search import SearchFailureCode, SearchProviderError
from researchassistant.providers.serper_scholar import SerperScholarAdapter, parse_scholar_results
from researchassistant.providers.web_search import WebSearchConfig
from researchassistant.research.v2_orchestrator import _run_round_one_search
from researchassistant.storage.discovery_store import provider_attempt_audit

PROVIDER = P.SERPER_SCHOLAR


def test_scholar_normalizes_only_observed_metadata() -> None:
    request = _request(depth_action(PROVIDER), page_number=1, limit=5)
    results = parse_scholar_results(
        [
            {
                "title": "Study",
                "link": "https://doi.org/10.1234/Example",
                "publicationInfo": "A Author, B Author - Journal, 2024",
                "year": 2024,
                "citedBy": 12,
                "pdfUrl": "https://example.org/paper.pdf",
                "fullTextUrl": "https://example.org/paper",
                "citedByLink": "https://scholar.google.com/scholar?cites=123",
                "versions": [{"link": "https://example.org/alternate"}],
            },
            {
                "title": "Other",
                "link": "https://example.org/other.pdf",
                "publicationInfo": "Journal, 2023",
                "doi": "not a DOI",
                "pdfUrl": "https://user:secret@example.org/private",
                "fullTextUrl": "javascript:alert(1)",
            },
        ],
        request,
    )
    first, second = (r.metadata for r in results)
    assert first.author == "A Author, B Author"
    assert first.doi == first.external_id == "10.1234/example"
    assert first.pdf_url == "https://example.org/paper.pdf"
    assert first.full_text_url == "https://example.org/paper"
    assert first.cited_by_count == 12
    assert first.citation_url == "https://scholar.google.com/scholar?cites=123"
    assert first.alternate_urls == ("https://example.org/alternate",)
    assert second.author is second.doi is second.full_text_url is None
    assert second.pdf_url == "https://example.org/other.pdf"


def test_scholar_key_is_shared_and_required_only_when_enabled() -> None:
    config = WebSearchConfig.from_environment(PROVIDER, {"SERPER_API_KEY": " test-key "})
    assert config.api_key.get_secret_value() == "test-key"
    with pytest.raises(ProviderConfigurationError, match="SERPER_API_KEY"):
        WebSearchConfig.from_environment(PROVIDER, {})


def test_scholar_metadata_and_physical_accounting(tmp_path: Path) -> None:
    path = tmp_path / "scholar.sqlite"
    run_id, _ = _freeze(path, PROVIDER)
    action = _action(run_id, PROVIDER)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "POST"
        assert str(request.url) == "https://google.serper.dev/scholar"
        assert request.headers["X-API-KEY"] == "offline-key"
        assert json.loads(request.content) == {"q": action.query_text}
        return httpx.Response(
            200,
            json={
                "organic": [
                    {
                        "title": "Study",
                        "link": "https://example.org/paper",
                        "snippet": "Finding",
                        "year": 2024,
                        "citedBy": 12,
                        "publicationInfo": "A Author - Journal, 2024",
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = SerperScholarAdapter(
            WebSearchConfig(provider=PROVIDER, api_key="offline-key"), client=client
        )
        result = _run_round_one_search(
            str(path), (_round_one_query(action),), {PROVIDER: adapter}, None, _clock()
        )
    assert result.outcomes[0].succeeded, result.outcomes[0]
    audit = provider_attempt_audit(str(path), run_id)
    assert len(calls) == len(audit.starts) == len(audit.completions) == 1
    assert audit.completions[0].metadata_records == 1
    assert "offline-key" not in audit.starts[0].model_dump_json()


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (402, {}, SearchFailureCode.BUDGET_EXHAUSTED),
        (401, {}, SearchFailureCode.AUTHENTICATION),
        (429, {}, SearchFailureCode.RATE_LIMIT),
        (200, {"unexpected": []}, SearchFailureCode.MALFORMED_RESPONSE),
    ],
)
def test_scholar_failures(status: int, body: dict[str, object], code: SearchFailureCode) -> None:
    request = _request(depth_action(PROVIDER), page_number=1, limit=5)
    observer = _PageObserver()
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body))
    ) as client:
        adapter = SerperScholarAdapter(
            WebSearchConfig(provider=PROVIDER, api_key="offline-key"), client=client
        )
        with observe_physical_requests(observer), pytest.raises(SearchProviderError) as exc:
            adapter.search(request)
    assert exc.value.code is code
    assert len(observer.calls) == 1
