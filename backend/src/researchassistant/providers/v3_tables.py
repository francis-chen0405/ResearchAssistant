"""Optional worker-only grid interpretation, limited to retained candidate pages."""

from __future__ import annotations

import re
from io import BytesIO
from typing import TYPE_CHECKING

from researchassistant.contracts.v3_capture import Block, CaptureMap
from researchassistant.contracts.v3_structure import Cell, Span, Table

if TYPE_CHECKING:
    from pdfplumber.table import Table as Grid

_TITLE = re.compile(r"(?im)^table\s+[^\n]{1,240}$")
_NOTE = re.compile(r"(?im)^(?:notes?\b|source:|\*)[^\n]{1,512}$")
_NUMBER = re.compile(r"(?m)^[-+($€£\d][\d,%. )-]*$")


def _unique(page: str, value: str, offset: int) -> Span | None:
    # Require an entire cell line; a digit embedded in -42 or 420 is not 42.
    token = "\n" + value + "\n"
    lines = "\n" + page + "\n"
    start = lines.find(token)
    if not value or start < 0 or lines.find(token, start + 1) >= 0:
        return None
    return Span(start=offset + start, end=offset + start + len(value))


def _grid(grid: Grid, block: Block, value: str) -> Table:
    if len(grid.cells) > 512:
        raise ValueError("oversize grid")
    rows = grid.extract()
    positions = grid.rows
    cells: list[Cell] = []
    for i, row in enumerate(rows):
        for j, raw in enumerate(row):
            box = positions[i].cells[j]
            literal = raw or ""
            span = _unique(value, literal, block.start)
            issues = []
            if not box or raw is None:
                issues.append("merged_or_missing")
            if not span:
                issues.append("no_unique_span")
            cells.append(
                Cell(
                    row=i + 1,
                    column=j + 1,
                    value=literal,
                    span=span,
                    bbox=tuple(map(float, box)) if box else None,
                    header=i == 0,
                    issues=tuple(issues),
                )
            )
    titles = list(_TITLE.finditer(value))
    notes = tuple(
        Span(start=block.start + m.start(), end=block.start + m.end())
        for m in _NOTE.finditer(value)
    )
    title = (
        Span(start=block.start + titles[0].start(), end=block.start + titles[0].end())
        if len(titles) == 1
        else None
    )
    # An arbitrary first row is not proof of a header. Require an explicit
    # measurement label, and never continue an association across a page break.
    problems = []
    if (
        not title
        or len(rows) < 2
        or not all(
            re.search(
                r"(?i)\b(?:cost|amount|total|price|rate|change|usd|eur|value|count|mean)\b|%",
                field or "",
            )
            for field in rows[0][1:]
        )
    ):
        problems.append("uncertain_header")
    if len(notes) > 16:
        problems.append("incomplete_notes")
    if any(row == rows[0] for row in rows[1:]):
        problems.append("repeated_header")
    return Table(
        page=block.page, title=title, notes=notes[:16], cells=tuple(cells), issues=tuple(problems)
    )


def add_tables(payload: bytes, text: str, mapping: CaptureMap) -> CaptureMap:
    candidates = {}
    for b in mapping.blocks:
        value = text[b.start : b.end]
        if _TITLE.search(value) or len(_NUMBER.findall(value)) >= 2:
            candidates[b.page] = b
    if not candidates:
        return mapping
    losses = list(mapping.losses)
    if len(candidates) > 12:
        losses.append("table_page_limit")
    selected = list(candidates)[:12]
    tables: list[Table] = []
    attempted: list[int] = []
    parser = mapping.parser
    try:
        import pdfminer
        import pdfplumber

        parser += f"+pdfplumber/{pdfplumber.__version__}+pdfminer/{pdfminer.__version__}"
        # pdfminer enumerates page references, but creates layouts only for
        # these previously extracted pages. No second text extraction pass.
        with pdfplumber.open(BytesIO(payload), pages=selected) as pdf:
            for page in pdf.pages:
                number = page.page_number
                attempted.append(number)
                b = candidates[number]
                try:
                    if len(page.chars) > 24_000 or len(page.edges) > 1500:
                        losses.append(f"table_complexity:{number}")
                        continue
                    grids = page.find_tables()
                    if not grids:
                        losses.append(f"uncertain_grid:{number}")
                    if len(grids) > 4:
                        losses.append(f"grid_limit:{number}")
                    for found in grids[:4]:
                        grid = _grid(found, b, text[b.start : b.end])
                        issues = list(grid.issues)
                        if len(grids) > 1:
                            issues.append("ambiguous_title_or_notes")
                            grid = grid.model_copy(update=dict(title=None, notes=()))
                        if any(g.first_page == number and g.start for g in mapping.omissions):
                            issues.append("partial_page")
                        tables.append(grid.model_copy(update={"issues": tuple(issues)}))
                except Exception:
                    losses.append(f"table_parse_error:{number}")
                finally:
                    page.close()
    except Exception:
        losses.append("table_parser_unavailable")
    return mapping.model_copy(
        update=dict(
            parser=parser, table_pages=tuple(attempted), tables=tuple(tables), losses=tuple(losses)
        )
    )
