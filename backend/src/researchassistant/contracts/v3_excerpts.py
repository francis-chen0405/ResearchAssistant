"""Immutable, discovery-only provider text and parsing receipts."""

import base64
import binascii
import hashlib
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from researchassistant.contracts.v3_common import Digest, V3Model

ExcerptStatus = Literal["ok", "empty", "malformed", "failure"]
Provider = Literal["exa", "brave", "serper", "serper_scholar", "serpsearch", "pubmed", "openalex"]
BoundedText = Annotated[str, Field(min_length=1, max_length=2000)]


class DiscoveryExcerpt(V3Model):
    identity: Annotated[str, Field(min_length=1, max_length=4096)]
    description: BoundedText | None
    abstract: BoundedText | None
    extras: Annotated[tuple[BoundedText, ...], Field(max_length=5)]


class DiscoveryPassage(V3Model):
    """A discovery lead, whose source boundaries cannot be verified here.

    This is not a captured source passage and must never be admitted as evidence.
    Provider responses may already be clipped even when their text ends in punctuation.
    """

    text: BoundedText
    boundary: Literal["unknown"] = "unknown"


class ExcerptReceipt(V3Model):
    provider: Provider
    query: Annotated[str, Field(min_length=1, max_length=16000)]
    lane: Literal["support", "challenge"]
    depth: Annotated[int, Field(ge=1, le=1000)]
    sha256: Digest
    status: ExcerptStatus
    records: Annotated[tuple[DiscoveryExcerpt, ...], Field(max_length=1000)]
    raw_base64: Annotated[str, Field(max_length=13333336)] | None = None
    parser_version: Literal["discovery-excerpts-v1", "discovery-excerpts-v2"] = (
        "discovery-excerpts-v1"
    )

    @model_validator(mode="after")
    def validate_receipt(self) -> Self:
        if len(self.records) > self.depth or (self.status == "ok") != bool(self.records):
            raise ValueError("receipt status and records disagree")
        if self.raw_base64 is not None:
            try:
                raw = base64.b64decode(self.raw_base64, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("invalid raw response encoding") from exc
            if hashlib.sha256(raw).hexdigest() != self.sha256:
                raise ValueError("raw response digest mismatch")
        return self
