"""Exact source locations and conservative, separate interpretation of observed grids."""

from __future__ import annotations

import re
from typing import Self

from pydantic import Field, model_validator

from researchassistant.contracts.v3_common import Text, V3Model


class Span(V3Model):
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if self.end <= self.start:
            raise ValueError("empty capture span")
        return self


class Link(Span):
    destination: Text = Field(max_length=4096)
    label: Text
    # Always data. Relative paths and fragments remain unresolved.


class Cell(V3Model):
    row: int = Field(ge=1)
    column: int = Field(ge=1)
    rowspan: int = Field(default=1, ge=1)
    colspan: int = Field(default=1, ge=1)
    value: str = Field(max_length=4096)
    span: Span | None
    bbox: tuple[float, float, float, float] | None = None
    header: bool = False
    issues: tuple[Text, ...] = ()


class NumericContext(V3Model):
    value: Cell
    row_label: Cell
    headers: tuple[Cell, ...]
    currencies: tuple[str, ...]
    units: tuple[str, ...]
    time_bases: tuple[str, ...]


class Table(V3Model):
    page: int | None = Field(default=None, gt=0)
    title: Span | None = None
    notes: tuple[Span, ...] = ()
    cells: tuple[Cell, ...] = Field(min_length=1, max_length=2048)
    issues: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def ordered(self) -> Self:
        positions = [(c.row, c.column) for c in self.cells]
        if positions != sorted(set(positions)):
            raise ValueError("invalid table coordinates")
        for cell in self.cells:
            if cell.bbox is not None:
                left, top, right, bottom = cell.bbox
                if not self.page or left >= right or top >= bottom:
                    raise ValueError("invalid PDF cell position")
        return self

    def numeric_context(self, row: int, column: int) -> NumericContext:
        """Only return local, directly located labels. Never borrow across pages."""
        grid = {(c.row, c.column): c for c in self.cells}
        value, label = grid.get((row, column)), grid.get((row, 1))
        headers = tuple(c for c in self.cells if c.header and c.column == column and c.row < row)
        relevant = [c for c in self.cells if c.row == row or (c.header and c.row < row)]
        if (
            self.issues
            or column <= 1
            or not value
            or value.header
            or not label
            or not headers
            or tuple(c.row for c in headers) != tuple(range(1, len(headers) + 1))
            or len({c.value for c in headers}) != len(headers)
            or (self.page and any(not c.bbox for c in relevant))
            or not re.search(r"\d", value.value)
            or not re.search(r"[^\W\d_]", label.value)
            or any(c.issues or c.rowspan != 1 or c.colspan != 1 or not c.span for c in relevant)
            or len({c.column for c in self.cells if c.row == row})
            != len({c.column for c in self.cells if c.row == 1})
            or any(
                sum(x.row == c.row and x.value == c.value for x in self.cells) != 1 for c in headers
            )
            or sum(c.column == 1 and c.value == label.value for c in self.cells) != 1
        ):
            raise ValueError("ambiguous or unmapped numeric association")
        context = " ".join(c.value for c in (*headers, value))
        currencies = tuple(
            dict.fromkeys(re.findall(r"\b(?:USD|EUR|CAD|AUD|GBP|JPY)\b|[$€£¥]", context))
        )
        if len(currencies) > 1:
            raise ValueError("ambiguous currency")
        return NumericContext(
            value=value,
            row_label=label,
            headers=headers,
            currencies=currencies,
            units=tuple(
                re.findall(
                    r"(?:/|\bper\s+)\s*[\w²³-]+|%|\b(?:kg|km|mg|acres?|hectares?|hours?)\b",
                    context,
                    re.I,
                )
            ),
            time_bases=tuple(
                re.findall(
                    r"\b(?:annual(?:ly)?|years?|months?|weekly|daily|days?|(?:19|20)\d{2})\b",
                    context,
                    re.I,
                )
            ),
        )
