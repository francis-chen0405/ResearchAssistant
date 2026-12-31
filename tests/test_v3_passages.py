"""Passage ranking against real, locally captured mapped documents."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from researchassistant.common.retrieval import LocalSearch, retrieval_settings
from researchassistant.contracts.v3_capture import (
    CapturedDocument,
    CapturePolicy,
    MappedSnapshot,
    mapped_id,
)
from researchassistant.contracts.v3_passages import PassageQueries
from researchassistant.evidence.v3_passages import Ranked, rank_passages
from researchassistant.providers.v3_web import capture_web

CLAIM = "Annual cost per acre changed"


def snapshot(html: str) -> MappedSnapshot:
    doc = capture_web(html.encode(), policy=CapturePolicy.for_claim(CLAIM))
    return mapped(doc)


def mapped(doc: CapturedDocument) -> MappedSnapshot:
    run, attempt = uuid4(), uuid4()
    url = "https://example.org/report"
    now = datetime.now(UTC)
    return MappedSnapshot(
        run_id=run,
        retrieval_attempt_id=attempt,
        snapshot_id=mapped_id(run, attempt, url, doc.map_sha256),
        source_url=url,
        retrieved_at=now,
        created_at=now,
        normalized_text=doc.text,
        snapshot_sha256=doc.mapping.text_sha256,
        word_count=doc.word_count,
        truncated=doc.truncated,
        mapping=doc.mapping,
    )


def selected_text(doc: MappedSnapshot, result: Ranked) -> str:
    ids = {sid for window in result.windows for sid in window.sentence_ids}
    return " ".join(span.text for span in result.spans if span.sentence_id in ids)


def check_offsets(doc: MappedSnapshot, result: Ranked) -> None:
    for span in result.spans:
        assert doc.normalized_text[span.start : span.end] == span.text
        doc.verify_span(span.start, span.end, span.text)
    ids = [sid for window in result.windows for sid in window.sentence_ids]
    assert len(ids) == len(set(ids))
    assert set(ids) <= {span.sentence_id for span in result.spans}


@pytest.mark.parametrize(
    ("preview", "band", "minimum", "maximum"),
    [
        (39, "low", 1, 2),
        (40, "normal", 3, 5),
        (69, "normal", 3, 5),
        (70, "high", 6, 8),
        (89, "high", 6, 8),
        (90, "high", 6, 8),
        (None, "normal", 3, 5),
    ],
)
def test_band_edges_without_exceptional_complexity(
    preview: int | None, band: str, minimum: int, maximum: int
) -> None:
    doc = snapshot("<h2>Results</h2><p>Annual cost per acre changed by 5%.</p>")
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, PassageQueries(preview=preview), search)
    assert result.band == band
    assert minimum <= result.slots <= maximum
    assert result.status.mode == "keyword"
    assert result.windows
    check_offsets(doc, result)


def test_late_result_and_distant_limitation_in_long_capture() -> None:
    filler = " ".join(["Background weather observations were recorded daily."] * 16500)
    doc = snapshot(
        "<h2>Background</h2><p>" + filler + "</p>"
        "<h2>Results</h2><p>Annual cost per acre changed by 25 percent compared with control.</p>"
        "<h2>Limitations</h2><p>Annual cost per acre was uncertain "
        "because the sample was small.</p>"
    )
    assert doc.word_count <= 100000
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(
            doc, CLAIM, PassageQueries(preview=85, gaps=("sample uncertainty",)), search
        )
    text = selected_text(doc, result)
    assert "25 percent" in text
    assert "sample was small" in text
    check_offsets(doc, result)


def test_unicode_table_and_footnote_preserve_exact_locators() -> None:
    doc = snapshot(
        "<h2>Résultats</h2><table><caption>Annual cost per acre</caption>"
        "<tr><th>Site</th><th>EUR/acre</th></tr><tr><td>Nord</td><td>42</td></tr></table>"
        "<aside id='fn1'>Note: estimates exclude tax and have uncertainty.</aside>"
    )
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(
            doc, CLAIM, PassageQueries(preview=75, gaps=("uncertainty",)), search
        )
    check_offsets(doc, result)
    text = selected_text(doc, result)
    assert "42" in text
    assert "exclude tax" in text


def test_very_long_sentence_is_bounded_and_traceable() -> None:
    doc = snapshot("<p>" + "annual cost per acre " * 3000 + "changed.</p>")
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, PassageQueries(), search)
    check_offsets(doc, result)
    assert all(len(span.text.encode()) <= 32768 for span in result.spans)

    assert {span.original_sentence_id for span in result.spans} == {1}


def test_ambiguous_table_values_are_withheld_even_in_short_source() -> None:
    doc = snapshot("<p>Annual cost per acre.</p><table><tr><td>North</td><td>45</td></tr></table>")
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, PassageQueries(), search)
    assert "ambiguous_table_values_withheld" in result.omissions
    assert "45" not in selected_text(doc, result)
    assert "Annual cost" in selected_text(doc, result)


@pytest.mark.slow
def test_page_omissions_do_not_merge_boundaries() -> None:
    from test_v3_pdf_capture import _capture, _pdf

    doc = mapped(_capture(_pdf(190, words=60), pages=12))
    pages = sorted({b.page for b in doc.mapping.blocks})
    assert any(b - a > 2 for a, b in zip(pages, pages[1:], strict=False))
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, "Exact Claim", PassageQueries(terms=("w1x0", "w190x0")), search)
    check_offsets(doc, result)
    assert "capture_omissions" in result.omissions
    assert result.windows
    assert all(len({result.spans[i - 1].page for i in w.sentence_ids}) == 1 for w in result.windows)


@pytest.mark.slow
def test_exactly_100000_words_and_repeated_terms() -> None:
    doc = snapshot("<p>" + "rain " * 99995 + "Annual cost per acre changed.</p>")
    assert doc.word_count == 100000
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, PassageQueries(terms=(CLAIM, CLAIM)), search)
        assert result == rank_passages(doc, CLAIM, PassageQueries(), search)
    assert CLAIM in selected_text(doc, result)
    check_offsets(doc, result)


def relationship_html() -> str:
    return (
        "<h2>Definitions</h2><p>Outlay means spending per planted hectare.</p>"
        "<h2>Findings</h2><p>The institute studied tenant growers in Zürich. "
        "Their yearly outlay fell against untreated farms. "
        "This held under irrigation alone.</p>"
        "<h2>Replication</h2><p>Other growers saw no decrease in yearly outlay.</p>"
        "<table><caption>Yearly outlay</caption><tr><th>Group</th><th>EUR/ha</th></tr>"
        "<tr><td>Tenants</td><td>42</td></tr>"
        "</table><aside id='fn1'>Note: excludes land rent.</aside>"
        "<h2>References</h2>"
        + "".join(
            f"<p>[{i}] Smith, J. (2020). Annual cost per acre changed. "
            f"Annual cost per acre changed. Journal of Agronomy, 12, {i}–90. "
            f"doi:10.1234/acre.{i}</p>"
            for i in range(1, 52)
        )
    )


def test_paraphrase_opposition_and_table_survive_bibliography_pressure() -> None:
    doc = snapshot(relationship_html())
    inputs = PassageQueries(
        terms=("yearly outlay",),
        measurements=("spending per planted hectare",),
        comparisons=("untreated farms",),
    )
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, inputs, search)
    check_offsets(doc, result)
    text = selected_text(doc, result)
    assert "The institute studied tenant growers" in text
    assert "fell against untreated farms" in text and "under irrigation alone" in text
    assert "no decrease" in text and "Outlay means" in text
    assert "Smith" not in text and "Smith" in doc.normalized_text
    assert "bibliography_withheld" in result.omissions
    assert any(
        "Group EUR/ha Tenants 42 Note: excludes land rent."
        in " ".join(result.spans[i - 1].text for i in w.sentence_ids)
        for w in result.windows
    )
    context = doc.mapping.tables[0].numeric_context(2, 2)
    assert context.headers[0].value == "EUR/ha" and context.row_label.value == "Tenants"


def test_short_document_contents_references_and_widgets_preserve_body() -> None:
    doc = snapshot(
        "<h2>Table of contents</h2><ul><li>References</li></ul>"
        "<p>Annual cost per acre changed only on small farms.</p>"
        "<h2>Related articles</h2><ul><li>Annual cost per acre changed abroad</li></ul>"
        "<h2>References</h2><p>[1] Smith (2020). Annual cost per acre changed. doi:10.1234/a</p>"
    )
    with LocalSearch(retrieval_settings(False)) as search:
        result = rank_passages(doc, CLAIM, PassageQueries(), search)
    assert selected_text(doc, result) == "Annual cost per acre changed only on small farms."
    check_offsets(doc, result)
