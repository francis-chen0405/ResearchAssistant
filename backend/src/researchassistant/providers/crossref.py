"""Optional Crossref source-identity enrichment for fresh-v2 discovery metadata."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpcore
import httpx

from researchassistant.contracts.discovery_v2 import normalize_doi
from researchassistant.contracts.models import CrossrefIdentityMetadata
from researchassistant.providers.bounded_network import DeadlineHTTPTransport
from researchassistant.providers.config import DeadlineConfig
from researchassistant.providers.discovery_transport import bounded_send
from researchassistant.providers.search import SearchProviderError


class CrossrefEnrichmentError(RuntimeError):
    """An optional identity lookup failed; discovery callers must continue without it."""


class CrossrefEnricher:
    """Resolve one DOI to canonical bibliographic identity without supplying evidence."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.crossref.org",
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(
            base_url=self._base_url,
            transport=DeadlineHTTPTransport(ssl_context=httpcore.default_ssl_context()),
            trust_env=False,
            timeout=DeadlineConfig().search_seconds,
        )

    def resolve(self, doi: str) -> CrossrefIdentityMetadata:
        """Return verified title/author/date metadata or raise an optional-lookup failure."""
        expected = normalize_doi(doi)
        try:
            response = bounded_send(
                self._client,
                "GET",
                f"/works/{quote(expected, safe='')}",
                expected_base_url=self._base_url,
            )
        except (httpx.HTTPError, SearchProviderError) as exc:
            raise CrossrefEnrichmentError("Crossref request failed") from exc
        if response.status_code != 200:
            raise CrossrefEnrichmentError(f"Crossref returned HTTP {response.status_code}")
        try:
            body = response.json()
        except (ValueError, RecursionError) as exc:
            raise CrossrefEnrichmentError("Crossref returned invalid JSON") from exc
        message = body.get("message") if isinstance(body, dict) else None
        if not isinstance(message, dict):
            raise CrossrefEnrichmentError("Crossref response omitted work metadata")
        returned = _string(message.get("DOI"))
        try:
            canonical_doi = normalize_doi(returned) if returned is not None else None
        except ValueError as exc:
            raise CrossrefEnrichmentError("Crossref returned an invalid work identifier") from exc
        if canonical_doi != expected:
            raise CrossrefEnrichmentError("Crossref work identifier differs from the requested DOI")
        title = _first_string(message.get("title"))
        return CrossrefIdentityMetadata(
            doi=canonical_doi,
            canonical_title=title,
            canonical_authors=_authors(message.get("author")),
            publication_date=_publication_date(message),
            container_title=_first_string(message.get("container-title")),
            verified=True,
        )


def _string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _first_string(value: object) -> str | None:
    if not isinstance(value, list):
        return None
    return next((_string(item) for item in value if _string(item)), None)


def _authors(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    names: list[str] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        given, family = _string(item.get("given")), _string(item.get("family"))
        name = " ".join(part for part in (given, family) if part)
        if name:
            names.append(name)
    return tuple(names)


def _publication_date(message: dict[str, Any]) -> str | None:
    for key in ("published-print", "published-online", "issued"):
        value = message.get(key)
        if not isinstance(value, dict) or not isinstance(value.get("date-parts"), list):
            continue
        parts = value["date-parts"]
        if not parts or not isinstance(parts[0], list) or not parts[0]:
            continue
        numeric = parts[0]
        if all(isinstance(part, int) for part in numeric[:3]):
            return "-".join(
                str(part).zfill(2) if index else str(part) for index, part in enumerate(numeric[:3])
            )
    return None
