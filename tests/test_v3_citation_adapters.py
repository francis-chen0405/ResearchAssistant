"""Offline provider fixtures exercise method selection and strict response identity."""

import json

import pytest

from researchassistant.contracts.v3_lookup import Lookup
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.v3_citation_adapters import endpoint, parse


def encoded(value: object) -> bytes:
    return json.dumps(value).encode()


def test_openalex_relations_and_seed_binding() -> None:
    q = Lookup(provider="openalex", relation="cited", seed=Target(openalex="W123"))
    assert endpoint(q)[1]["select"] == "id,referenced_works"
    body = encoded(
        {
            "id": "https://openalex.org/W123",
            "referenced_works": ["https://openalex.org/W9", "https://openalex.org/W9"],
        }
    )
    assert parse(q, body) == (Target(openalex="W9"),)
    with pytest.raises(ValueError):
        parse(q, body.replace(b"W123", b"W124"))
    with pytest.raises(ValueError):
        parse(q, b"{}")


def test_crossref_requires_exact_unique_match() -> None:
    q = Lookup(provider="crossref", relation="exact", seed=Target(doi="10.1234/example"))
    row = {"DOI": "10.1234/example", "title": ["Work"]}
    assert parse(q, encoded({"message": {"items": [row]}}))[0].doi == "10.1234/example"
    assert parse(q, encoded({"message": {"items": [row, row]}})) == ()
    assert parse(q, encoded({"message": {"items": [{"DOI": "10.1234/other"}]}})) == ()


def test_pubmed_response_must_bind_seed_and_relation() -> None:
    q = Lookup(provider="pubmed", relation="citing", seed=Target(pmid="123"))
    body = (
        b"<eLinkResult><LinkSet><IdList><Id>123</Id></IdList><LinkSetDb>"
        b"<LinkName>pubmed_pubmed_citedin</LinkName><Link><Id>456</Id></Link>"
        b"</LinkSetDb></LinkSet></eLinkResult>"
    )
    assert parse(q, body) == (Target(pmid="456"),)
    with pytest.raises(ValueError):
        parse(q, body.replace(b"123", b"124"))


def test_supported_and_unsupported_fixtures() -> None:
    oc = Lookup(provider="opencitations", relation="citing", seed=Target(doi="10.1234/example"))
    assert parse(oc, encoded([{"citing": "doi:10.1234/new", "cited": "doi:10.1234/example"}])) == (
        Target(doi="10.1234/new"),
    )
    ss = Lookup(provider="semantic_scholar", relation="citing", seed=Target(doi="10.1234/example"))
    assert parse(ss, encoded({"data": [{"citingPaper": {"paperId": "a" * 40}}]})) == (
        Target(semantic_scholar="a" * 40),
    )
    with pytest.raises(ValueError):
        endpoint(Lookup(provider="pubmed", relation="related", seed=Target(pmid="123")))
    with pytest.raises(ValueError):
        parse(ss, b"bad")


def test_openalex_exact_and_citing_identity() -> None:
    exact = Lookup(provider="openalex", relation="exact", seed=Target(openalex="W123"))
    row = {
        "id": "https://openalex.org/W123",
        "doi": "https://doi.org/10.1234/example",
        "ids": {},
        "primary_location": {"landing_page_url": "https://example.org/paper"},
    }
    assert parse(exact, encoded(row))[0].url == "https://example.org/paper"
    citing = Lookup(provider="openalex", relation="citing", seed=Target(openalex="W123"))
    row["referenced_works"] = ["https://openalex.org/W123"]
    assert len(parse(citing, encoded({"results": [row]}))) == 1
    row["referenced_works"] = []
    with pytest.raises(ValueError):
        parse(citing, encoded({"results": [row]}))


def test_conflicting_identity_and_xml_entity_rejected() -> None:
    q = Lookup(provider="opencitations", relation="citing", seed=Target(doi="10.1234/example"))
    with pytest.raises(ValueError):
        parse(q, encoded([{"cited": "doi:10.1234/other", "citing": "doi:10.1234/new"}]))
    pub = Lookup(provider="pubmed", relation="citing", seed=Target(pmid="123"))
    with pytest.raises(ValueError):
        parse(pub, b'<!DOCTYPE x [<!ENTITY e "123">]><eLinkResult/>')


def test_semantic_related_and_title_results_must_be_complete() -> None:
    q = Lookup(
        provider="semantic_scholar", relation="related", seed=Target(semantic_scholar="a" * 40)
    )
    assert parse(q, encoded({"recommendedPapers": [{"paperId": "b" * 40}]})) == (
        Target(semantic_scholar="b" * 40),
    )
    cross = Lookup(
        provider="crossref",
        relation="exact",
        seed=Target(title="Title", first_author="A Author", year=2020),
    )
    with pytest.raises(ValueError):
        parse(cross, encoded({"message": {"items": [], "total-results": 21}}))


@pytest.mark.parametrize(
    "provider", ["crossref", "openalex", "pubmed", "opencitations", "semantic_scholar"]
)
def test_adapter_envelopes(provider: str) -> None:
    from base64 import b64encode
    from hashlib import sha256

    from test_v3_handoffs import run, sample

    from researchassistant.contracts.v3_lookup import LookupIntent, Response
    from researchassistant.providers.v3_citations import receipt, request_hash

    seed = Target(doi="10.1234/example", openalex="W123", pmid="123")
    q = Lookup(
        provider=provider,
        relation={"crossref": "exact", "openalex": "cited"}.get(provider, "citing"),
        seed=seed,
    )
    with pytest.raises(ValueError):
        endpoint(q.model_copy(update={"seed": Target(url="https://example.org/")}))
    intent = LookupIntent(
        parent=sample(run())[1].source, round_number=6, lookup=q, request_sha256=request_hash(q)
    )

    def envelope(body: bytes, code: int = 200) -> Response:
        return Response(
            provider=provider,
            code=code,
            request_sha256=intent.request_sha256,
            sha256=sha256(body).hexdigest(),
            body=b64encode(body).decode(),
        )

    assert receipt(intent, envelope(b"", 429).model_dump_json()).status == "rate_limited"
    assert receipt(intent, envelope(b"broken").model_dump_json()).status == "provider_failure"
    for n in (0, 1, 2):
        body = {
            "crossref": encoded({"message": {"items": [{"DOI": seed.doi}] * n}}),
            "openalex": encoded(
                {
                    "id": "https://openalex.org/W123",
                    "referenced_works": ["https://openalex.org/W9"] * n,
                }
            ),
            "pubmed": b"<eLinkResult><LinkSet><IdList><Id>123</Id></IdList>"
            b"<LinkSetDb><LinkName>pubmed_pubmed_citedin</LinkName>"
            + b"<Link><Id>456</Id></Link>" * n
            + b"</LinkSetDb></LinkSet></eLinkResult>",
            "opencitations": encoded(
                [{"cited": "doi:10.1234/example pmid:123", "citing": "doi:10.1234/new"}] * n
            ),
            "semantic_scholar": encoded(
                {
                    "data": [
                        {
                            "citingPaper": {"paperId": "b" * 40},
                            "contexts": ["result"],
                            "intents": ["resultcitation"],
                        }
                    ]
                    * n
                }
            ),
        }[provider]
        wire = envelope(body)
        result = receipt(intent, wire.model_dump_json())
        assert len(result.targets) == int(n > 0 and (provider != "crossref" or n == 1))
        assert result.status in {"accepted", "unresolved", "no_useful_reference"}
        with pytest.raises(ValueError, match="altered"):
            receipt(intent, wire.model_copy(update={"body": "YQ=="}).model_dump_json())


def test_new_identifier_on_duplicate_row_is_preserved() -> None:
    q = Lookup(provider="opencitations", relation="citing", seed=Target(pmid="123"))
    rows = [
        {"cited": "pmid:123", "citing": v}
        for v in ("pmid:456", "pmid:456 doi:10.1234/new", "doi:10.1234/new")
    ]
    assert parse(q, encoded(rows)) == (Target(pmid="456", doi="10.1234/new"),)
