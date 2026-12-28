"""Synthetic NCBI response fixtures. No network or credentials."""

import json

import pytest

from researchassistant.contracts.v3_capture import CapturePolicy
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.v3_ncbi import (
    NCBIResponseError,
    endpoint,
    parse_bioc,
    parse_idconv,
    parse_pubmed,
)

POLICY = CapturePolicy.for_claim("A test claim")
TARGET = Target(pmid="123", pmcid="PMC456", doi="10.1234/example")
XML = b"""<?xml version="1.0"?>
<!DOCTYPE PubmedArticleSet SYSTEM "https://example.org/no-fetch.dtd">
<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
<Article><ArticleTitle>Example <i>paper</i></ArticleTitle><Abstract>
<AbstractText Label="RESULTS">A <i>measured</i> result.</AbstractText>
<AbstractText Label="CONCLUSIONS">More work is needed.</AbstractText>
</Abstract></Article></MedlineCitation><PubmedData><ArticleIdList>
<ArticleId IdType="pubmed">123</ArticleId><ArticleId IdType="pmc">PMC456</ArticleId>
<ArticleId IdType="doi">10.1234/example</ArticleId></ArticleIdList></PubmedData>
</PubmedArticle></PubmedArticleSet>"""


def bioc() -> list[dict[str, object]]:
    return [
        {
            "documents": [
                {
                    "id": "456",
                    "passages": [
                        {
                            "infons": {
                                "section_type": "TITLE",
                                "article-id_pmid": "123",
                                "article-id_doi": "10.1234/example",
                            },
                            "text": "Example paper",
                        },
                        {
                            "infons": {"section_type": "ABSTRACT", "type": "paragraph"},
                            "text": "An abstract.",
                        },
                        {
                            "infons": {"section_type": "RESULTS", "type": "section_title"},
                            "text": "Results",
                        },
                        {
                            "infons": {"section_type": "RESULTS", "type": "paragraph"},
                            "text": "Δ reached 42 µg.",
                        },
                        {"infons": {"type": "table_caption"}, "text": "Table 1. Results"},
                        {"infons": {"type": "table_footnote"}, "text": "Note: measured values."},
                    ],
                }
            ]
        }
    ]


def test_pubmed_abstract_and_offsets() -> None:
    result = parse_pubmed(XML, TARGET, POLICY)
    assert result.access == "abstract_only"
    assert result.document is not None
    text = result.document.text
    assert text == "A measured result.\n\nMore work is needed."
    block = result.document.mapping.region(0, len("A measured result."))
    assert block.section == "RESULTS"
    assert text[block.start : block.end] == "A measured result."
    assert result.target.title == "Example paper"


def test_bioc_full_text_offsets_and_sections() -> None:
    result = parse_bioc(json.dumps(bioc()).encode(), TARGET, POLICY)
    assert result.access == "full_text"
    assert result.document is not None
    doc = result.document
    start = doc.text.index("Δ reached")
    end = start + len("Δ reached 42 µg.")
    assert doc.mapping.region(start, end).section == "RESULTS"
    assert doc.text[start:end] == "Δ reached 42 µg."
    assert doc.mapping.blocks[-1].kind == "footnote"


def test_conflicts_and_unsafe_xml_rejected() -> None:
    with pytest.raises(NCBIResponseError):
        parse_pubmed(XML.replace(b"10.1234/example", b"10.1234/other"), TARGET, POLICY)
    with pytest.raises(NCBIResponseError):
        parse_pubmed(b'<!DOCTYPE x [<!ENTITY a "bad">]><x>&a;</x>', TARGET, POLICY)
    payload = bioc()
    payload[0]["documents"][0]["passages"][0]["infons"]["article-id_pmid"] = "999"
    with pytest.raises(NCBIResponseError):
        parse_bioc(json.dumps(payload).encode(), TARGET, POLICY)
    with pytest.raises(NCBIResponseError):
        parse_pubmed(XML.replace(b"<PMID>123", b"<PMID>999"), TARGET, POLICY)


def test_identifier_conversion_and_endpoints() -> None:
    url, params = endpoint(
        Target(doi="10.1234/example"),
        "idconv",
        tool="researchassistant",
        email="maintainer@example.org",
    )
    assert url.startswith("https://pmc.ncbi.nlm.nih.gov/")
    assert params["ids"] == "10.1234/example"
    with pytest.raises(ValueError):
        endpoint(TARGET, "idconv")
    assert endpoint(TARGET, "pubmed", api_key="secret")[1]["api_key"] == "secret"
    assert endpoint(TARGET, "bioc")[1] == {}
    body = json.dumps(
        {
            "records": [
                {
                    "requested-id": "PMC456",
                    "pmcid": "PMC456",
                    "pmid": "123",
                    "doi": "10.1234/example",
                }
            ]
        }
    ).encode()
    assert parse_idconv(body, Target(pmcid="PMC456")).pmid == "123"
    with pytest.raises(NCBIResponseError):
        parse_idconv(body, Target(pmcid="PMC999"))


def test_excerpt_and_word_limit() -> None:
    payload = bioc()
    payload[0]["documents"][0]["passages"] = payload[0]["documents"][0]["passages"][:2]
    assert parse_bioc(json.dumps(payload).encode(), TARGET, POLICY).access == "excerpt_only"
    policy = CapturePolicy.for_claim("claim", max_words=2)
    doc = parse_pubmed(XML, TARGET, policy).document
    assert doc is not None and doc.word_count == 2 and doc.truncated
