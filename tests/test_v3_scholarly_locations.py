import pytest

from researchassistant.contracts.discovery_v2 import V2WorkIdentity
from researchassistant.providers.v3_scholarly_locations import (
    ScholarlyIdentityConflict,
    resolve_openalex,
    resolve_unpaywall,
    unpaywall_request,
)

WORK = V2WorkIdentity(
    grouping_key="doi:10.1234/paper",
    doi="10.1234/paper",
    provider_work_id="https://openalex.org/W123",
    title="A study of samples",
    publication_year=2022,
    resolution="verified_identifiers",
)


def test_openalex_validates_identity_and_content_origin() -> None:
    payload = {
        "id": "https://openalex.org/W123",
        "doi": "https://doi.org/10.1234/paper",
        "title": WORK.title,
        "publication_year": 2022,
        "content_urls": {
            "grobid_xml": "https://content.openalex.org/works/W123.grobid-xml",
            "pdf": "https://content.openalex.org/works/W999.pdf",
        },
        "locations": [
            {"is_oa": False, "pdf_url": "https://example.org/closed.pdf"},
            {
                "is_oa": True,
                "version": "acceptedVersion",
                "source": {"type": "repository"},
                "pdf_url": "https://example.org/paper.pdf",
            },
            {"is_oa": True, "pdf_url": "http://["},
            {"is_oa": True, "pdf_url": "https://example.org/paper.pdf?token=secret"},
        ],
    }
    locations = resolve_openalex(payload, WORK)
    assert [(x.kind, x.version) for x in locations] == [("tei", "unknown"), ("pdf", "accepted")]
    assert locations[1].host_type == "repository"
    for change in (
        {"id": "W999"},
        {"doi": "10.1234/other"},
        {"title": "Correction"},
        {"is_retracted": True},
        {"publication_year": 2021},
    ):
        with pytest.raises(ScholarlyIdentityConflict):
            resolve_openalex({**payload, **change}, WORK)


def test_unpaywall_versions_and_conflicting_doi() -> None:
    payload = {
        "doi": "10.1234/PAPER",
        "title": WORK.title,
        "year": 2022,
        "is_oa": True,
        "best_oa_location": {
            "url_for_pdf": "https://publisher.org/paper.pdf",
            "version": "publishedVersion",
            "host_type": "publisher",
        },
        "oa_locations": [
            {
                "url_for_pdf": "https://repository.org/manuscript.pdf",
                "version": "acceptedVersion",
                "host_type": "repository",
            },
            {
                "url_for_landing_page": "https://preprint.org/paper",
                "version": "submittedVersion",
                "host_type": "repository",
            },
        ],
    }
    result = resolve_unpaywall(payload, WORK)
    assert [(x.kind, x.version) for x in result] == [
        ("pdf", "published"),
        ("pdf", "accepted"),
        ("landing", "submitted"),
    ]
    with pytest.raises(ScholarlyIdentityConflict):
        resolve_unpaywall({**payload, "doi": "10.1234/other"}, WORK)
    with pytest.raises(ScholarlyIdentityConflict):
        resolve_unpaywall({**payload, "title": "Commentary on a study"}, WORK)
    assert resolve_unpaywall({**payload, "is_paratext": True}, WORK) == ()
    assert resolve_unpaywall({**payload, "is_oa": False}, WORK) == ()


def test_unpaywall_requires_configured_contact_and_valid_doi() -> None:
    assert unpaywall_request(WORK.doi, None) is None
    assert unpaywall_request(WORK.doi, "invalid") is None
    assert unpaywall_request("not-a-doi", "researcher@university.edu") is None
    assert unpaywall_request(WORK.doi, "researcher@university.edu") == (
        "https://api.unpaywall.org/v2/10.1234/paper",
        {"email": "researcher@university.edu"},
    )
