"""Provider-neutral injectable HTTP clients for offline adapter tests."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import httpx
from pydantic import ConfigDict

from researchassistant.contracts.models import StrictModel


class ProviderClients(StrictModel):
    """Optional injected clients used by offline mocked integration tests."""

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    search: httpx.Client | None = None
    openalex_search: httpx.Client | None = None
    serpsearch: httpx.Client | None = None
    arxiv_search: httpx.Client | None = None
    pubmed_search: httpx.Client | None = None
    brave_search: httpx.Client | None = None
    serper_search: httpx.Client | None = None
    serper_scholar_search: httpx.Client | None = None
    crossref: httpx.Client | None = None
    source: httpx.Client | None = None
    acquisition: httpx.Client | None = None
    fallback_acquisition: httpx.Client | None = None
    llm: httpx.Client | None = None
    mimo_v25_llm: httpx.Client | None = None
    mimo_v25_pro_llm: httpx.Client | None = None
    luna_llm: httpx.Client | None = None
    health_verified: bool = False
    host_resolver: Callable[[str], Sequence[str]] | None = None
