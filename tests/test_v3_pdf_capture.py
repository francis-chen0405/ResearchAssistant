"""Offline synthetic checks for the V3 owned PDF capture boundary."""

from __future__ import annotations

import subprocess
import sys
from io import BytesIO

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen.canvas import Canvas

from researchassistant.contracts.v3_capture import CapturedDocument, CapturePolicy
from researchassistant.providers import normalization
from researchassistant.providers.normalization import NormalizationError, capture_pdf


def _pdf(pages: int, words: int = 8, *, outline: bool = False, blank: int = 0) -> bytes:
    stream = BytesIO()
    canvas = Canvas(stream, pageCompression=1)
    for page in range(1, pages + 1):
        if page != blank:
            text = canvas.beginText(30, 750)
            text.setFont("Helvetica", 6)
            if page == 151:
                text.textLine(f"Page {page} Exact Claim results")
            for start in range(0, words, 20):
                text.textLine(
                    " ".join(f"w{page}x{i}" for i in range(start, min(words, start + 20)))
                )
            canvas.drawText(text)
        else:
            canvas.drawInlineImage(Image.new("RGB", (32, 32), "blue"), 30, 500)
        canvas.showPage()
    canvas.save()
    if not outline:
        return stream.getvalue()
    reader = PdfReader(BytesIO(stream.getvalue()))
    writer = PdfWriter()
    writer.append(reader)
    writer.add_outline_item("Exact Claim results and comparison", 150)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _capture(payload: bytes, *, pages: int = 150, words: int = 100_000) -> CapturedDocument:
    return capture_pdf(
        payload,
        policy=CapturePolicy.for_claim("Exact Claim", max_pages=pages, max_words=words),
        deadline_seconds=30.0,
    )


@pytest.mark.slow
@pytest.mark.parametrize("pages", [149, 150, 151, 220])
def test_page_selection_is_bounded_and_keeps_original_numbers(pages: int) -> None:
    doc = _capture(_pdf(pages, outline=pages >= 151))
    mapping = doc.mapping
    assert mapping.total_pages == pages
    assert len(mapping.extracted_pages) <= 150
    assert len(set(mapping.extracted_pages)) == len(mapping.extracted_pages)
    assert all(1 <= page <= pages for page in mapping.extracted_pages)
    assert all(0 <= block.start < block.end <= len(doc.text) for block in mapping.blocks)
    assert all(block.page in mapping.extracted_pages for block in mapping.blocks)
    if pages >= 151:
        assert 151 in mapping.extracted_pages
        assert "Exact Claim results" in doc.text
        assert any(item.reason == "page_limit" for item in mapping.omissions)
    else:
        assert len(mapping.extracted_pages) == pages


@pytest.mark.slow
def test_unstructured_fallback_samples_opening_and_closing() -> None:
    doc = _capture(_pdf(190), pages=12)
    assert doc.mapping.sampled
    assert 1 in doc.mapping.extracted_pages
    assert 190 in doc.mapping.extracted_pages
    assert len(doc.mapping.extracted_pages) <= 12
    assert any(1 < page < 190 for page in doc.mapping.extracted_pages)
    assert any(item.reason == "page_limit" for item in doc.mapping.omissions)


@pytest.mark.slow
@pytest.mark.parametrize("words", [500, 800])
def test_large_document_respects_word_ceiling(words: int) -> None:
    doc = _capture(_pdf(150, words))
    assert len(doc.mapping.extracted_pages) <= 150
    assert doc.word_count == min(150 * words, 100_000)
    if words == 500:
        assert "w150x499" in doc.text
    else:
        assert doc.truncated
        assert any(item.reason == "word_limit" for item in doc.mapping.omissions)


def test_mixed_blank_and_extreme_page_preserves_readable_text() -> None:
    doc = _capture(_pdf(3, 4000, blank=2), words=1000)
    assert doc.word_count <= 1000
    assert "w1x0" in doc.text
    assert doc.truncated
    assert any(
        item.reason == "no_text" and item.first_page <= 2 <= item.last_page
        for item in doc.mapping.omissions
    )
    assert any(item.reason == "word_limit" for item in doc.mapping.omissions)


def test_image_only_and_malformed_are_access_limitations() -> None:
    with pytest.raises(NormalizationError):
        _capture(_pdf(1, blank=1))
    with pytest.raises(NormalizationError):
        _capture(b"%PDF-1.7\ninvalid synthetic pdf")


@pytest.mark.slow
def test_timeout_kills_and_reaps_owned_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    original = subprocess.Popen
    processes: list[subprocess.Popen[bytes]] = []

    def spawn(command: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        process = original([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(normalization.subprocess, "Popen", spawn)
    with pytest.raises(NormalizationError):
        capture_pdf(
            _pdf(1),
            policy=CapturePolicy.for_claim("Exact Claim", max_pages=150, max_words=100_000),
            deadline_seconds=1.0,
        )
    assert len(processes) == 1
    assert processes[0].poll() is not None


@pytest.mark.slow
def test_cancellation_reaps_owned_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    original = subprocess.Popen
    processes: list[subprocess.Popen[bytes]] = []

    def spawn(command: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        process = original([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        processes.append(process)
        return process

    def check_cancelled() -> None:
        if processes:
            raise RuntimeError("cancelled by fixture")

    monkeypatch.setattr(normalization.subprocess, "Popen", spawn)
    with pytest.raises(RuntimeError, match="cancelled by fixture"):
        capture_pdf(
            _pdf(1),
            policy=CapturePolicy.for_claim("Exact Claim", max_pages=150, max_words=100_000),
            deadline_seconds=5.0,
            check_cancelled=check_cancelled,
        )
    assert len(processes) == 1
    assert processes[0].poll() is not None


def test_independent_call_counter_and_exact_word_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    from pypdf import PageObject

    from researchassistant.providers.v3_pdf import extract

    calls: list[int] = []
    original = PageObject.extract_text

    def count(page: PageObject) -> str:
        calls.append(page.indirect_reference.idnum)
        return original(page)

    monkeypatch.setattr(PageObject, "extract_text", count)
    doc = extract(_pdf(601, outline=True), CapturePolicy.for_claim("Exact Claim"))
    assert len(calls) == len(set(calls)) == len(doc.mapping.extracted_pages) == 150
    assert 151 in doc.mapping.extracted_pages
    assert doc.mapping.outline_nodes == 1
    payload = _pdf(1, 101)
    exact = extract(payload, CapturePolicy.for_claim("Exact Claim", max_words=101))
    cut = extract(payload, CapturePolicy.for_claim("Exact Claim", max_words=100))
    assert exact.word_count == 101 and not exact.truncated
    assert cut.word_count == 100 and cut.mapping.omissions[0].start == len(cut.text)
    assert cut.mapping.omissions[0].end == len(exact.text)


def test_contents_prescan_is_charged_and_can_change_selection() -> None:
    stream = BytesIO()
    canvas = Canvas(stream)
    for n in range(1, 201):
        if n == 1:
            canvas.drawString(50, 750, "Contents")
            canvas.drawString(50, 700, "Exact Claim results ........... 151")
        else:
            canvas.drawString(50, 750, f"Original page {n}")
        canvas.showPage()
    canvas.save()
    doc = _capture(stream.getvalue(), pages=3)
    assert doc.mapping.prescan_pages == (1,)
    assert len(doc.mapping.extracted_pages) == 3 and 151 in doc.mapping.extracted_pages
    selected = next(b for b in doc.mapping.blocks if b.page == 151)
    assert doc.text[selected.start : selected.end] == "Original page 151"
    assert selected.section == "Exact Claim results"


@pytest.mark.parametrize("cache_clipped", [False, True])
def test_pdf_cache_and_separator_limits(
    monkeypatch: pytest.MonkeyPatch, cache_clipped: bool
) -> None:
    from researchassistant.providers import v3_pdf

    texts = (
        ("alpha beta gamma", "delta epsilon zeta")
        if cache_clipped
        else ("abcdefgh", "oversizedword", "ok")
    )

    class Page:
        def __init__(self, text: str) -> None:
            self.text = text

        def extract_text(self) -> str:
            return self.text

    class Reader:
        is_encrypted = False
        root_object = {"/Pages": {"/Count": len(texts)}}
        pages = [Page(t) for t in texts]

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

    monkeypatch.setattr(v3_pdf.pypdf, "PdfReader", Reader)
    monkeypatch.setattr(v3_pdf, "_outlines", lambda _: ({}, 0, False))
    monkeypatch.setattr(v3_pdf, "add_tables", lambda _p, _t, mapping: mapping)
    monkeypatch.setattr(v3_pdf, "_CACHE_BYTES", 32 if cache_clipped else 100)
    monkeypatch.setattr(v3_pdf, "MAX_TEXT_BYTES", 100 if cache_clipped else 12)
    doc = v3_pdf.extract(b"fixture", CapturePolicy.for_claim("Exact Claim"))
    if cache_clipped:
        (omission,) = doc.mapping.omissions
        assert (omission.first_page, omission.reason) == (2, "byte_limit")
        assert omission.end == len(texts[1]) > omission.start
    else:
        assert doc.text == "abcdefgh\n\nok"
        assert [block.page for block in doc.mapping.blocks] == [1, 3]
        assert doc.mapping.omissions[0].first_page == 2


@pytest.mark.slow
def test_single_oversize_page_and_a_sparse_neighbor() -> None:
    stream = BytesIO()
    canvas = Canvas(stream)
    canvas.drawString(50, 750, "First.")
    canvas.showPage()
    canvas.drawString(50, 750, "word " * 100_001)
    canvas.showPage()
    canvas.save()
    doc = _capture(stream.getvalue())
    assert doc.word_count == 100_000
    assert len(doc.mapping.blocks) == 2
    (omission,) = doc.mapping.omissions
    assert omission.first_page == omission.last_page == 2 and omission.reason == "word_limit"
    assert omission.end - omission.start == 10
