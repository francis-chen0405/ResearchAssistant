"""Bind normalized discovery to the same parsers used by the provider adapters."""

import json
from xml.etree import ElementTree

from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.search import SearchRequest, SearchResult
from researchassistant.contracts.v3_common import digest
from researchassistant.providers.search import SearchProviderError


def results_digest(
    results: tuple[SearchResult, ...] | list[SearchResult], cursor: str | None
) -> str:
    return digest(
        json.dumps(
            {
                "results": [r.model_dump(mode="json") for r in results],
                "next_cursor": cursor,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def physical_results_digest(
    request: SearchRequest, raw: bytes, *, pubmed_ids: tuple[str, ...] = ()
) -> str | None:
    """Return no proof for malformed responses. PubMed uses its prior search IDs."""
    try:
        provider = request.provider
        cursor = None
        if provider is DiscoveryProvider.ARXIV:
            from researchassistant.providers.arxiv import _parse_entries

            results = _parse_entries(
                ElementTree.fromstring(raw),
                request.limit,
                rank_offset=request.page_offset,
                provider_page=request.page_number,
            )
        else:
            body = json.loads(raw)
            if not isinstance(body, dict):
                return None
            if provider is DiscoveryProvider.EXA:
                from researchassistant.providers.exa import _parse_results

                results = _parse_results(body["results"], request)
            elif provider is DiscoveryProvider.SERPSEARCH:
                from researchassistant.providers.serpsearch import _parse_results

                results = _parse_results(body["organic_results"], request)
            elif provider is DiscoveryProvider.SERPER_SCHOLAR:
                from researchassistant.providers.serper_scholar import (
                    parse_scholar_results,
                    scholar_records,
                )

                records = scholar_records(body)
                if records is None:
                    return None
                results = parse_scholar_results(records, request)
            elif provider in (DiscoveryProvider.BRAVE, DiscoveryProvider.SERPER):
                from researchassistant.providers.web_search import (
                    _ENDPOINTS,
                    _parse_results,
                    web_result_records,
                )

                records = web_result_records(provider, body)
                if records is None:
                    return None
                results = _parse_results(records, request, provider, _ENDPOINTS[provider])
            elif provider is DiscoveryProvider.OPENALEX:
                from researchassistant.providers.openalex import _parse_results

                results = _parse_results(
                    body["results"],
                    request.limit,
                    request.page_offset,
                    provider_page=request.page_number,
                )
                meta = body.get("meta")
                next_cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
                cursor = next_cursor if isinstance(next_cursor, str) and next_cursor else None
            elif provider is DiscoveryProvider.PUBMED:
                from researchassistant.providers.pubmed import _parse_records

                if not pubmed_ids or not isinstance(body.get("result"), dict):
                    return None
                results = _parse_records(
                    list(pubmed_ids),
                    body["result"],
                    request.limit,
                    rank_offset=request.page_offset,
                    provider_page=request.page_number,
                )
            else:
                return None
        return results_digest(results, cursor)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
        ElementTree.ParseError,
        SearchProviderError,
    ):
        return None


def provider_descriptor(provider: str) -> tuple[str, str, str]:
    """Return the adapter's fixed identity for a normalized provider."""
    from researchassistant.providers.config import (
        ArxivConfig,
        ExaConfig,
        OpenAlexConfig,
        PubMedConfig,
        SerpSearchConfig,
    )
    from researchassistant.providers.web_search import _ENDPOINTS

    key = DiscoveryProvider(provider)
    if key is DiscoveryProvider.SERPER_SCHOLAR:
        return provider, "google-scholar", "bounded-serper-scholar-v1"
    if key in _ENDPOINTS:
        return provider, _ENDPOINTS[key].version, "bounded-web-search-v1"
    config = {
        DiscoveryProvider.ARXIV: ArxivConfig,
        DiscoveryProvider.EXA: ExaConfig,
        DiscoveryProvider.OPENALEX: OpenAlexConfig,
        DiscoveryProvider.PUBMED: PubMedConfig,
        DiscoveryProvider.SERPSEARCH: SerpSearchConfig,
    }[key]
    fields = config.model_fields
    version = "search-api" if key is DiscoveryProvider.EXA else fields["provider_version"].default
    return provider, version, fields["adapter_version"].default
