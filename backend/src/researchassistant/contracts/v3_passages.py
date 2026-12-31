"""Immutable passage policy receipts, independent of model transport."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.contracts.v3_common import Digest, Text, V3Model
from researchassistant.contracts.v3_retrieval import RetrievalMode


class PassageQueries(V3Model):
    query_ids: tuple[UUID, ...] = Field(default=(), max_length=24, exclude_if=lambda v: not v)
    conceptual_query_ids: tuple[UUID, ...] = Field(
        default=(), max_length=24, exclude_if=lambda v: not v
    )
    terms: tuple[Text, ...] = Field(default=(), max_length=24)
    measurements: tuple[Text, ...] = Field(default=(), max_length=12)
    comparisons: tuple[Text, ...] = Field(default=(), max_length=12)
    gaps: tuple[Text, ...] = Field(default=(), max_length=15)
    preview: int | None = Field(default=None, ge=0, le=100)


def weighted_score(
    semantic: float | None,
    keyword: float | None,
    gap: float | None,
    cues: float,
    section: float,
) -> float:
    families = ((30, semantic), (25, keyword), (20, gap), (15, cues), (10, section))
    return sum(w * s for w, s in families if s is not None) / sum(
        w for w, s in families if s is not None
    )


class WindowScore(V3Model):
    sentence_ids: tuple[int, ...] = Field(min_length=1)
    keyword: float | None = Field(ge=0, le=1)
    semantic: float | None = Field(ge=0, le=1)
    gap: float | None = Field(ge=0, le=1)
    cues: float = Field(ge=0, le=1)
    section: float = Field(ge=0, le=1)
    score: float = Field(ge=0, le=1)


class PassageReceipt(V3Model):
    policy: Literal["researchassistant-v3-passages-v1", "researchassistant-v3-passages-v2"] = (
        "researchassistant-v3-passages-v1"
    )
    inputs: PassageQueries
    status: RetrievalMode
    band: Literal["low", "normal", "high", "exceptional"]
    slots: int = Field(ge=1, le=12)
    windows: tuple[WindowScore, ...] = Field(min_length=1, max_length=12)
    omissions: tuple[Text, ...]
    request_sha256: Digest
    input_tokens: int = Field(gt=0, le=32000)
    downstream_tokens: int = Field(gt=0, le=60000)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        lower, upper = {
            "low": (1, 2),
            "normal": (3, 5),
            "high": (6, 8),
            "exceptional": (9, 12),
        }[self.band]
        preview = self.inputs.preview
        if (
            not lower <= self.slots <= upper
            or len(self.windows) > self.slots
            or (preview is None and "preview_unknown" not in self.omissions)
            or (preview is None and self.band != "normal")
            or (
                preview is not None
                and not (
                    (preview < 40 and self.band == "low")
                    or (40 <= preview < 70 and self.band == "normal")
                    or (preview >= 70 and self.band == "high")
                    or (preview >= 90 and self.band == "exceptional")
                )
            )
        ):
            raise ValueError("inconsistent passage band")
        for w in self.windows:
            if (
                (w.semantic is None) != (self.status.mode == "keyword")
                or (w.keyword is None) != (self.status.mode == "semantic")
                or (w.gap is None) != (not self.inputs.gaps)
                or w.score != weighted_score(w.semantic, w.keyword, w.gap, w.cues, w.section)
                or tuple(sorted(set(w.sentence_ids))) != w.sentence_ids
            ):
                raise ValueError("inconsistent passage scores")
        return self


class NumberedInput(V3Model):
    exact_claim: Text
    finding_limit: Literal[3, 5, 8]
    # One record per disjoint segment. IDs are absolute in the mapped source.
    untrusted_segments: tuple[Text, ...]
