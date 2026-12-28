import pytest

from evaluations.v3_comparison_v1 import SourcePosition, Vote
from evaluations.v3_protocol import Finding, Source, score
from evaluations.v3_quality_axes_v1 import (
    REQUIRED,
    AxisVote,
    FindingAxes,
    QualityRecord,
    WorkAxes,
    assess_axes,
)


def axis(name: str, first: bool | None = True, second: bool | None = True) -> AxisVote:
    return AxisVote(name, (Vote("reviewer-a", first), Vote("reviewer-b", second)))


def test_independent_axes_drive_score_and_preserve_disagreement() -> None:
    sources = (Source(1, (Finding("result", "support", True),)),)
    works = (("support", (SourcePosition("work", True, "study"),)),)
    axes = tuple(axis(name, True, False) if name == "numbers" else axis(name) for name in REQUIRED)
    record = QualityRecord(
        (FindingAxes(0, 0, axes),),
        (WorkAxes("support", 0, "work", axis("source_quality")),),
        (axis("appropriate_abstention", False, False),),
    )
    updated, report = assess_axes(sources, ("support",), record, works=works)
    assert score(updated, ("support",)).exact is None
    assert report["finding_axes"]["numbers"]["unknown"] == 1
    assert report["source_quality"]["yes"] == 1
    assert report["claim"]["appropriate_abstention"] is False
    assert report["claim"]["incorrect_confident_conclusion"] is None
    assert report["missing_finding_positions"] == 4
    with pytest.raises(ValueError, match="source quality"):
        assess_axes(sources, ("support",), record, works=(("support", ()),))


def test_missing_axes_cannot_use_system_confidence() -> None:
    sources = (Source(1, (Finding("result", "support", True),)),)
    updated, report = assess_axes(sources, ("support",), QualityRecord(), works=None)
    assert updated[0].findings[0].useful is None
    assert report["finding_axes"]["quote"]["unknown"] == 1
    with pytest.raises(ValueError, match="independent"):
        assess_axes(
            sources,
            ("support",),
            QualityRecord(
                (FindingAxes(0, 0, (AxisVote("quote", (Vote("same", True), Vote("same", True))),)),)
            ),
            works=None,
        )
