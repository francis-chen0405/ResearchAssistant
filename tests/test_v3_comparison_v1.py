from evaluations.v3_comparison_v1 import context_counts, paired, spend_match
from evaluations.v3_protocol import Finding, Source, score


def test_synthetic_position_bounds_duplicates_and_missing() -> None:
    result = score(
        (
            Source(
                1,
                (
                    Finding("same", "support", True),
                    Finding("same", "support", True),
                    Finding("unknown", "support", None),
                ),
            ),
        ),
        ("support",),
    )
    assert result.positions == ("same", "same", "unknown", None, None)
    assert (result.lower, result.upper) == (1, 2)


def test_paired_bootstrap_and_zero() -> None:
    assert paired([[(0, 1)]])["ratio"] is None
    assert paired([[(0, 1)]])["undefined_resamples"] == 10000
    assert paired([[(3, 4)]])["ceiling_infeasible"]
    result = paired([[(1, 2)]] * 12)
    assert result == paired([[(1, 2)]] * 12)
    assert result["ratio_interval"] == [2, 2]
    assert result["difference_interval"] == [1, 1]
    assert result["reading_positions_per_arm"] == 60


def test_context_is_not_directional_credit() -> None:
    sources = (
        Source(
            1,
            (
                Finding("support", "support", True),
                Finding("challenge", "challenge", True),
                Finding("neutral", "neutral", True),
                Finding("neutral", "neutral", True),
                Finding("mixed", "mixed", True),
            ),
        ),
    )
    assert score(sources, ("support",)).exact == 1
    assert context_counts(sources, ("support",)) == {
        "off_direction": 1,
        "neutral": 1,
        "mixed": 1,
    }
    assert score(sources, ("challenge", "support")).positions == (
        "challenge",
        "support",
        None,
        None,
        None,
    )


def test_spend_inclusive_and_unknown() -> None:
    assert spend_match("1", "1.05") is True
    assert spend_match("1", "1.06") is False
    assert spend_match("0", "0") is True
    assert spend_match("0", "0.01") is False
    assert spend_match(None, "0") is None


def test_failed_arm_retained_and_unknown_not_failure() -> None:
    import pytest

    from evaluations.v3_comparison_v1 import failed_pair

    result = paired([[failed_pair(2, None, failed=True), failed_pair(1, 2, failed=False)]])
    assert (result["n"], result["baseline_total"], result["candidate_total"]) == (2, 3, 2)
    with pytest.raises(ValueError):
        failed_pair(2, None, failed=False)
    with pytest.raises(ValueError):
        failed_pair(2, 1, failed=True)


def test_independent_judgments_and_adjudication() -> None:
    import pytest

    from evaluations.v3_comparison_v1 import Vote, judgment

    votes = (Vote("a", True), Vote("b", False))
    assert judgment(votes) is None
    assert judgment(votes, Vote("c", True)) is True
    assert judgment((Vote("a", None), Vote("b", True))) is None
    assert judgment((Vote("a", True), Vote("b", True))) is True
    with pytest.raises(ValueError):
        judgment((Vote("a", True), Vote("a", True)))
    with pytest.raises(ValueError):
        judgment(votes, Vote("a", True))


def test_source_slots_and_shared_studies() -> None:
    from evaluations.v3_comparison_v1 import SourcePosition, source_metrics

    positions = (
        SourcePosition("a", True, "study"),
        SourcePosition("a", True, "study"),
        SourcePosition("b", True, "study"),
        SourcePosition("c", None, None),
        SourcePosition("d", True, None),
        SourcePosition("e", True, "other"),
    )
    result = source_metrics(positions)
    assert result == {
        "slots": 5,
        "lower": 3,
        "upper": 4,
        "verified_studies": 1,
        "qualifying_sources_unknown_study": 1,
        "unknown_sources": 1,
    }


def test_repeated_work_uses_qualifying_findings_within_five_positions() -> None:
    import pytest

    from evaluations.v3_comparison_v1 import SourcePosition, source_metrics

    positions = (
        SourcePosition("a", False, None),
        SourcePosition("b", False, None),
        SourcePosition("a", True, "study-a"),
        SourcePosition("b", None, None),
        SourcePosition("c", False, None),
        SourcePosition("c", True, "outside-five"),
    )
    assert source_metrics(positions) == {
        "slots": 5,
        "lower": 1,
        "upper": 2,
        "verified_studies": 1,
        "qualifying_sources_unknown_study": 0,
        "unknown_sources": 1,
    }
    with pytest.raises(ValueError, match="conflicting study identities"):
        source_metrics((SourcePosition("a", True, "x"), SourcePosition("a", True, "y")))


def test_aggregate_cost_includes_every_pair() -> None:
    from evaluations.v3_comparison_v1 import aggregate_spend

    assert aggregate_spend([("1", "1.10"), ("1", "1")])["matched"] is True
    assert aggregate_spend([("1", "1.11"), ("1", "1")])["matched"] is False
    assert aggregate_spend([("1", "1"), ("1", None)])["matched"] is None


def test_complete_synthetic_pairs_preserve_failures_unknowns_and_separate_spend() -> None:
    from dataclasses import replace

    import pytest

    from evaluations.v3_comparison_v1 import fixture_arm, synthetic_pairs

    a = fixture_arm(failed_first=False)
    b = fixture_arm(failed_first=True)
    result = synthetic_pairs(a, b)
    assert result["candidate"] == dict(lower=35, upper=35, failures=1, positions=180)
    assert result["paired"]["n"] == 36
    assert result["paired"]["ratio"] == 35 / 36
    unknown = (Source(1, (Finding("one", b[1].slot.directions[0], None),)),)
    changed = replace(b[1], sources=unknown, external_usd="0.01", model_usd=None)
    result = synthetic_pairs(a, (b[0], changed, *b[2:]))
    assert result["paired"] is None
    assert result["candidate"] == dict(lower=34, upper=35, failures=1, positions=180)
    assert result["model_usd"]["matched"] is None
    assert result["external_usd"]["matched"] is False
    for invalid in (b[1:], (b[1], b[0], *b[2:])):
        with pytest.raises(ValueError, match="incomplete or reordered"):
            synthetic_pairs(a, invalid)
