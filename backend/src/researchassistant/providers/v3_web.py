"""Bounded, passive normalization of preflight HTML and upstream converted text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser

import markdown_it

from researchassistant.contracts.v3_capture import (
    MAX_RESULT_BYTES,
    MAX_TEXT_BYTES,
    Block,
    CapturedDocument,
    CaptureMap,
    CapturePolicy,
)
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_structure import Cell, Link, Span, Table
from researchassistant.providers.normalization import NormalizationError, decode_text

_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = set("head script style template nav noscript svg form iframe".split())
_BLOCKS = set(
    (
        "article aside blockquote div section main li p pre table caption td th tr "
        "h1 h2 h3 h4 h5 h6 header footer ol ul br hr figure figcaption dt dd"
    ).split()
)
_NOISE = re.compile(
    r"(?:^|[\s_-])(?:ads?|advertisement|navbar|cookie-banner|social-share|site-footer|site-header|breadcrumbs?)(?:$|[\s_-])",
    re.I,
)


@dataclass
class _Grid:
    cells: list[Cell] = field(default_factory=list)
    issues: set[str] = field(default_factory=set)
    title: Span | None = None
    row: int = 0
    column: int = 0


@dataclass
class _Frame:
    tag: str
    kind: str
    hidden: bool
    href: str | None = None
    grid: _Grid | None = None
    row: int = 0
    column: int = 0
    rowspan: int = 1
    colspan: int = 1


def _extent(raw: str) -> int | None:
    if raw.isascii() and raw.isdigit() and len(raw) < 5 and int(raw) > 0:
        return int(raw)
    return None


class _Web(HTMLParser):
    def __init__(self, policy: CapturePolicy) -> None:
        super().__init__(convert_charrefs=True)
        self.frames: list[_Frame] = []
        self.parts: list[tuple[str, str | None]] = []
        self.blocks: list[Block] = []
        self.links: list[Link] = []
        self.values: list[str] = []
        self.grids: list[_Grid] = []
        self.losses: set[str] = set()
        self.author: str | None = None
        self.published: str | None = None
        self.section: str | None = None
        self.cursor = 0
        self.words = policy.max_words
        self.space = MAX_TEXT_BYTES
        self.stopped = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.stopped:
            return
        if len(self.frames) >= 128:
            self.stop("nesting_limit")
            return
        props = {k: v or "" for k, v in attrs}
        if tag == "meta":
            key = (props.get("name") or props.get("property") or "").lower()
            val = props.get("content", "").strip()[:512] or None
            if key in {"author", "article:author"}:
                self.author = val
            if key in {"date", "article:published_time", "datepublished"}:
                self.published = val
        if tag in {"td", "th", "tr", "li", "p"}:
            for f in reversed(self.frames):
                if f.tag in {"table", "ul", "ol"}:
                    break
                if f.tag == tag or (tag in {"td", "th"} and f.tag in {"td", "th"}):
                    self.losses.add("implicit_close")
                    self.handle_endtag(f.tag)
                    break
        parent = self.frames[-1] if self.frames else None
        hidden = bool(
            (parent and parent.hidden)
            or tag in _HIDDEN
            or "hidden" in props
            or props.get("aria-hidden", "").lower() == "true"
            or props.get("role") == "navigation"
            or _NOISE.search(props.get("id", "") + " " + props.get("class", ""))
            or re.search(
                r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b",
                props.get("style", ""),
                re.I,
            )
        )
        if hidden and not (parent and parent.hidden) and tag not in _HIDDEN:
            self.losses.add("filtered_region")
        if tag in _BLOCKS or hidden:
            self.flush()
        if tag in _VOID:
            if tag == "img" and not hidden:
                self.flush()
                self.losses.add("image_unread")
            return
        frame = _Frame(tag, parent.kind if parent else "paragraph", hidden)
        if tag in {"time", "a", "span"} and (
            props.get("rel") == "author" or props.get("itemprop") == "author" or tag == "time"
        ):
            self.flush()
        if not hidden:
            frame.href = (
                props.get("href", "").strip() if tag == "a" else (parent.href if parent else None)
            )
            frame.grid = parent.grid if parent else None
            marker = (
                props.get("role", "") + " " + props.get("class", "") + " " + props.get("id", "")
            ).lower()
            if re.fullmatch(r"h[1-6]", tag):
                frame.kind = "heading"
            elif tag == "li":
                frame.kind = "list"
            elif tag in {"caption", "figcaption"}:
                frame.kind = "caption"
            if "footnote" in marker or re.search(r"\bfn[-_]?\d+", marker):
                frame.kind = "footnote"
            if props.get("rel") == "author" or props.get("itemprop") == "author":
                frame.kind = "author"
            if tag == "time":
                frame.kind = "date"
                if props.get("datetime"):
                    self.published = self.published or props["datetime"][:512]
            if tag == "table":
                if len(self.grids) >= 64:
                    self.stop("table_limit")
                    return
                if frame.grid:
                    frame.grid.issues.add("nested_table")
                frame.grid = _Grid()
                self.grids.append(frame.grid)
            if tag == "tr" and frame.grid:
                frame.grid.row += 1
                frame.grid.column = 0
            if tag in {"td", "th"} and frame.grid:
                grid = frame.grid
                frame.kind = "cell"
                colspan = _extent(props.get("colspan", "1"))
                rowspan = _extent(props.get("rowspan", "1"))
                if not colspan or not rowspan:
                    grid.issues.add("unknown_extent")
                frame.colspan = colspan or 1
                frame.rowspan = rowspan or 1
                if max(frame.colspan, frame.rowspan) > 1:
                    grid.issues.add("merged")
                frame.row = max(1, grid.row)
                frame.column = grid.column + 1
                grid.column += frame.colspan
        self.frames.append(frame)

    def handle_endtag(self, tag: str) -> None:
        if self.stopped:
            return
        for i in range(len(self.frames) - 1, -1, -1):
            if self.frames[i].tag == tag:
                if i != len(self.frames) - 1:
                    self.losses.add("implicit_close")
                if (
                    tag in _BLOCKS
                    or self.frames[i].hidden
                    or i != len(self.frames) - 1
                    or self.frames[i].kind in {"author", "date"}
                ):
                    self.flush()
                del self.frames[i:]
                return

    def handle_data(self, data: str) -> None:
        if self.stopped or (self.frames and self.frames[-1].hidden):
            return
        if len(self.parts) >= 8192:
            self.stop("inline_limit")
            return
        self.parts.append((data, self.frames[-1].href if self.frames else None))

    def stop(self, reason: str) -> None:
        self.stopped = True
        self.losses.add(f"{reason}@{self.cursor}")
        for f in self.frames:
            if f.grid:
                f.grid.issues.add("incomplete_table")

    def flush(self) -> None:
        if not self.parts or self.stopped:
            return
        chunks: list[str] = []
        anchors: list[tuple[int, int, str]] = []
        cursor = 0
        # Stop accumulating at the first excess word, including in a single
        # adversarial paragraph. The final pass below enforces UTF-8 bytes.
        word_count = 0
        # Inline markup changes neither reading order nor word boundaries.
        space = False
        for raw, href in self.parts:
            for token in re.finditer(r"\S+|\s+", unicodedata.normalize("NFC", raw)):
                if token[0].isspace():
                    space = bool(cursor)
                    continue
                if space or not cursor:
                    word_count += 1
                    if word_count > self.words:
                        self.stop("word_limit")
                        break
                if space:
                    chunks.append(" ")
                    space = False
                    cursor += 1
                begin = cursor
                chunks.append(token[0])
                cursor += len(token[0])
                if href:
                    if anchors and anchors[-1][2] == href and anchors[-1][1] >= begin - 1:
                        begin = anchors.pop()[0]
                    anchors.append((begin, cursor, href))
            if self.stopped:
                break
        self.parts.clear()
        value = "".join(chunks)
        if not value:
            return
        if len(self.blocks) >= 20_000:
            self.stop("block_limit")
            return
        end = 0
        if self.blocks:
            self.space -= 2
        for word in re.finditer(r"\S+", value):
            size = len(value[end : word.end()].encode())
            if not self.words or size > self.space:
                self.stop("word_limit" if not self.words else "byte_limit")
                break
            self.words -= 1
            self.space -= size
            end = word.end()
        if not end:
            return
        value = value[:end]
        kind = self.frames[-1].kind if self.frames else "paragraph"
        if kind == "heading":
            self.section = value[:256]
        if kind == "author":
            self.author = self.author or value[:512]
        if kind == "date":
            self.published = self.published or value[:512]
        block = Block(start=self.cursor, end=self.cursor + end, kind=kind, section=self.section)
        self.values.append(value)
        self.blocks.append(block)
        for a, b, href in anchors:
            if b > end or len(href) > 4096 or len(self.links) >= 2000:
                self.losses.add("incomplete_links")
                continue
            self.links.append(
                Link(start=self.cursor + a, end=self.cursor + b, label=value[a:b], destination=href)
            )
        self.cursor = block.end + 2
        for f in reversed(self.frames):
            if f.tag == "table":
                break
            if f.grid and f.tag in {"caption", "th", "td"}:
                grid = f.grid
                span = Span(start=block.start, end=block.end)
                if f.tag == "caption":
                    grid.title = span
                elif (
                    not grid.row
                    or len(value) > 4096
                    or len(grid.cells) >= 2048
                    or (
                        grid.cells
                        and (grid.cells[-1].row, grid.cells[-1].column) >= (f.row, f.column)
                    )
                ):
                    grid.issues.add("incomplete_cell")
                else:
                    grid.cells.append(
                        Cell(
                            value=value,
                            span=span,
                            row=f.row,
                            column=f.column,
                            header=f.tag == "th",
                            rowspan=f.rowspan,
                            colspan=f.colspan,
                        )
                    )
                break


def capture_web(
    payload: bytes,
    *,
    policy: CapturePolicy,
    declared_charset: str | None = None,
    markdown: str | None = None,
    plain: bool = False,
) -> CapturedDocument:
    if len(payload) > 10 * 1024 * 1024 or (markdown and len(markdown.encode()) > 10 * 1024 * 1024):
        raise NormalizationError("too_large", "web input exceeds bounds")
    reader = _Web(policy)
    parser = "html-parser/1"
    if markdown is not None:
        reader.losses.add("upstream_conversion_original_markup_unknown")
        parser = f"markdown-it/{markdown_it.__version__}/1"
        html = (
            markdown_it.MarkdownIt("commonmark", {"html": False}).enable("table").render(markdown)
        )
        reader.feed(html)
    elif plain:
        parser = "plain/1"
        for line in decode_text(payload, declared_charset).splitlines():
            reader.handle_data(line)
            reader.flush()
    else:
        reader.feed(decode_text(payload, declared_charset))
    reader.close()
    reader.flush()
    if reader.frames and not reader.stopped:
        reader.stop("unclosed_markup")
    if not reader.values:
        raise NormalizationError("empty_content", "no readable source text")
    text = "\n\n".join(reader.values)
    if markdown is not None:
        for grid in reader.grids:
            grid.issues.add("original_headers_unknown")
    tables = tuple(
        Table(cells=tuple(g.cells), title=g.title, issues=tuple(sorted(g.issues)))
        for g in reader.grids
        if g.cells
    )
    mapping = CaptureMap(
        policy=policy,
        parser=parser,
        source_sha256=sha256(payload).hexdigest(),
        converted_sha256=digest(markdown) if markdown is not None else None,
        text_sha256=digest(text),
        total_pages=0,
        extracted_pages=(),
        prescan_pages=(),
        outline_nodes=0,
        sampled=False,
        blocks=tuple(reader.blocks),
        omissions=(),
        losses=tuple(sorted(reader.losses)),
        links=tuple(reader.links),
        tables=tables,
        author=reader.author,
        published=reader.published,
    )
    doc = CapturedDocument.seal(text, mapping)
    if len(doc.model_dump_json().encode()) > MAX_RESULT_BYTES:
        raise NormalizationError("too_large", "web output exceeds bounds")
    return doc
