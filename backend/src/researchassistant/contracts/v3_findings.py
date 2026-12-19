"""Wire schemas describe narrow children, but defer validation to each child."""

import json
from typing import Literal

from pydantic import Field, field_validator

from researchassistant.contracts.v3_common import Text, V3Model
from researchassistant.contracts.v3_structure import NumericContext


class Range(V3Model):
    sentence_id: int = Field(gt=0)
    end_id: int = Field(gt=0)


class Pointer(V3Model):
    sentence_id: int = Field(gt=0)
    literal: Text = Field(max_length=512)
    kind: Literal["title", "doi", "link", "footnote"]


class ResultKey(V3Model):
    measurement: Text = Field(max_length=256)
    period: Text = Field(max_length=128)
    scope: Text = Field(max_length=256)
    kind: Literal["observed", "projected", "association", "causal", "mechanism", "other"]


class Proposal(ResultKey):
    proposition: Text = Field(max_length=768)
    primary: Range
    supporting: Range | None
    contextual: Range | None
    material: bool
    pointers: tuple[Pointer, ...] = Field(max_length=8)


def children(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("expected a child array")
    encoded = []
    for child in value:
        try:
            encoded.append(json.dumps(child, allow_nan=False))
        except (ValueError, RecursionError):
            encoded.append("null")
    return tuple(encoded)


class FindingsResponse(V3Model):
    candidates: tuple[str, ...]

    @field_validator("candidates", mode="before", json_schema_input_type=list[Proposal])
    @classmethod
    def isolate(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, tuple):
            return value
        return children(value)


class Location(V3Model):
    end_id: int
    start: int
    end: int
    text: Text
    page: int | None
    section: str | None
    parent_ids: tuple[int, ...]
    before: Text
    after: Text
    tables: tuple[NumericContext, ...]
    table_labels: tuple[tuple[int, int, Text], ...] = ()


class Issue(V3Model):
    index: int
    reason: Text
    sentence_id: int | None = None
