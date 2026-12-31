"""Immutable local capture coordinates. Character offsets are Unicode, end exclusive."""

from __future__ import annotations

from typing import Literal, Self
from uuid import UUID, uuid5

from pydantic import ConfigDict, Field, model_validator

from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.v3_common import (
    Digest,
    Text,
    V3Model,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_structure import Link, Span, Table

CAPTURE_VERSION = "researchassistant-v3-capture-v1"
UNUSABLE_CAPTURE_CODES = frozenset(
    {"unusable_browser_check", "unusable_login", "unusable_navigation", "unusable_empty"}
)
FALLBACK_CODES = frozenset(
    {
        "wigolo_connection_failure",
        "wigolo_timeout",
        "malformed_response",
        "extraction_failure",
        "challenge_blocked",
        "authentication_failure",
        "paywalled",
        "unusable_browser_check",
        "unusable_login",
    }
)
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_RESULT_BYTES = 16 * 1024 * 1024


class CapturePolicy(V3Model):
    version: Literal["researchassistant-v3-select-v1"] = "researchassistant-v3-select-v1"
    claim_sha256: Digest
    clue: str = Field(max_length=512)
    max_pages: int = Field(default=150, ge=1, le=150)
    max_words: int = Field(default=100_000, ge=1, le=100_000)

    @classmethod
    def for_claim(cls, claim: str, *, max_pages: int = 150, max_words: int = 100_000) -> Self:
        if not claim.strip():
            raise ValueError("capture requires the exact claim")
        return cls(
            claim_sha256=digest(claim),
            clue=claim[:512],
            max_pages=max_pages,
            max_words=max_words,
        )


class Block(Span):
    """A continuous region. Joins between regions are never evidence."""

    page: int | None = Field(default=None, gt=0)
    section: Text | None = Field(default=None, max_length=256)
    kind: Literal[
        "page",
        "heading",
        "paragraph",
        "list",
        "footnote",
        "cell",
        "caption",
        "author",
        "date",
    ]


class Omission(V3Model):
    first_page: int = Field(gt=0)
    last_page: int = Field(gt=0)
    reason: Literal["page_limit", "no_text", "parse_error", "word_limit", "byte_limit"]
    # For a partial page, the omitted suffix in normalized page-local coordinates.
    start: int | None = Field(default=None, gt=0)
    end: int | None = Field(default=None, gt=0)


class DocumentProvenance(V3Model):
    """Identity and access of one captured version, sealed with the capture map."""

    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    openalex: str | None = None
    urls: tuple[str, ...] = Field(default=(), max_length=100)
    origins: tuple[str, ...] = Field(default=(), max_length=100)
    version: Literal["published", "accepted", "submitted", "unknown"] = "unknown"
    access: Literal["full_text", "abstract_only", "excerpt_only", "unavailable"]
    route: Text


class CaptureMap(V3Model):
    policy: CapturePolicy
    parser: Text
    source_sha256: Digest
    text_sha256: Digest
    total_pages: int = Field(ge=0, le=50_000)
    extracted_pages: tuple[int, ...] = Field(max_length=150)
    prescan_pages: tuple[int, ...] = Field(max_length=2)
    outline_nodes: int = Field(ge=0, le=512)
    sampled: bool
    blocks: tuple[Block, ...] = Field(min_length=1, max_length=20_000)
    omissions: tuple[Omission, ...]
    losses: tuple[Text, ...] = ()
    table_pages: tuple[int, ...] = Field(default=(), max_length=12)
    tables: tuple[Table, ...] = Field(default=(), max_length=64)
    links: tuple[Link, ...] = Field(default=(), max_length=2000)
    author: Text | None = Field(default=None, max_length=512)
    published: Text | None = Field(default=None, max_length=512)
    converted_sha256: Digest | None = None
    document: DocumentProvenance | None = Field(default=None, exclude_if=lambda v: v is None)

    def region(self, start: int, end: int) -> Block:
        from bisect import bisect_right

        index = bisect_right(self.blocks, start, key=lambda b: b.start) - 1
        if index < 0 or not start < end <= self.blocks[index].end:
            raise ValueError("span crosses a capture boundary or omission")
        return self.blocks[index]

    def check(self, text: str, words: int, truncated: bool) -> None:
        if (
            digest(text) != self.text_sha256
            or len(text.encode()) > MAX_TEXT_BYTES
            or words != len(text.split())
            or not 1 <= words <= self.policy.max_words
            or truncated != bool(self.omissions or self.losses)
        ):
            raise ValueError("capture text, bounds or truncation mismatch")
        cursor = 0
        for b in self.blocks:
            if (
                b.start != cursor
                or b.end > len(text)
                or not text[b.start : b.end].strip()
                or (cursor and text[cursor - 2 : cursor] != "\n\n")
            ):
                raise ValueError("invalid capture block offsets")
            cursor = b.end + 2
        if cursor != len(text) + 2:
            raise ValueError("unmapped capture text")
        if self.total_pages:
            if not self.parser.startswith("pypdf/") or self.converted_sha256 is not None:
                raise ValueError("PDF parser identity mismatch")
            self._check_pages()
            if (
                not set(self.table_pages) <= {b.page for b in self.blocks}
                or len(set(self.table_pages)) != len(self.table_pages)
                or any(t.page not in self.table_pages for t in self.tables)
            ):
                raise ValueError("table outside captured pages")
        elif (
            not self.parser.startswith(("html-parser/", "plain/", "markdown-it/"))
            or self.parser.startswith("markdown-it/") != (self.converted_sha256 is not None)
            or self.extracted_pages
            or self.prescan_pages
            or self.table_pages
            or self.omissions
            or self.sampled
            or self.outline_nodes
            or any(b.page or b.kind == "page" for b in self.blocks)
            or any(t.page for t in self.tables)
        ):
            raise ValueError("web capture cannot claim PDF locations")
        for link in self.links:
            self.region(link.start, link.end)
            if text[link.start : link.end] != link.label:
                raise ValueError("unmapped link")
        for table in self.tables:
            for span in (*table.notes, table.title):
                if span and self.region(span.start, span.end).page != table.page:
                    raise ValueError("table label outside captured page")
            for c in table.cells:
                if c.span and (
                    self.region(c.span.start, c.span.end).page != table.page
                    or text[c.span.start : c.span.end] != c.value
                ):
                    raise ValueError("unmapped cell")

    def _check_pages(self) -> None:
        extracted = set(self.extracted_pages)
        pages = {b.page: b for b in self.blocks}
        if (
            not 1 <= len(extracted) == len(self.extracted_pages) <= self.policy.max_pages
            or self.prescan_pages != self.extracted_pages[: len(self.prescan_pages)]
            or any(p > 3 for p in self.prescan_pages)
            or len(extracted) != min(self.total_pages, self.policy.max_pages)
            or any(p < 1 or p > self.total_pages for p in extracted)
            or any(b.page is None or b.kind != "page" for b in self.blocks)
            or list(pages) != sorted(pages)
            or len(pages) != len(self.blocks)
            or not pages.keys() <= extracted
        ):
            raise ValueError("invalid page work or order")
        covered = set(pages)
        last = 0
        for gap in self.omissions:
            if not last < gap.first_page <= gap.last_page <= self.total_pages:
                raise ValueError("overlapping or invalid omission")
            last = gap.last_page
            if gap.start is not None or gap.end is not None:
                block = pages.get(last)
                if (
                    not block
                    or last != gap.first_page
                    or gap.reason not in {"word_limit", "byte_limit"}
                    or gap.start != block.end - block.start
                    or not gap.end
                    or gap.end <= gap.start
                ):
                    raise ValueError("invalid omitted page suffix")
                continue
            for page in range(gap.first_page, last + 1):
                if page in covered or (gap.reason == "page_limit") == (page in extracted):
                    raise ValueError("invalid omitted page")
                covered.add(page)
        if len(covered) != self.total_pages:
            raise ValueError("unaccounted page interval")


class CapturedDocument(V3Model):
    text: Text
    word_count: int = Field(ge=1, le=100_000)
    truncated: bool
    mapping: CaptureMap
    map_sha256: Digest

    @model_validator(mode="after")
    def checked(self) -> Self:
        if fingerprint(self.mapping) != self.map_sha256:
            raise ValueError("capture map digest mismatch")
        self.mapping.check(self.text, self.word_count, self.truncated)
        return self

    @classmethod
    def seal(cls, text: str, mapping: CaptureMap) -> Self:
        return cls(
            text=text,
            word_count=len(text.split()),
            truncated=bool(mapping.omissions or mapping.losses),
            mapping=mapping,
            map_sha256=fingerprint(mapping),
        )


def mapped_id(run_id: UUID, attempt_id: UUID, url: str, map_sha256: str) -> UUID:
    return uuid5(run_id, f"{CAPTURE_VERSION}/{attempt_id}/{digest(url)}/{map_sha256}")


class MappedSnapshot(SourceSnapshot):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    mapping: CaptureMap
    rendered: bool = False
    normalization_version: Literal["researchassistant-v3-capture-v1"] = CAPTURE_VERSION

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.rendered and not self.mapping.converted_sha256:
            raise ValueError("rendered capture lacks conversion provenance")
        if self.snapshot_sha256 != self.mapping.text_sha256 or self.snapshot_id != mapped_id(
            self.run_id,
            self.retrieval_attempt_id,
            self.source_url,
            fingerprint(self.mapping),
        ):
            raise ValueError("snapshot map identity mismatch")
        self.mapping.check(self.normalized_text, self.word_count, self.truncated)
        return self

    def verify_span(self, start: int, end: int, text: str) -> Block:
        block = self.mapping.region(start, end)
        if self.normalized_text[start:end] != text:
            raise ValueError("not verbatim snapshot text")
        return block


class CaptureInput(V3Model):
    policy: CapturePolicy
    url: Text
    timeout_seconds: float = Field(gt=0, le=120)
    provider: Text
    provider_version: Text
    max_pdf_bytes: int = Field(gt=0, le=25 * 1024 * 1024)
    max_html_bytes: int = Field(gt=0, le=10 * 1024 * 1024)
    max_redirects: int = Field(ge=0, le=5)


class CaptureFailure(V3Model):
    """Durable authority for a narrowly eligible alternate acquisition."""

    request: CaptureInput
    code: Text

    @model_validator(mode="after")
    def eligible(self) -> Self:
        if self.code not in FALLBACK_CODES:
            raise ValueError("capture failure does not permit fallback")
        return self

    def firecrawl_input(self) -> CaptureInput:
        return self.request.model_copy(update={"provider": "firecrawl", "provider_version": "v2"})


class UnusableCapture(V3Model):
    """A settled response with no usable content. Never authorizes fallback."""

    request: CaptureInput
    code: Text

    @model_validator(mode="after")
    def checked(self) -> Self:
        if self.code not in UNUSABLE_CAPTURE_CODES:
            raise ValueError("unknown unusable capture reason")
        return self


class CaptureDiagnostic(V3Model):
    """Terminal acquisition detail, never authority for alternate acquisition."""

    request: CaptureInput
    reason: Literal["access_failed", "text_mapping_failed"]
    provider_code: Text


class CaptureReceipt(V3Model):
    request: CaptureInput
    work_key: Text
    snapshot: MappedSnapshot

    @model_validator(mode="after")
    def owned(self) -> Self:
        s = self.snapshot
        if (
            s.retrieval_attempt_id != uuid5(s.run_id, self.work_key)
            or s.mapping.policy != self.request.policy
            or s.original_url != self.request.url
            or s.provider_name != self.request.provider
            or s.provider_version != self.request.provider_version
            or s.media_type_provenance.verified_source_url != s.source_url
            or (s.media_type_provenance.verified_media_type == "application/pdf")
            != bool(s.mapping.total_pages)
        ):
            raise ValueError("capture does not match request")
        return self
