"""Persisted signal availability and normalized, per-input search results."""

from typing import Literal, Self

from pydantic import Field, model_validator

from researchassistant.contracts.v3_common import Digest, V3Model


class RetrievalMode(V3Model):
    policy: Literal["researchassistant-v3-local-v1"] = "researchassistant-v3-local-v1"
    resources: Digest
    mode: Literal["hybrid", "keyword", "semantic"]
    reason: Literal["disabled", "bge_unavailable", "fts_unavailable", "fts_disabled"] | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (
            self.reason
            not in {
                "hybrid": {None},
                "keyword": {"disabled", "bge_unavailable"},
                "semantic": {"fts_disabled", "fts_unavailable"},
            }[self.mode]
        ):
            raise ValueError("inconsistent retrieval mode")
        return self


class Match(V3Model):
    keyword: float | None = Field(ge=0, le=1)
    semantic: float | None = Field(ge=0, le=1)


class Scores(V3Model):
    status: RetrievalMode
    # Document-major. Columns retain first occurrence order of distinct queries.
    queries: tuple[str, ...]
    rows: tuple[tuple[Match, ...], ...]
