"""Identifier-checked OA location projections. Dispatch and billing belong to the caller.

Provider URLs are observations, never authorization to bypass the capture transport's
public-network and redirect checks. No credentials are included in a location.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, urlsplit

from researchassistant.contracts.discovery_v2 import (
    V2WorkIdentity,
    normalize_doi,
    safe_location,
)

Version = Literal["published", "accepted", "submitted", "unknown"]
Kind = Literal["tei", "pdf", "landing"]
Host = Literal["publisher", "repository", "unknown"]


class ScholarlyIdentityConflict(ValueError):
    """A provider response contradicts the requested work identity."""


@dataclass(frozen=True)
class ScholarlyLocation:
    url: str
    version: Version
    kind: Kind
    host_type: Host
    doi: str | None
    provider: Literal["openalex", "unpaywall"]


def _doi(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ScholarlyIdentityConflict("invalid provider DOI")
    try:
        return normalize_doi(value)
    except ValueError as exc:
        raise ScholarlyIdentityConflict("invalid provider DOI") from exc


def _openalex_id(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"(?:https://openalex.org/)?W[0-9]{1,20}", value):
        return value.rsplit("/", 1)[-1]
    return None


def _title(value: object) -> str:
    return " ".join(re.findall(r"\w+", value.casefold())) if isinstance(value, str) else ""


def _check_title(value: object, expected: V2WorkIdentity) -> None:
    if expected.title and value and _title(value) != _title(expected.title):
        raise ScholarlyIdentityConflict("provider title conflicts with requested work")


def _public_candidate(value: object) -> str | None:
    # Syntax checks only. The capture transport must resolve and validate every hop.
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\x00-\x20\x7f]", value):
        return None
    try:
        safe_location(value)
        parsed = urlsplit(value)
        if parsed.port not in (None, 80, 443) or parsed.fragment:
            return None
        # Content API URLs require credentials and must use the dedicated path below.
        if parsed.hostname == "content.openalex.org":
            return None
    except ValueError:
        return None
    return value


def _version(value: object) -> Version:
    versions: dict[str, Version] = {
        "publishedVersion": "published",
        "acceptedVersion": "accepted",
        "submittedVersion": "submitted",
    }
    return versions.get(value, "unknown") if isinstance(value, str) else "unknown"


def _host(value: object) -> Host:
    return value if value in ("publisher", "repository") else "unknown"  # type: ignore[return-value]


def _ordered(locations: list[ScholarlyLocation]) -> tuple[ScholarlyLocation, ...]:
    versions = {"published": 0, "accepted": 1, "submitted": 2, "unknown": 3}
    kinds = {"tei": 0, "pdf": 1, "landing": 2}
    locations.sort(key=lambda loc: (kinds[loc.kind], versions[loc.version]))
    seen: set[str] = set()
    result = []
    for location in locations:
        if location.url not in seen:
            seen.add(location.url)
            result.append(location)
        if len(result) == 8:
            break
    return tuple(result)


def resolve_openalex(payload: object, expected: V2WorkIdentity) -> tuple[ScholarlyLocation, ...]:
    """Project a single Works response, rejecting contradictory strong identifiers."""
    if not isinstance(payload, dict):
        raise ScholarlyIdentityConflict("invalid OpenAlex response")
    wid = _openalex_id(payload.get("id"))
    expected_id = _openalex_id(expected.provider_work_id)
    doi = _doi(payload.get("doi"))
    if (
        not wid
        or (expected.provider_work_id and not expected_id)
        or (expected_id and wid != expected_id)
        or (expected.doi and doi != expected.doi)
        or not (expected_id or expected.doi)
        or payload.get("is_retracted") is True
        or payload.get("is_withdrawn") is True
        or payload.get("is_pulled") is True
    ):
        raise ScholarlyIdentityConflict("OpenAlex identity is missing, conflicting or withdrawn")
    _check_title(payload.get("title"), expected)
    year = payload.get("publication_year")
    if expected.publication_year and year and year != expected.publication_year:
        raise ScholarlyIdentityConflict("OpenAlex publication year conflicts")
    locations: list[ScholarlyLocation] = []
    content = payload.get("content_urls")
    if isinstance(content, dict):
        for field, kind, suffix in (
            ("grobid_xml", "tei", ".grobid-xml"),
            ("pdf", "pdf", ".pdf"),
        ):
            url = f"https://content.openalex.org/works/{wid}{suffix}"
            # Only a documented URL for this exact work is eligible for keyed retrieval.
            if content.get(field) == url:
                locations.append(
                    ScholarlyLocation(url, "unknown", kind, "unknown", doi, "openalex")
                )
    raw = [payload.get("best_oa_location"), payload.get("primary_location")]
    extra = payload.get("locations")
    if isinstance(extra, list):
        raw.extend(extra[:64])
    for item in raw:
        if not isinstance(item, dict) or item.get("is_oa") is not True:
            continue
        version = _version(item.get("version"))
        source = item.get("source")
        source_type = _host(source.get("type")) if isinstance(source, dict) else "unknown"
        for field, kind in (("pdf_url", "pdf"), ("landing_page_url", "landing")):
            url = _public_candidate(item.get(field))
            if url:
                locations.append(
                    ScholarlyLocation(url, version, kind, source_type, doi, "openalex")
                )
    return _ordered(locations)


def resolve_unpaywall(payload: object, expected: V2WorkIdentity) -> tuple[ScholarlyLocation, ...]:
    """Project OA copies only after an exact DOI response check."""
    if not isinstance(payload, dict) or not expected.doi:
        raise ScholarlyIdentityConflict("Unpaywall requires a DOI response and expected DOI")
    doi = _doi(payload.get("doi"))
    if doi != expected.doi:
        raise ScholarlyIdentityConflict("Unpaywall DOI conflicts")
    _check_title(payload.get("title"), expected)
    year = payload.get("year")
    if expected.publication_year and year and year != expected.publication_year:
        raise ScholarlyIdentityConflict("Unpaywall publication year conflicts")
    if payload.get("is_oa") is not True or payload.get("is_paratext") is True:
        return ()
    raw = [payload.get("best_oa_location")]
    extra = payload.get("oa_locations")
    if isinstance(extra, list):
        raw.extend(extra[:64])
    locations: list[ScholarlyLocation] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        version = _version(item.get("version"))
        host = _host(item.get("host_type"))
        for field, kind in (
            ("url_for_pdf", "pdf"),
            ("url_for_landing_page", "landing"),
        ):
            url = _public_candidate(item.get(field))
            if url:
                locations.append(ScholarlyLocation(url, version, kind, host, doi, "unpaywall"))
    return _ordered(locations)


def unpaywall_request(
    doi: str | None, contact_email: str | None
) -> tuple[str, dict[str, str]] | None:
    """Build one fixed-origin lookup; return unavailable when contact/DOI is absent.

    The caller must explicitly configure the contact, reserve a request, and redact
    the query parameter from logs and persisted receipts.
    """
    if not doi or not contact_email or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", contact_email):
        return None
    try:
        normalized = normalize_doi(doi)
    except ValueError:
        return None
    if any(part in {".", ".."} for part in normalized.split("/")):
        return None
    return f"https://api.unpaywall.org/v2/{quote(normalized, safe='/')}", {"email": contact_email}


OPENALEX_CONTENT_COST_USD = "0.01"  # Per download, separate from free single-work lookup.
