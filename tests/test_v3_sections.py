"""Structural boundaries retain evidence while keeping site chrome out of ranking."""

from types import SimpleNamespace as NS

from researchassistant.evidence.v3_sections import classify_sections


def _classify(rows: list[tuple[str, str, int | None]]) -> tuple[str, ...]:
    text = "\n\n".join(row[1] for row in rows)
    blocks, spans = [], []
    offset = 0
    for kind, value, page in rows:
        blocks.append(NS(kind=kind, start=offset, end=offset + len(value), page=page))
        spans.append(NS(start=offset, end=offset + len(value)))
        offset += len(value) + 2
    snapshot = NS(normalized_text=text, mapping=NS(blocks=blocks, tables=(), links=()))
    return classify_sections(snapshot, tuple(spans))


def test_references_need_citation_structure_and_end_at_next_heading() -> None:
    labels = _classify(
        [
            ("heading", "References", None),
            ("paragraph", "The references for our model are discussed here.", None),
            ("heading", "Methods", None),
            ("paragraph", "We sampled 100 households.", None),
            ("heading", "References", None),
            ("paragraph", "[1] Smith J. A study. 2020; 12: 35–40.", None),
            ("heading", "Appendix", None),
            ("paragraph", "Further measurements followed.", None),
        ]
    )
    assert labels == (
        "narrative",
        "narrative",
        "methods",
        "methods",
        "bibliography",
        "bibliography",
        "narrative",
        "narrative",
    )


def test_contents_widget_and_repeated_page_headers_keep_footnotes_and_prose() -> None:
    labels = _classify(
        [
            ("heading", "Table of contents", 1),
            ("list", "Introduction", 1),
            ("paragraph", "Our results show a 20% decrease.", 1),
            ("paragraph", "Journal of Samples", 1),
            ("paragraph", "Journal of Samples", 2),
            ("paragraph", "Journal of Samples", 3),
            ("paragraph", "Download citation", 3),
            ("footnote", "The estimate excludes two outliers.", 3),
            ("cell", "20%", 3),
        ]
    )
    assert labels == (
        "navigation",
        "navigation",
        "narrative",
        "navigation",
        "navigation",
        "navigation",
        "navigation",
        "footnote",
        "table",
    )


def test_pdf_page_table_and_running_headers_do_not_consume_narrative() -> None:
    lines = [
        "Journal of Samples\nFindings improved by 20%.\nA 20%\nJournal of Samples",
        "Journal of Samples\nWe studied 50 people.\nJournal of Samples",
        "Journal of Samples\nThe outcome improved.\nJournal of Samples",
    ]
    text = "\n\n".join(lines)
    blocks, spans = [], []
    offset = 0
    for page, value in enumerate(lines, 1):
        blocks.append(NS(kind="page", start=offset, end=offset + len(value), page=page))
        cursor = offset
        for line in value.splitlines():
            spans.append(NS(start=cursor, end=cursor + len(line)))
            cursor += len(line) + 1
        offset += len(value) + 2
    table_start = text.index("A 20%")
    table = NS(title=None, cells=(NS(span=NS(start=table_start, end=table_start + 5)),), notes=())
    snapshot = NS(normalized_text=text, mapping=NS(blocks=blocks, tables=(table,), links=()))
    assert classify_sections(snapshot, tuple(spans)) == (
        "navigation",
        "narrative",
        "table",
        "navigation",
        "navigation",
        "narrative",
        "navigation",
        "navigation",
        "narrative",
        "navigation",
    )


def test_plain_references_and_unconfirmed_navigation_heading() -> None:
    labels = _classify(
        [
            ("paragraph", "Related articles", None),
            ("paragraph", "Related articles explain why these estimates are uncertain.", None),
            ("paragraph", "References", None),
            ("paragraph", "[1] Smith J. A study. 2020; 12: 35–40.", None),
            ("paragraph", "Appendix", None),
            ("paragraph", "Additional details follow.", None),
        ]
    )
    assert labels == (
        "narrative",
        "narrative",
        "bibliography",
        "bibliography",
        "narrative",
        "narrative",
    )


def test_citation_tool_heading_alone_does_not_exclude_following_prose() -> None:
    assert _classify(
        [
            ("heading", "Cite this article", None),
            ("paragraph", "This section explains how citations affect our analysis.", None),
        ]
    ) == ("narrative", "narrative")
