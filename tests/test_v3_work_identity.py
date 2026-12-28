import pytest

from researchassistant.contracts.v3_pursuit import Target
from researchassistant.evidence.v3_work_identity import capture_identity_conflict

TARGET = Target(
    url="https://publisher.org/paper",
    doi="10.1234/paper",
    pmid="123",
    pmcid="PMC456",
    openalex="W789",
    title="A study of samples",
)


def check(
    text: str, resolved: str = "https://publisher.org/paper", target: Target = TARGET
) -> str | None:
    return capture_identity_conflict(
        target, requested_url=target.location or "", resolved_url=resolved, text=text
    )


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://doi.org/10.1234/other", "conflicting_doi"),
        ("https://pubmed.ncbi.nlm.nih.gov/999/", "conflicting_pmid"),
        ("https://pmc.ncbi.nlm.nih.gov/articles/PMC999/", "conflicting_pmcid"),
        ("https://openalex.org/W999", "conflicting_openalex"),
        ("https://content.openalex.org/works/W999.grobid-xml", "conflicting_openalex"),
    ],
)
def test_resolved_identifier_conflict(url: str, reason: str) -> None:
    assert check("A study of samples", url) == reason


def test_labeled_front_matter_and_reference_boundary() -> None:
    assert check("A study of samples\nDOI: 10.1234/other") == "conflicting_doi"
    assert check("A study of samples\nDOI: 10.1234/paper; PMID: 999") == "conflicting_pmid"
    assert (
        check(
            "A study of samples\nDOI: 10.1234/paper\nAbstract\nText\nReferences\nDOI: 10.1234/other"
        )
        is None
    )
    assert check("A study of samples\nReferences\nDOI: 10.1234/other") is None
    assert check("A study of samples\nSee DOI: 10.1234/other for details.") is None


def test_notice_and_alias_conflicts() -> None:
    assert check("# Correction to A study of samples") == "different_document_type"
    assert check("# Replication of A study of samples") == "different_document_type"
    correction = Target(doi="10.1234/correction", title="Correction to A study of samples")
    assert check("Correction to A study of samples", target=correction) is None
    aliases = Target(alternate_urls=("https://doi.org/10.1234/a", "https://doi.org/10.1234/b"))
    assert check("Text", target=aliases) == "conflicting_doi"
