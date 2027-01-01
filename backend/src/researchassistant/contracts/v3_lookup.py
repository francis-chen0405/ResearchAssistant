"""Citation service inputs contain public identifiers only, never a research prompt."""

from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field

from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import Digest, Round, V3Model, fingerprint
from researchassistant.contracts.v3_pursuit import Status, Target

Provider = Literal["crossref", "openalex", "semantic_scholar", "opencitations", "pubmed"]
Method = Literal["exact", "cited", "citing", "related"]


class Lookup(V3Model):
    version: Literal["v3-citation-1"] = "v3-citation-1"
    provider: Provider
    relation: Method
    seed: Target


class LookupIntent(V3Model):
    parent: SourceRef
    round_number: Round
    lookup: Lookup
    via: Digest | None = None
    request_sha256: Digest

    @property
    def owner(self) -> UUID:
        return uuid5(self.parent.run.run_id, self.request_sha256)


class Response(V3Model):
    request_sha256: Digest
    provider: Provider
    credits: int | None = Field(default=None, ge=0, le=10)
    code: int = Field(ge=100, le=599)
    body: str = Field(max_length=360000)
    sha256: Digest


class CitationReceipt(V3Model):
    """Bounded, normalized physical result. Provider response bodies are never saved."""

    version: Literal["v3-citation-receipt-1"] = "v3-citation-receipt-1"
    request_sha256: Digest
    provider: Provider
    credits: int | None = Field(default=None, ge=0, le=10)
    code: int = Field(ge=100, le=599)
    response_sha256: Digest
    targets: tuple[Target, ...] = Field(max_length=50)
    status: Status


class CitationTransportFailure(V3Model):
    """A free request failed without receiving a provider response."""

    version: Literal["v3-citation-transport-failure-1"] = "v3-citation-transport-failure-1"
    request_sha256: Digest
    provider: Provider


class ParsedLookup(V3Model):
    parser: Literal["v3-citation-parser-1"] = "v3-citation-parser-1"
    intent: LookupIntent
    response_sha256: Digest
    targets: tuple[Target, ...] = Field(max_length=50)
    status: Status

    @property
    def key(self) -> str:
        return fingerprint(self)


class LookupSkip(V3Model):
    target: Target | None = Field(default=None, exclude_if=lambda v: v is None)
    parent: SourceRef
    relation: Method
    provider: Provider | None = None
    status: Status
