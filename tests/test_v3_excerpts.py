import hashlib
import json

import pytest

from researchassistant.contracts.v3_excerpts import ExcerptReceipt
from researchassistant.providers.v3_excerpts import optional_request_fields, parse_excerpts


def parse(provider: str, body: object, **kwargs: object) -> ExcerptReceipt:
    raw = json.dumps(body).encode()
    return parse_excerpts(provider, raw, query="claim", lane="support", depth=10, **kwargs)


def test_brave_untrusted_html_dedup_and_receipt() -> None:
    body = {
        "web": {
            "results": [
                {
                    "url": "https://example.org",
                    "description": "<b>Hello</b><script>bad</script>",
                    "extra_snippets": ["Hello", "more"] * 8,
                }
            ]
        }
    }
    result = parse("brave", body)
    assert result.records[0].description == "Hello"
    assert result.records[0].extras == ("more",)
    assert result.sha256 == hashlib.sha256(json.dumps(body).encode()).hexdigest()
    assert result.raw_base64 is None


@pytest.mark.parametrize(
    ("provider", "body", "text"),
    [
        ("serper", {"organic": [{"link": "u", "snippet": "text"}]}, "text"),
        ("serper_scholar", {"organic": [{"link": "u", "snippet": "text"}]}, "text"),
        ("serpsearch", {"organic_results": [{"url": "u", "description": "text"}]}, "text"),
        ("exa", {"results": [{"url": "u", "highlights": ["x" * 600]}]}, "x" * 500),
        ("openalex", {"results": [{"id": "u", "abstract_inverted_index": {"text": [0]}}]}, "text"),
        ("pubmed", {"result": {"uids": ["1"], "1": {"uid": "1", "abstract": "text"}}}, "text"),
    ],
)
def test_provider_formats(provider: str, body: object, text: str) -> None:
    record = parse(provider, body).records[0]
    assert text in (record.description, record.abstract, *record.extras)


def test_outcomes_and_gates() -> None:
    assert parse("exa", {"results": []}).status == "empty"
    assert parse("exa", {}).status == "malformed"
    assert parse("exa", {}, provider_failed=True).status == "failure"
    assert optional_request_fields("brave") == {"extra_snippets": False}
    assert optional_request_fields("exa", enabled=True, capability_verified=True) == {}
    assert optional_request_fields(
        "exa", enabled=True, capability_verified=True, price_verified=True
    )


def test_invalid_records_and_hostile_unicode() -> None:
    assert parse("exa", {"results": [None, {"url": "\ud800"}]}).status == "malformed"
    result = parse("brave", {"web": {"results": [{"url": "u", "description": "A\ud800<b>broken"}]}})
    assert result.status == "ok"
    assert result.records[0].description == "A? broken"
    assert parse("pubmed", {"result": {"uids": [["bad"]]}}).status == "malformed"


def test_receipt_integrity_and_gated_exa() -> None:
    from pydantic import ValidationError

    result = parse("exa", {"results": []}, retain_raw=True)
    assert result.raw_base64 is not None
    with pytest.raises(ValidationError):
        type(result).model_validate({**result.model_dump(), "sha256": "0" * 64})
    with pytest.raises(ValidationError):
        type(result).model_validate({**result.model_dump(), "lane": "invalid"})
    assert optional_request_fields(
        "exa", enabled=True, capability_verified=True, price_verified=True
    ) == {"contents": {"highlights": {"maxCharacters": 500}}}


def test_bounded_unicode_and_unavailable_fields() -> None:
    raw = {
        "web": {
            "results": [
                {
                    "url": "https://example.org",
                    "description": "ordinary",
                    "extra_snippets": [str(i) + "🚲" * 20000 for i in range(10)],
                },
                {"url": "https://example.org/missing"},
            ]
        }
    }
    first, missing = parse("brave", raw).records
    assert first.description == "ordinary"
    assert len(first.extras) == 5 and all(len(v.encode()) <= 2000 for v in first.extras)
    assert missing.description is None and missing.abstract is None and missing.extras == ()
    ordinary = parse("brave", raw, include_extras=False).records[0]
    assert ordinary.description == "ordinary" and ordinary.extras == ()


def test_exa_publication_highlights_and_metadata_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from researchassistant.contracts.search import SearchRequest
    from researchassistant.providers import exa
    from researchassistant.providers.config import ExaConfig

    sent: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.org/paper",
                        "title": "Study",
                        "highlights": ["<b>Findings</b> from a trial", "Findings from a trial"],
                    }
                ],
                "costDollars": {"total": 0.007},
            },
        )

    monkeypatch.setattr(
        exa,
        "compiled_parameters",
        lambda *args, **kwargs: {
            "query": "trial evidence",
            "type": "auto",
            "numResults": 10,
            "category": "publication",
        },
    )
    adapter = exa.ExaSearchAdapter(
        ExaConfig(api_key="test"),
        client=httpx.Client(base_url="https://api.exa.ai", transport=httpx.MockTransport(handle)),
    )
    request = SearchRequest(query_text="trial evidence", limit=10)
    monkeypatch.setattr(
        exa,
        "scoped_optional_fields",
        lambda _: optional_request_fields(
            "exa", enabled=True, capability_verified=True, price_verified=True
        ),
    )
    adapter.search(request)
    assert sent[0]["category"] == "publication"
    assert sent[0]["contents"] == {"highlights": {"maxCharacters": 500}}
    receipt = parse_excerpts(
        "exa",
        json.dumps(
            {
                "results": [
                    {
                        "url": "https://example.org/paper",
                        "highlights": ["<b>Findings</b> from a trial", "Findings from a trial"],
                    }
                ]
            }
        ).encode(),
        query="trial evidence",
        lane="support",
        depth=10,
    )
    assert receipt.records[0].extras == ("Findings from a trial",)
    monkeypatch.setattr(exa, "scoped_optional_fields", lambda _: {})
    adapter.search(request)
    assert sent[1]["category"] == "publication" and "contents" not in sent[1]


def test_complementary_discovery_passages_keep_qualifications_and_unknown_boundaries() -> None:
    from researchassistant.providers.v3_excerpts import complementary_excerpts

    passages = complementary_excerpts(
        [
            "The intervention improved outcomes.",
            "The authors found the intervention did not improve outcomes, except in adults.",
            "The authors found the intervention did not improve outcomes, except in adults.",
            "The trial was small and the findings remain uncertain.",
        ],
        max_chars=300,
    )
    assert [p.text for p in passages] == [
        "The intervention improved outcomes.",
        "The authors found the intervention did not improve outcomes, except in adults.",
        "The trial was small and the findings remain uncertain.",
    ]
    assert all(p.boundary == "unknown" for p in passages)


def test_complementary_discovery_passages_do_not_cut_or_splice() -> None:
    from researchassistant.providers.v3_excerpts import complementary_excerpts

    passages = complementary_excerpts(
        [
            "Improved outcomes",
            "The authors reported improved outcomes only in adults.",
            "A" * 100,
            "Small study.",
        ],
        max_passages=3,
        max_chars=70,
    )
    assert [p.text for p in passages] == [
        "The authors reported improved outcomes only in adults.",
        "Small study.",
    ]
    assert complementary_excerpts(["partial text..."], max_chars=3) == ()
    assert complementary_excerpts(["🚲" * 501]) == ()
    with pytest.raises(ValueError):
        complementary_excerpts(["text"], max_chars=-1)


def test_parsed_provider_clipping_is_never_presented_as_complete() -> None:
    from researchassistant.providers.v3_excerpts import complementary_excerpts

    record = parse("exa", {"results": [{"url": "u", "highlights": ["a" * 600]}]}).records[0]
    passage = complementary_excerpts(record.extras)[0]
    assert len(passage.text) == 500
    assert passage.boundary == "unknown"


def test_exa_highlight_boundaries_are_versioned_for_claim_fit() -> None:
    body = {
        "results": [{"url": "u", "highlights": ["First finding.", "Second finding.", "x" * 600]}]
    }
    legacy = parse("exa", body)
    separated = parse("exa", body, preserve_highlights=True)
    assert legacy.records[0].extras == ("First finding. Second finding. " + "x" * 469,)
    assert separated.parser_version == "discovery-excerpts-v2"
    assert separated.records[0].extras == ("First finding.", "Second finding.", "x" * 500)
