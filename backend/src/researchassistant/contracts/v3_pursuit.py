"""Run-local, immutable work aliases and citation decisions."""

from __future__ import annotations

import re
from typing import Literal, Self
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from researchassistant.contracts.discovery_v2 import normalize_doi, safe_location
from researchassistant.contracts.v3_actions import Action, SourceRef
from researchassistant.contracts.v3_common import Digest, Text, V3Model, fingerprint

Relation = Literal["search", "cited", "citing", "related", "original"]
Status = Literal[
    "accepted",
    "alias_conflict",
    "disabled",
    "missing_identity",
    "no_useful_reference",
    "duplicate",
    "depth",
    "quota",
    "budget",
    "provider_failure",
    "interrupted",
    "unresolved",
    "missing_credentials",
    "storage_denied",
    "rate_limited",
    "unavailable",
]


class Target(V3Model):
    url: Text | None = Field(default=None, max_length=4096)
    alternate_urls: tuple[Text, ...] = Field(default=(), max_length=100, exclude_if=lambda v: not v)
    origins: tuple[Text, ...] = Field(default=(), max_length=100, exclude_if=lambda v: not v)
    doi: Text | None = Field(default=None, max_length=512)
    openalex: str | None = Field(default=None, pattern=r"^W[1-9]\d{0,19}$")
    pmid: str | None = Field(default=None, pattern=r"^[1-9]\d{0,11}$")
    pmcid: str | None = Field(default=None, pattern=r"^PMC[1-9]\d{0,11}$")
    semantic_scholar: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    title: Text | None = Field(default=None, max_length=1024)
    first_author: Text | None = Field(default=None, max_length=240)
    year: int | None = Field(default=None, ge=1000, le=9999)

    @field_validator("doi")
    @classmethod
    def normalized(cls, v: str | None) -> str | None:
        if not v:
            return None
        doi = normalize_doi(v)
        if not re.fullmatch(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", doi) or ".." in doi.split("/"):
            raise ValueError("unsupported DOI for citation dispatch")
        return doi

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.alternate_urls:
            if len(set(self.alternate_urls)) != len(self.alternate_urls):
                raise ValueError("duplicate alternate locations")
        if self.url:
            p = urlsplit(safe_location(self.url))
            if (
                p.scheme not in ("http", "https")
                or not p.hostname
                or p.username is not None
                or p.password is not None
                or p.port not in (None, 80, 443)
                or re.search(r"[\s\\\x00-\x1f]", self.url)
            ):
                raise ValueError("unsafe reference URL")
            if p.hostname in ("doi.org", "dx.doi.org"):
                exact = self.normalized(unquote(p.path.lstrip("/")))
                if self.doi and exact != self.doi:
                    raise ValueError("contradictory DOI")
                object.__setattr__(self, "doi", exact)
            for host, name, pattern in (
                ("openalex.org", "openalex", r"/(W\d+)/?"),
                ("pubmed.ncbi.nlm.nih.gov", "pmid", r"/(\d+)/?"),
                ("pmc.ncbi.nlm.nih.gov", "pmcid", r"/articles/(PMC\d+)/?"),
            ):
                if p.hostname == host and (m := re.fullmatch(pattern, p.path)):
                    if getattr(self, name) not in (None, m[1]):
                        raise ValueError("conflicting provider URL")
                    object.__setattr__(self, name, m[1])
        for url in self.alternate_urls:
            alternate = Target(url=url)
            for name in ("doi", "openalex", "pmid", "pmcid"):
                known, found = getattr(self, name), getattr(alternate, name)
                if known and found and known != found:
                    raise ValueError("conflicting alternate identifier")
        return self

    @property
    def aliases(self) -> tuple[str, ...]:
        ids = [
            f"{k}:{getattr(self, k)}"
            for k in ("doi", "openalex", "pmid", "pmcid", "semantic_scholar")
            if getattr(self, k)
        ]
        for url in (self.url, *self.alternate_urls):
            if not url:
                continue
            p = urlsplit(url)
            ids.append(
                "url:"
                + p._replace(netloc=p.netloc.lower(), fragment="", path=p.path or "/").geturl()
            )
        return tuple(dict.fromkeys(ids))

    @property
    def location(self) -> str | None:
        if self.url:
            return self.url
        if self.doi:
            return "https://doi.org/" + quote(self.doi, safe="/")
        if self.pmid:
            return f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"
        if self.pmcid:
            return f"https://pmc.ncbi.nlm.nih.gov/articles/{self.pmcid}/"
        return None


class Lead(V3Model):
    parent: SourceRef
    target: Target
    relation: Relation
    context: str = Field(default="", max_length=4096)
    sentence_id: int | None = Field(default=None, gt=0)
    pointer: str | None = Field(default=None, max_length=4096)
    uncertain: bool = False
    lookup_id: Digest | None = None
    score: float | None = Field(default=None, ge=0, le=1)

    @property
    def key(self) -> str:
        return fingerprint(self)


class Pursuit(Lead):
    policy: Literal["v3-pursuit-1", "v3-pursuit-2"] = "v3-pursuit-1"
    reason: Literal["alias_conflict"] | None = Field(default=None, exclude_if=lambda v: v is None)
    status: Status
    depth: int = Field(ge=0, le=3)
    work_id: Text
    action: Action | None = None
    debit: bool = False
    grant: UUID | None = None

    @property
    def lead(self) -> Lead:
        return Lead.model_validate(self.model_dump(include=set(Lead.model_fields)))
