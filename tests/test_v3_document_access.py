"""Conservative web capture classification without network access."""

import pytest

from researchassistant.contracts.v3_capture import CapturePolicy
from researchassistant.evidence.v3_content import unusable_reason
from researchassistant.evidence.v3_document import document_access
from researchassistant.providers.v3_web import capture_web

POLICY = CapturePolicy.for_claim("Study outcomes")
BODY = (
    "The researchers followed participants over several months and recorded the outcomes "
    "using the same procedure for each group. The analysis accounted for the differences "
    "in baseline measurements and documented the limitations of the sample."
)


@pytest.mark.parametrize("number", ["", "1 ", "1. "])
def test_article_sections_after_abstract(number: str) -> None:
    html = (
        f"<h1>Study</h1><h2>Abstract</h2><p>Short summary.</p>"
        f"<h2>{number}Introduction</h2><p>{BODY}</p>"
        f"<h2>2 Assessment</h2><p>{BODY}</p><h2>References</h2>"
    )
    doc = capture_web(html.encode(), policy=POLICY)
    assert document_access(doc) == "full_text"


def test_structured_abstract_is_not_full_text() -> None:
    html = (
        f"<h1>Study</h1><h2>Abstract</h2><h3>Methods</h3><p>{BODY}</p><h3>Results</h3><p>{BODY}</p>"
    )
    doc = capture_web(html.encode(), policy=POLICY)
    assert document_access(doc) == "abstract_only"


@pytest.mark.parametrize(
    "html,reason",
    [
        ("<p>Powered and protected by</p><p>Privacy</p>", "unusable_navigation"),
        ("<p>Powered and protected by Privacy</p>", "unusable_navigation"),
        ("<h2>Abstract</h2><p>Drug X reduced mortality.</p>", None),
    ],
)
def test_privacy_badge_and_real_abstract(html: str, reason: str | None) -> None:
    doc = capture_web(html.encode(), policy=POLICY)
    assert unusable_reason(doc.text, doc.mapping) == reason


def test_full_article_without_introduction() -> None:
    html = (
        "<h1>Study</h1><h2>Abstract</h2><p>"
        + BODY
        + "</p>"
        + "".join(
            f"<h2>{section}</h2><p>{BODY} {BODY}</p>"
            for section in ("Methods", "Results", "Discussion")
        )
    )
    assert document_access(capture_web(html.encode(), policy=POLICY)) == "full_text"


def test_long_structured_abstract_is_not_full_text() -> None:
    html = "<h1>Study</h1><h2>Abstract</h2>" + "".join(
        f"<h3>{section}</h3><p>{BODY} {BODY}</p>"
        for section in ("Methods", "Results", "Discussion")
    )
    assert document_access(capture_web(html.encode(), policy=POLICY)) == "abstract_only"
