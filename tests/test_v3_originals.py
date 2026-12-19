"""Exact citation resolution and preservation of admitted findings."""

from test_v3_ranking import finding

from researchassistant.evidence.v3_originals import Bibliography, compare_original, resolve_exact
from researchassistant.evidence.v3_ranking import VerifiedFinding


def test_exact_resolution_withholds_ambiguous_and_conflicting_records() -> None:
    target = Bibliography("target", title="A full title", first_author="Smith", year=2020)
    first = Bibliography(
        "first", doi="10.1234/a", title="A full title", first_author="Smith", year=2020
    )
    second = Bibliography(
        "second", doi="10.1234/b", title="A full title", first_author="Smith", year=2020
    )
    assert resolve_exact(target, (first,)) == first
    assert resolve_exact(target, (first, second)) is None
    assert (
        resolve_exact(Bibliography("target", doi="10.1234/b", title="A full title"), (first,))
        is None
    )
    assert resolve_exact(Bibliography("target", doi="10.1234/a", year=2021), (first,)) is None
    assert resolve_exact(Bibliography("target", title="A full title"), (first,)) is None


def test_discrepancy_retains_reporting_and_original_scores() -> None:
    reporting, original = finding("A", 1, 4), finding("B", 1, 5)

    def mapped(row: VerifiedFinding, text: str) -> VerifiedFinding:
        from researchassistant.contracts.v3_findings import ResultKey

        quote = row.candidate.quotes[0]
        location = quote.location.model_copy(update={"text": text})
        candidate = row.candidate.model_copy(
            update={
                "quotes": (quote.model_copy(update={"location": location}),),
                "key": ResultKey(
                    measurement="rate", period="annual", scope="adults", kind="observed"
                ),
            }
        )
        return row.model_copy(update={"candidate": candidate})

    reporting = mapped(reporting, "5 percent per 100 patients")
    original = mapped(original, "5 percent per 1000 patients")
    result = compare_original(reporting, original, equivalently_verified=True)
    assert result.reporting is reporting and result.original is original
    assert result.preferred is reporting
    assert "denominator" in result.discrepancies
    assert "attribution" in result.incomplete
    assert reporting.hundredths == 400 and original.hundredths == 500
    same = mapped(original, "5 percent per 100 patients")
    assert compare_original(reporting, same, equivalently_verified=True).preferred is same
    assert compare_original(reporting, same, equivalently_verified=False).preferred is reporting
