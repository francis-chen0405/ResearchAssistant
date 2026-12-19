from types import SimpleNamespace as N

import pytest

from researchassistant.contracts.v3_references import Reference, Signals
from researchassistant.evidence.v3_references import map_references, qualifies, rank_key, rank_score


def admission(quality: int, relevance: int, entailment: int = 1) -> N:
    return N(
        assessment=N(axes=N(evidence_quality=quality, relevance=relevance, entailment=entailment))
    )


def test_nomination_requires_actionable_and_same_finding() -> None:
    split = (admission(4, 1), admission(1, 4))
    assert not qualifies(split, actionable=True, identifiable_references=False)
    assert qualifies((admission(4, 4),), actionable=True, identifiable_references=False)
    assert qualifies((admission(1, 1, 4),), actionable=True, identifiable_references=True)
    assert not qualifies((admission(1, 1, 4),), actionable=True, identifiable_references=False)
    for reason in ("relevant_attribution", "gap_match", "director_request"):
        assert qualifies((), actionable=True, identifiable_references=False, **{reason: True})
        assert not qualifies((), actionable=False, identifiable_references=False, **{reason: True})


def test_screen_limit_and_ambiguity() -> None:
    refs = tuple(Reference(identity=str(i), marker=str(i)) for i in range(101))
    finding = N(
        pointers=(
            N(kind="footnote", literal="99", sentence_id=1),
            N(kind="footnote", literal="100", sentence_id=1),
        ),
        quotes=(),
    )
    result = map_references(refs, finding)
    assert [x.reference.identity for x in result] == ["99"]
    duplicate = Reference(identity="other", marker="99")
    assert all(x.uncertain for x in map_references((refs[99], duplicate), finding))


def test_rank_missing_signals_and_relation() -> None:
    assert rank_score(Signals(relevance=1.0, importance=0.0)) == pytest.approx(35 / 60)
    assert rank_score(Signals()) is None
    with pytest.raises(ValueError):
        rank_score(Signals(relevance=float("nan")))
    assert rank_key(
        Reference(identity="b", relation="cited"), Signals(relevance=0.1), specific_context=True
    ) < rank_key(
        Reference(identity="a", relation="related"), Signals(relevance=1.0), specific_context=True
    )


def test_local_candidates_connect_markers_and_score_context() -> None:
    from researchassistant.evidence.v3_references import local_candidates

    text = "A study reported water savings [1].\n\n[1] Example. 10.1234/example"
    body = "A study reported water savings [1]."
    start = text.index("[1] Example")
    block = N(section="References", kind="paragraph", start=start, end=len(text))
    mapping = N(blocks=(block,), links=())
    assignment = N(
        snapshot=N(normalized_text=text, mapping=mapping),
        selected=(N(text=body, start=0, end=len(body), sentence_id=1),),
    )
    result = local_candidates(assignment, None, "water savings", ())
    assert len(result) == 1
    assert result[0].reference.doi == "10.1234/example"
    assert result[0].attributed
    assert result[0].signals.relevance == 1.0
