"""Typed local reference screening inputs and outputs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from researchassistant.contracts.v3_common import V3Model

if TYPE_CHECKING:
    from researchassistant.contracts.v3_pursuit import Target

Relation = Literal["cited", "citing", "related"]


class Reference(V3Model):
    identity: str
    marker: str | None = None
    doi: str | None = None
    url: str | None = None
    title: str | None = None
    relation: Relation = "cited"

    def target(self) -> Target:
        from researchassistant.contracts.v3_pursuit import Target

        return Target(doi=self.doi, url=self.url, title=self.title)


class Signals(V3Model):
    relevance: float | None = None
    importance: float | None = None
    gap: float | None = None
    credibility: float | None = None
    novelty: float | None = None


class MappedReference(V3Model):
    reference: Reference
    sentence_id: int
    pointer: str
    context: str
    uncertain: bool
    signals: Signals = Signals()
    attributed: bool = False
