"""Real grids and passive raw/converted web fixtures. No source traffic."""

from __future__ import annotations

import socket
import sys
from io import BytesIO

import httpx
import pytest
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Table, TableStyle

from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_capture import CapturedDocument, CapturePolicy
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.normalization import capture_pdf, locate_exact_quotes
from researchassistant.providers.scraper import ScraperProviderError
from researchassistant.providers.v3_pdf import extract
from researchassistant.providers.v3_web import capture_web

POLICY = CapturePolicy.for_claim("Annual cost per acre")
URL = "https://example.org/report"


def ruled(pages: int = 2) -> bytes:
    buffer = BytesIO()
    canvas = Canvas(buffer)
    for n in range(pages):
        currency = "USD" if n == 0 else "EUR"
        canvas.drawString(60, 760, "Table 1. Annual costs")
        canvas.drawString(60, 735, "Each site reported a change, but no benefit was established.")
        data = [["Site", f"Cost ({currency}/acre/year)"], ["North", "-42"], ["Unknown -99", ""]]
        grid = Table(data, colWidths=[140, 160])
        grid.setStyle(
            TableStyle([("GRID", (0, 0), (-1, -1), 1, "black"), ("SPAN", (0, 2), (1, 2))])
        )
        grid.wrapOn(canvas, 400, 400)
        grid.drawOn(canvas, 60, 640)
        canvas.drawString(60, 610, "Note: 2024 only. Estimates exclude tax.")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def test_two_page_local_headers_and_ambiguous_cells() -> None:
    doc = capture_pdf(ruled(), policy=POLICY)
    assert doc.mapping.table_pages == (1, 2)
    for page, table in enumerate(doc.mapping.tables, 1):
        assert table.page == page and table.title and len(table.notes) == 1
        note = table.notes[0]
        assert "2024 only" in doc.text[note.start : note.end]
        safe = table.numeric_context(2, 2)
        assert safe.currencies == (("USD",) if page == 1 else ("EUR",))
        assert safe.units == ("/acre", "/year") and safe.time_bases == ("year",)
        assert safe.row_label.value == "North" and safe.value.bbox
        span = safe.value.span
        assert span and doc.text[span.start : span.end] == "-42"
        assert doc.mapping.region(span.start, span.end).page == page
        assert table.cells[-2].value == "Unknown -99"
        with pytest.raises(ValueError, match="ambiguous"):
            table.numeric_context(3, 2)
    assert len(doc.mapping.tables) == 2
    with pytest.raises(ValueError):
        locate_exact_quotes(doc.text, ("| North | -42 |",))
    table = doc.mapping.tables[0]
    bad = table.cells[-3].model_copy(update={"value": "42"})
    changed = table.model_copy(update={"cells": (*table.cells[:3], bad, *table.cells[4:])})
    mapping = doc.mapping.model_copy(update={"tables": (changed,)})
    with pytest.raises(ValueError, match="unmapped cell"):
        CapturedDocument.seal(doc.text, mapping)
    with pytest.raises(ValueError, match="digest"):
        CapturedDocument.model_validate(doc.model_copy(update={"mapping": mapping}))


def test_missing_table_dependency_preserves_prose(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    doc = extract(ruled(), POLICY)
    assert "no benefit was established" in doc.text
    assert not doc.mapping.tables and "table_parser_unavailable" in doc.mapping.losses


def test_layout_work_subset_and_partial_table() -> None:
    doc = capture_pdf(ruled(16), policy=CapturePolicy.for_claim("cost", max_pages=3))
    assert doc.mapping.table_pages == doc.mapping.extracted_pages == (1, 8, 16)
    cut = capture_pdf(ruled(1), policy=CapturePolicy.for_claim("cost", max_words=20))
    assert cut.truncated
    with pytest.raises(ValueError):
        cut.mapping.tables[0].numeric_context(2, 2)


def test_passive_html_and_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("passive parser attempted a network connection")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    html = """<head><meta name="author" content="Zoë"><meta property="article:published_time"
    content="2025-02-01"></head><nav>Ignore menu</nav><div class="ad">Spam</div>
    <article><header><h2>Résultats</h2></header><p>See <a href="/report">the
    <b>report</b></a> and <a href="http://127.0.0.1/">local</a>.</p>
    <table><caption>Costs</caption><tr><th>Site</th><th>Value</th></tr><tr><td>Outer
    <table><tr><th>Unit</th><th>Rate</th></tr><tr><td>North</td><td>-3%</td></tr></table>
    </td><td>2</td></tr></table><ul><li>Control group</li></ul>
    <aside id="fn1">No significant effect. <a href="#ref1">↩</a></aside>
    <p>Important limitation — the study was short.""".encode()
    d = capture_web(html, policy=POLICY)
    m = d.mapping
    assert m.author == "Zoë" and m.published == "2025-02-01"
    assert m.source_sha256 == digest(html.decode()) and m.blocks[0].kind == "heading"
    assert {"footnote", "list", "caption"} <= {b.kind for b in m.blocks}
    assert d.truncated and "Ignore menu" not in d.text and "Spam" not in d.text
    assert "No significant effect." in d.text and "study was short" in d.text
    assert [link.destination for link in m.links] == ["/report", "http://127.0.0.1/", "#ref1"]
    assert [d.text[link.start : link.end] for link in m.links] == ["the report", "local", "↩"]
    assert len(m.tables) == 2 and "nested_table" in m.tables[0].issues
    assert m.tables[1].numeric_context(2, 2).value.value == "-3%"
    assert CapturedDocument.model_validate_json(d.model_dump_json()) == d
    md = "## Findings\n\nNo difference [observed](/results).\n\n|Site|Cost|\n|---|---|\n|South|42|"
    converted = capture_web(html, policy=POLICY, markdown=md)
    assert converted.mapping.converted_sha256 == digest(md)
    assert converted.mapping.losses == ("upstream_conversion_original_markup_unknown",)
    assert converted.mapping.links[0].label == "observed" and converted.mapping.tables
    assert converted.mapping.author is None and "No difference" in converted.text
    assert fingerprint(m) != fingerprint(converted.mapping)


def test_web_limits_and_removed_gap() -> None:
    d = capture_web(b"<p>" + b"word " * 100001 + b"</p>", policy=POLICY)
    assert d.truncated and d.word_count == 100000
    d = capture_web(b"<p>first <span hidden>missing</span> last</p>", policy=POLICY)
    with pytest.raises(ValueError, match="boundary"):
        d.mapping.region(0, len(d.text))
    cut = capture_web(
        b"<h2>Scope</h2><p>one two three</p>", policy=CapturePolicy.for_claim("cost", max_words=3)
    )
    assert cut.word_count == 3 and cut.text.endswith("one two") and cut.truncated


def test_unsafe_redirect_and_converted_adapter() -> None:
    calls = []

    def fetch(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
        if request.url.path == "/ra/network-policy":
            return httpx.Response(200, json={"identity": "ra-public-network-v1"})
        if request.url.path == "/v1/fetch":
            return httpx.Response(
                200, json={"status": "ok", "markdown": "## Cost\n\n[No change](/note)"}
            )
        return httpx.Response(
            200, headers={"content-type": "text/html"}, content=b"<script>app()</script>"
        )

    client = httpx.Client(transport=httpx.MockTransport(fetch), base_url="http://127.0.0.1:8000")
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(),
        source_client=client,
        wigolo_client=client,
        host_resolver=lambda _: ("93.184.216.34",),
    )

    def get(url: str) -> None:
        req = adapter.capture_input(ScrapeRequest(url=url, timeout_seconds=8), "Cost")
        result = adapter.capture(req, check_cancelled=lambda: None)
        assert result.mapping.converted_sha256 and result.mapping.links[0].destination == "/note"

    with pytest.raises(ScraperProviderError):
        get("https://example.org/redirect")
    assert len(calls) == 1
    get(URL)
    assert len(calls) == 4


def test_hierarchical_headers_and_ambiguous_repeats() -> None:
    html = (
        b"<table><tr><th>Location</th><th>Annual cost</th></tr>"
        b"<tr><th>Site</th><th>EUR/acre</th></tr>"
        b"<tr><td>West</td><td>34</td></tr></table>"
    )
    doc = capture_web(html, policy=POLICY)
    context = doc.mapping.tables[0].numeric_context(3, 2)
    assert [h.value for h in context.headers] == ["Annual cost", "EUR/acre"]
    repeated = capture_web(html.replace(b"EUR/acre", b"Annual cost"), policy=POLICY)
    with pytest.raises(ValueError, match="ambiguous"):
        repeated.mapping.tables[0].numeric_context(3, 2)
    converted = capture_web(b"<div/>", policy=POLICY, markdown="|Site|Value|\n|---|---|\n|East|42|")
    with pytest.raises(ValueError, match="ambiguous"):
        converted.mapping.tables[0].numeric_context(2, 2)
