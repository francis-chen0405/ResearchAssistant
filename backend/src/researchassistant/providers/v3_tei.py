"""Bounded GROBID TEI capture with explicit table coordinates."""

import re
from hashlib import sha256
from xml.etree import ElementTree as ET

from researchassistant.contracts.discovery_v2 import normalize_doi
from researchassistant.contracts.v3_capture import (
    MAX_RESULT_BYTES,
    MAX_TEXT_BYTES,
    Block,
    CapturedDocument,
    CaptureMap,
    CapturePolicy,
)
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.contracts.v3_structure import Cell, Span, Table


class TEIError(ValueError):
    """Unsafe, contradictory or unreadable TEI."""


def _tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _text(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


def capture_tei(body: bytes, target: Target, policy: CapturePolicy) -> CapturedDocument:
    if (
        not body
        or len(body) > MAX_RESULT_BYTES
        or b"\x00" in body
        or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", body, re.I)
    ):
        raise TEIError("unsafe TEI response")
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError, RecursionError) as exc:
        raise TEIError("invalid TEI XML") from exc
    headers = [n for n in root if _tag(n) == "teiHeader"]
    texts = [n for n in root if _tag(n) == "text"]
    if _tag(root) != "TEI" or len(headers) != 1 or len(texts) != 1:
        raise TEIError("missing or ambiguous TEI document")
    dois = set()
    for desc in (n for n in headers[0].iter() if _tag(n) == "sourceDesc"):
        for node in desc.iter():
            if _tag(node) == "idno" and node.get("type", "").casefold() == "doi":
                try:
                    dois.add(normalize_doi(_text(node)))
                except ValueError as exc:
                    raise TEIError("invalid TEI DOI") from exc
    if len(dois) > 1 or (target.doi and dois and target.doi not in dois):
        raise TEIError("conflicting TEI DOI")
    bodies = [n for n in texts[0] if _tag(n) == "body"]
    if len(bodies) != 1:
        raise TEIError("missing TEI body")

    blocks: list[Block] = []
    chunks: list[str] = []
    tables: list[Table] = []
    losses: list[str] = []
    cursor = byte_count = words = 0

    def append(value: str, kind: str, section: str | None) -> Span | None:
        nonlocal cursor, byte_count, words
        if not value or losses:
            return None
        sep = 2 if chunks else 0
        if (
            len(blocks) >= 20_000
            or byte_count + sep + len(value.encode()) > MAX_TEXT_BYTES
            or words + len(value.split()) > policy.max_words
        ):
            losses.append("text_limit")
            return None
        start = cursor + sep
        cursor = start + len(value)
        byte_count += sep + len(value.encode())
        words += len(value.split())
        chunks.append(value)
        blocks.append(Block(start=start, end=cursor, section=section, kind=kind))
        return Span(start=start, end=cursor)

    def add_table(node: ET.Element, section: str | None) -> None:
        cells = []
        for r, row in enumerate((x for x in node if _tag(x) == "row"), 1):
            for col, cell in enumerate((x for x in row if _tag(x) == "cell"), 1):
                value = _text(cell)
                if len(cells) >= 2048 or len(value) > 4096:
                    raise TEIError("oversized TEI table")
                span = append(value, "cell", section) if value else None
                issues = ("unmapped_span",) if cell.get("rows") or cell.get("cols") else ()
                cells.append(
                    Cell(
                        row=r,
                        column=col,
                        value=value,
                        span=span,
                        header=cell.get("role") == "label",
                        issues=issues,
                    )
                )
        if cells and len(tables) < 64 and not losses:
            tables.append(Table(cells=tuple(cells)))

    def walk(node: ET.Element, section: str | None = None, depth: int = 0) -> None:
        if depth > 128:
            raise TEIError("TEI nesting exceeds limit")
        tag = _tag(node)
        if tag in {"listBibl", "back", "biblStruct"}:
            return
        if tag == "div":
            head = next((c for c in node if _tag(c) == "head"), None)
            if head is not None and (label := _text(head)):
                section = label[:256]
        if tag == "figure" and any(_tag(c) == "table" for c in node):
            title = None
            notes = []
            first_table = len(tables)
            for child in node:
                name = _tag(child)
                if name in {"head", "figDesc"}:
                    span = append(_text(child), "caption", section)
                    title = title or span
                elif name == "note":
                    if span := append(_text(child), "footnote", section):
                        notes.append(span)
                elif name == "table":
                    add_table(child, section)
            if len(tables) == first_table + 1:
                tables[-1] = tables[-1].model_copy(update={"title": title, "notes": tuple(notes)})
            return
        kinds = {
            "head": "heading",
            "p": "paragraph",
            "note": "footnote",
            "figDesc": "caption",
        }
        if tag in kinds:
            append(_text(node), kinds[tag], section)
            return
        if tag == "table":
            add_table(node, section)
            return
        for child in node:
            walk(child, section, depth + 1)

    walk(bodies[0])
    if not any(b.kind == "paragraph" for b in blocks):
        raise TEIError("TEI contains no body paragraphs")
    text = "\n\n".join(chunks)
    mapping = CaptureMap(
        policy=policy,
        parser="plain/openalex-grobid-tei-v1",
        source_sha256=sha256(body).hexdigest(),
        text_sha256=sha256(text.encode()).hexdigest(),
        total_pages=0,
        extracted_pages=(),
        prescan_pages=(),
        outline_nodes=0,
        sampled=False,
        blocks=tuple(blocks),
        omissions=(),
        losses=tuple(losses),
        tables=tuple(tables),
    )
    return CapturedDocument.seal(text, mapping)
