"""Offline TEI capture preserves exact text and explicit table coordinates."""

import pytest

from researchassistant.contracts.v3_capture import CapturePolicy
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.v3_tei import TEIError, capture_tei

TEI = b"""<TEI xmlns="http://www.tei-c.org/ns/1.0">
<teiHeader><fileDesc><sourceDesc><biblStruct><idno type="DOI">10.1234/paper</idno>
</biblStruct></sourceDesc></fileDesc></teiHeader>
<text><body><div><head>Results</head><p>Mortality <hi>fell</hi> by 12%.</p>
<figure type="table"><head>Table 1</head><table>
<row><cell role="label">Group</cell><cell role="label">Mortality</cell></row>
<row><cell>Drug</cell><cell>12%</cell></row></table><note>Adjusted estimates.</note>
</figure></div></body><back><listBibl><biblStruct><idno type="DOI">10.1234/other</idno>
</biblStruct></listBibl></back></text></TEI>"""
TARGET = Target(doi="10.1234/paper")
POLICY = CapturePolicy.for_claim("Mortality fell")


def test_tei_exact_offsets_tables_and_notes() -> None:
    doc = capture_tei(TEI, TARGET, POLICY)
    assert "Mortality fell by 12%." in doc.text
    assert "10.1234/other" not in doc.text
    table = doc.mapping.tables[0]
    cell = table.cells[-1]
    assert (cell.row, cell.column, cell.value) == (2, 2, "12%")
    assert doc.text[cell.span.start : cell.span.end] == "12%"
    assert doc.text[table.notes[0].start : table.notes[0].end] == "Adjusted estimates."
    assert doc.mapping.region(cell.span.start, cell.span.end).kind == "cell"


def test_tei_rejects_conflicts_and_entities() -> None:
    with pytest.raises(TEIError, match="conflicting"):
        capture_tei(TEI, Target(doi="10.1234/other"), POLICY)
    with pytest.raises(TEIError, match="unsafe"):
        capture_tei(b'<!DOCTYPE TEI [<!ENTITY x "bad">]>' + TEI, TARGET, POLICY)


def test_tei_standalone_table_keeps_coordinates() -> None:
    body = TEI.replace(b'<figure type="table"><head>Table 1</head>', b"").replace(
        b"<note>Adjusted estimates.</note>\n</figure>", b""
    )
    doc = capture_tei(body, TARGET, POLICY)
    cell = doc.mapping.tables[0].cells[-1]
    assert (cell.row, cell.column, cell.value) == (2, 2, "12%")
    assert doc.text[cell.span.start : cell.span.end] == "12%"
