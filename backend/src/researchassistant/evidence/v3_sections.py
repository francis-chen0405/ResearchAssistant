"""Classify captured structure without changing the immutable capture map."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from typing import Literal, NamedTuple

from researchassistant.contracts.v3_actions import Passage
from researchassistant.contracts.v3_capture import MappedSnapshot

SectionKind = Literal["narrative", "methods", "table", "footnote", "bibliography", "navigation"]

_NUMBER = re.compile(r"^\s{0,8}(?:\d{1,3}(?:\.\d{1,3}){0,5}[.)]?|[ivxlcdm]{1,8}[.)])\s{1,8}", re.I)
_REFERENCES = {"references", "bibliography", "works cited", "literature cited"}
_METHODS = {"methods", "methodology", "materials and methods", "methods and materials"}
_NAVIGATION = {
    "article navigation",
    "related articles",
    "related content",
    "cite this article",
    "citation tools",
    "share this article",
    "article information",
    "download citation",
}
_TOC = {"contents", "table of contents", "article contents"}
_BODY_HEADINGS = {
    "abstract",
    "introduction",
    "background",
    "results",
    "discussion",
    "conclusion",
    "conclusions",
    "appendix",
    "acknowledgments",
    "acknowledgements",
}
_NOTES = {"footnotes", "notes", "endnotes"}
_WIDGET = re.compile(
    r"^(?:download (?:citation|pdf)|export citation|copy citation|cite this article|"
    r"share (?:this article|on (?:facebook|twitter|linkedin))|view (?:article|full text)|"
    r"skip to (?:main content|content)|back to top|sign in|log in)$",
    re.I,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b", re.I)
_CITATION_MARKER = re.compile(
    r"\bdoi\b|https?://|\bvol\.?\s{0,3}\d|\d{1,4}\s{0,3}\(\s{0,3}\d{1,4}\s{0,3}\)|"
    r"\d{1,5}\s{0,3}[-–]\s{0,3}\d{1,5}",
    re.I,
)
_NUMBERED = re.compile(r"^\s{0,8}(?:\[\d{1,4}\]|\d{1,4}\.)\s{1,8}")


class _Unit(NamedTuple):
    start: int
    end: int
    kind: str
    page: int | None
    value: str


def _heading(value: str) -> str:
    return _NUMBER.sub("", value[:256]).casefold().strip(" .:\t\n")


def _citation(value: str) -> bool:
    value = value[:2048]
    return bool(
        (_YEAR.search(value) and (_CITATION_MARKER.search(value) or _NUMBERED.match(value)))
        or re.search(r"\bdoi\s{0,3}:|https?://doi\.org/", value, re.I)
    )


def classify_sections(
    snapshot: MappedSnapshot, spans: tuple[Passage, ...]
) -> tuple[SectionKind, ...]:
    """Classify passages while retaining the exact capture and its references.

    Heading labels need neighboring structural evidence before excluding a region.
    PDF page blocks are inspected line by line; a table or repeated running header
    does not turn the rest of a page into that kind of material.
    """
    text = snapshot.normalized_text
    units: list[_Unit] = []
    repeated: dict[str, set[int]] = defaultdict(set)
    page_edges: set[int] = set()
    for block in snapshot.mapping.blocks:
        value = text[block.start : block.end]
        lines = value.splitlines(keepends=True)
        offset = block.start
        for index, line in enumerate(lines):
            content = line.rstrip("\r\n")
            if content.strip():
                unit = _Unit(
                    offset,
                    offset + len(content),
                    block.kind,
                    block.page,
                    content.strip(),
                )
                units.append(unit)
                if (
                    block.page
                    and (block.kind != "page" or index in (0, len(lines) - 1))
                    and len(unit.value) <= 120
                    and len(unit.value.split()) <= 16
                ):
                    repeated[unit.value.casefold()].add(block.page)
                    page_edges.add(unit.start)
            offset += len(line)
    recurring = {value for value, pages in repeated.items() if len(pages) >= 3}

    table_ranges = []
    for table in snapshot.mapping.tables:
        locations = [s for s in (table.title, *(c.span for c in table.cells), *table.notes) if s]
        if locations:
            table_ranges.append((min(s.start for s in locations), max(s.end for s in locations)))

    links = snapshot.mapping.links
    labels: list[SectionKind] = []
    state: SectionKind = "narrative"
    toc = False
    known = _REFERENCES | _METHODS | _NAVIGATION | _TOC | _BODY_HEADINGS | _NOTES
    for i, unit in enumerate(units):
        heading = _heading(unit.value)
        repeated_header = unit.start in page_edges and unit.value.casefold() in recurring
        is_heading = unit.kind == "heading" or (
            unit.kind in {"paragraph", "page"} and heading in known
        )
        if is_heading and not repeated_header:
            following = []
            for later in units[i + 1 : i + 7]:
                if later.kind == "heading" or (
                    later.kind != "list" and _heading(later.value) in known
                ):
                    break
                following.append(later)
            if heading in _REFERENCES:
                state = (
                    "bibliography"
                    if any(_citation(item.value) for item in following)
                    else "narrative"
                )
                toc = False
            elif heading in _NAVIGATION | _TOC:
                # Require a list, widget, or multiple linked short entries. A
                # title by itself can be the subject of substantive prose.
                linked = sum(
                    1
                    for item in following
                    if len(item.value) <= 160
                    and any(link.start < item.end and link.end > item.start for link in links)
                )
                confirmed = (
                    any(item.kind == "list" or _WIDGET.fullmatch(item.value) for item in following)
                    or linked >= 2
                )
                state = "navigation" if confirmed else "narrative"
                toc = confirmed and heading in _TOC
            elif heading in _METHODS:
                state, toc = "methods", False
            elif heading in _NOTES:
                state, toc = "footnote", False
            else:
                state, toc = "narrative", False
        if unit.kind == "footnote":
            label: SectionKind = "footnote"
        elif unit.kind in {"cell", "caption"}:
            label = "table"
        elif repeated_header or (
            _WIDGET.fullmatch(unit.value) and (unit.kind != "heading" or state == "navigation")
        ):
            label = "navigation"
        elif toc and unit.kind not in {"heading", "list"}:
            toc = False
            state = label = "narrative"
        else:
            label = state
        labels.append(label)

    starts = [unit.start for unit in units]
    result: list[SectionKind] = []
    for span in spans:
        index = bisect_right(starts, span.start) - 1
        # Sentence segmentation normally stops at line ends. If a passage ever
        # crosses one, retain it unless the structural map independently proves
        # the whole span belongs to a table.
        if any(start <= span.start and span.end <= end for start, end in table_ranges):
            result.append("table")
        elif index >= 0 and span.end <= units[index].end:
            result.append(labels[index])
        else:
            result.append("narrative")
    return tuple(result)
