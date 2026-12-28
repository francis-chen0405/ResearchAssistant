"""Bounded Google Scholar discovery through Serper's authenticated API."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

import httpx
from pydantic import ValidationError

from researchassistant.contracts.discovery_v2 import safe_location
from researchassistant.contracts.models import DiscoveryProvider
from researchassistant.contracts.search import (
    SearchDiscoveryMetadata,
    SearchFailureCode,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from researchassistant.providers.bounded_network import DeadlineHTTPTransport
from researchassistant.providers.discovery_transport import (
    bounded_send,
    physical_request,
)
from researchassistant.providers.search import (
    SearchProviderError,
    SearchTimeoutError,
    compiled_parameters,
)
from researchassistant.providers.web_search import WebSearchConfig, _raise_status

_ORIGIN = "https://google.serper.dev"
_DOI = re.compile(r"10\.\d{4,9}/[^\s?#]+", re.IGNORECASE)


def _url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return None
    except ValueError:
        return None
    try:
        return safe_location(value)
    except ValueError:
        return None


def _doi(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    value = value.strip()
    if value.lower().startswith(
        (
            "https://doi.org/",
            "http://doi.org/",
            "https://dx.doi.org/",
            "http://dx.doi.org/",
        )
    ):
        value = unquote(urlsplit(value).path.lstrip("/"))
    elif value.lower().startswith("doi:"):
        value = value[4:].strip()
    return value.lower() if _DOI.fullmatch(value) else None


def _author(item: dict) -> str | None:
    # Scholar's publicationInfo separates its author prefix from venue and year.
    authors = item.get("authors")
    if isinstance(authors, list):
        names = [a[:200].strip() for a in authors[:50] if isinstance(a, str) and a.strip()]
        if names:
            return "; ".join(names)[:2000]
    if isinstance(authors, str) and authors.strip():
        return authors.strip()[:2000]
    info = item.get("publicationInfo")
    if isinstance(info, str) and " - " in info[:2000]:
        prefix = info[:2000].split(" - ", 1)[0].strip()
        if prefix:
            return prefix[:2000]
    return None


def scholar_records(body: object) -> list | None:
    if not isinstance(body, dict):
        return None
    records = body.get("organic")
    if records is None and isinstance(body.get("searchParameters"), dict):
        return []
    return records if isinstance(records, list) else None


def parse_scholar_results(records: list, request: SearchRequest) -> list[SearchResult]:
    results: list[SearchResult] = []
    seen: set[str] = set()
    for rank, item in enumerate(records[: request.limit], start=1):
        if not isinstance(item, dict):
            continue
        url, title = item.get("link"), item.get("title")
        if not _url(url) or not isinstance(title, str) or not title.strip() or url in seen:
            continue
        year, citations = item.get("year"), item.get("citedBy")
        snippet = item.get("snippet")
        doi = _doi(item.get("doi"))
        if not doi:
            try:
                if urlsplit(url).hostname in {"doi.org", "dx.doi.org"}:
                    doi = _doi(url)
            except ValueError:
                continue
        pdf_url = _url(item.get("pdfUrl"))
        if not pdf_url and _url(url) and urlsplit(url).path.lower().endswith(".pdf"):
            pdf_url = url
        versions = item.get("versions")
        alternate_urls = tuple(
            dict.fromkeys(
                alternate
                for entry in (versions[:10] if isinstance(versions, list) else [])
                if (alternate := _url(entry.get("link") if isinstance(entry, dict) else entry))
            )
        )
        try:
            result = SearchResult(
                original_url=url,
                title=title[:1000],
                snippet=snippet[:4000] if isinstance(snippet, str) else None,
                rank=rank,
                metadata=SearchDiscoveryMetadata(
                    engine=DiscoveryProvider.SERPER_SCHOLAR.value,
                    provider_page=1,
                    raw_provider_rank=rank,
                    category="scholarly",
                    author=_author(item),
                    doi=doi,
                    external_id=doi,
                    pdf_url=pdf_url,
                    full_text_url=_url(item.get("fullTextUrl")),
                    citation_url=_url(item.get("citedByLink")),
                    alternate_urls=alternate_urls,
                    published_at=str(year) if type(year) is int and 1000 <= year <= 9999 else None,
                    cited_by_count=citations if type(citations) is int and citations >= 0 else None,
                ),
            )
        except (ValidationError, ValueError):
            continue
        results.append(result)
        seen.add(url)
    return results


class SerperScholarAdapter:
    """One physical POST per query. Scholar paging is intentionally unexposed."""

    physical_accounting = True

    def __init__(self, config: WebSearchConfig, *, client: httpx.Client | None = None) -> None:
        if config.provider is not DiscoveryProvider.SERPER_SCHOLAR:
            raise ValueError("Serper Scholar requires its own provider configuration")
        self._config = config
        self._client = client or httpx.Client(
            transport=DeadlineHTTPTransport(),
            trust_env=False,
            timeout=config.deadlines.search_seconds,
            follow_redirects=False,
        )

    def search(self, request: SearchRequest) -> SearchResponse:
        names = frozenset({"q"})
        expected = {"q": request.query_text}
        if (
            request.provider is not DiscoveryProvider.SERPER_SCHOLAR
            or request.page_number != 1
            or request.limit > 10
            or request.compiled_query is None
            or compiled_parameters(request, allowed_names=names, required_names=names) != expected
        ):
            raise SearchProviderError(
                SearchFailureCode.PERMANENT_FAILURE,
                "Serper Scholar requires a matching first-page compiled query",
            )
        try:
            response = physical_request(
                request,
                expected,
                lambda: bounded_send(
                    self._client,
                    "POST",
                    _ORIGIN + "/scholar",
                    expected_base_url=_ORIGIN,
                    headers={"X-API-KEY": self._config.api_key.get_secret_value()},
                    json=expected,
                    timeout=self._config.deadlines.search_seconds,
                ),
            )
        except httpx.TimeoutException as exc:
            raise SearchTimeoutError(
                SearchFailureCode.TIMEOUT, "serper_scholar timed out", retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise SearchProviderError(
                SearchFailureCode.CONNECTION,
                "serper_scholar connection failed",
                retryable=True,
            ) from exc
        if response.status_code == 402:
            raise SearchProviderError(
                SearchFailureCode.BUDGET_EXHAUSTED, "Serper credits exhausted"
            )
        _raise_status(DiscoveryProvider.SERPER_SCHOLAR, response.status_code)
        try:
            records = scholar_records(response.json())
        except (ValueError, RecursionError):
            records = None
        if records is None:
            raise SearchProviderError(
                SearchFailureCode.MALFORMED_RESPONSE,
                "serper_scholar returned invalid results",
            )
        return SearchResponse(
            results=parse_scholar_results(records, request),
            provider_name=DiscoveryProvider.SERPER_SCHOLAR.value,
            provider_version="google-scholar",
            adapter_version="bounded-serper-scholar-v1",
            search_type="scholar",
        )
