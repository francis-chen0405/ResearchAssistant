"""Opt-in citation methods, canonical wire requests and deterministic replay."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_lookup import (
    CitationReceipt,
    CitationTransportFailure,
    Lookup,
    LookupIntent,
    Method,
    ParsedLookup,
    Provider,
    Response,
)
from researchassistant.contracts.v3_pursuit import Status, Target
from researchassistant.contracts.v3_settings import V3Settings
from researchassistant.providers.v3_budget import ServiceBound, Work


@dataclass(frozen=True)
class Capability:
    provider: Provider
    relations: tuple[Method, ...]
    credential: str | None
    interval: float
    ceiling: Decimal
    requirement: str
    available: bool = True


CAPABILITIES = (
    Capability(
        "crossref",
        ("exact",),
        None,
        1.0,
        Decimal(0),
        "Exact DOI or complete bibliography. Public metadata only.",
    ),
    Capability(
        "openalex",
        ("exact", "cited", "citing", "related"),
        "OPENALEX_API_KEY",
        0.1,
        Decimal("0.001"),
        "Requires a saved OpenAlex key and a shared request allowance.",
    ),
    Capability(
        "pubmed",
        ("cited", "citing"),
        None,
        0.4,
        Decimal(0),
        "PMID or PMCID links only. The PubMed key is optional.",
    ),
    Capability(
        "opencitations",
        ("cited", "citing"),
        None,
        0.4,
        Decimal(0),
        "Public identifier links only. No token required.",
    ),
    Capability(
        "semantic_scholar",
        ("cited", "citing", "related"),
        None,
        1.0,
        Decimal(0),
        "API license and replay retention have not been cleared.",
        False,
    ),
)
METHODS = {c.provider: c for c in CAPABILITIES}


def storage_allowed(settings: V3Settings, provider: Provider) -> bool:
    return any(
        s.name in {f"citation.{provider}.storage", f"citation.{provider}.normalized_v1"}
        and s.value is True
        for s in settings.ranking
    )


def choose_method(
    settings: V3Settings,
    seed: Target,
    relation: Method,
    credentials: Mapping[str, str],
    *,
    exclude: tuple[Provider, ...] = (),
) -> Lookup | Status:
    from researchassistant.providers.v3_citation_adapters import endpoint

    permissions = settings.expansion_permissions
    if not permissions.citation_enabled or not permissions.citation_providers:
        return "disabled"
    reason: Status = "missing_identity"
    native = {
        "openalex": seed.openalex,
        "pubmed": seed.pmid or seed.pmcid,
        "semantic_scholar": seed.semantic_scholar,
    }
    order = dict(
        (x.name, x.value)
        for x in settings.ranking
        if x.name.startswith("citation.priority.") and type(x.value) is int
    )
    ordered = sorted(
        CAPABILITIES,
        key=lambda c: (
            order.get("citation.priority." + c.provider, 100),
            not bool(native.get(c.provider)),
            c.ceiling,
        ),
    )
    for c in ordered:
        if (
            c.provider in exclude
            or c.provider not in permissions.citation_providers
            or relation not in c.relations
        ):
            continue
        if not c.available:
            reason = "unavailable"
            continue
        q = Lookup(provider=c.provider, relation=relation, seed=seed)
        try:
            endpoint(q)
        except ValueError:
            continue
        if not storage_allowed(settings, c.provider):
            reason = "storage_denied"
            continue
        if c.credential and not credentials.get(c.credential, "").strip():
            reason = "missing_credentials"
            continue
        return q
    return reason


def request_hash(q: Lookup) -> str:
    from researchassistant.providers.v3_citation_adapters import endpoint

    url, params = endpoint(q)
    return digest(
        json.dumps([q.version, q.provider, url, params], sort_keys=True, separators=(",", ":"))
    )


def lookup_work(intent: LookupIntent) -> Work:
    q = intent.lookup
    c = METHODS[q.provider]
    if not c.available or request_hash(q) != intent.request_sha256:
        raise ValueError("unavailable or altered citation request")
    return Work(
        stage="citation",
        owner=intent.owner,
        round_number=intent.round_number,
        bound=ServiceBound(
            provider=q.provider,
            request_sha256=intent.request_sha256,
            max_cost_usd=c.ceiling,
            basis="configured_upper_bound" if c.ceiling else "documented_free",
        ),
    )


def receipt(intent: LookupIntent, value: str) -> ParsedLookup:
    if '"v3-citation-transport-failure-1"' in value:
        failure = CitationTransportFailure.model_validate_json(value)
        if (
            failure.provider != intent.lookup.provider
            or failure.request_sha256 != intent.request_sha256
            or intent.request_sha256 != request_hash(intent.lookup)
            or METHODS[failure.provider].ceiling != 0
        ):
            raise ValueError("altered citation transport failure")
        return ParsedLookup(
            intent=intent,
            response_sha256=fingerprint(failure),
            targets=(),
            status="provider_failure",
        )
    if '"v3-citation-receipt-1"' in value:
        saved = CitationReceipt.model_validate_json(value)
        if (
            saved.provider != intent.lookup.provider
            or saved.request_sha256 != intent.request_sha256
            or intent.request_sha256 != request_hash(intent.lookup)
            or (saved.provider != "openalex" and saved.credits is not None)
            or (saved.code != 200 and saved.targets)
            or (saved.code == 429 and saved.status != "rate_limited")
            or (saved.code != 200 and saved.code != 429 and saved.status != "provider_failure")
            or (
                saved.code == 200
                and saved.status
                not in {
                    "accepted",
                    "unresolved",
                    "no_useful_reference",
                    "provider_failure",
                }
            )
            or (bool(saved.targets) != (saved.status == "accepted"))
        ):
            raise ValueError("altered normalized citation receipt")
        return ParsedLookup(
            intent=intent,
            response_sha256=saved.response_sha256,
            targets=saved.targets,
            status=saved.status,
        )
    from researchassistant.providers.v3_citation_adapters import parse

    response = Response.model_validate_json(value)
    body = base64.b64decode(response.body, validate=True)
    if (
        response.provider != intent.lookup.provider
        or response.request_sha256 != request_hash(intent.lookup)
        or intent.request_sha256 != response.request_sha256
        or hashlib.sha256(body).hexdigest() != response.sha256
    ):
        raise ValueError("altered citation response")
    targets = ()
    status: Status = "rate_limited" if response.code == 429 else "provider_failure"
    if response.code == 200:
        try:
            targets = parse(intent.lookup, body)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            RecursionError,
        ):
            pass
        else:
            status = (
                "accepted"
                if targets
                else "unresolved"
                if intent.lookup.relation == "exact"
                else "no_useful_reference"
            )
    return ParsedLookup(
        intent=intent,
        response_sha256=fingerprint(response),
        targets=targets,
        status=status,
    )


def normalize_response(intent: LookupIntent, response: Response) -> CitationReceipt:
    """Parse in memory and discard the provider body before physical settlement."""
    parsed = receipt(intent, response.model_dump_json())
    return CitationReceipt(
        request_sha256=response.request_sha256,
        provider=response.provider,
        credits=response.credits,
        code=response.code,
        response_sha256=parsed.response_sha256,
        targets=parsed.targets,
        status=parsed.status,
    )
