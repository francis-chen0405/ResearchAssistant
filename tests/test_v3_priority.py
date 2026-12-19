"""Director action ranking is deterministic and cannot override eligibility."""

import pytest

from researchassistant.contracts.v3_priority import (
    PriorityAction,
    PrioritySignal,
    PrioritySignals,
    choose_action,
    rank_actions,
    score_action,
)


def test_normalization_and_missing_signal_renormalization() -> None:
    action = PriorityAction(
        action_id="a",
        signals=PrioritySignals(
            relevance=PrioritySignal(value=5, scale="1-5"),
            gap_importance=PrioritySignal(value=50, scale="0-100"),
            cost_fraction=0.2,
            time_fraction=0.6,
        ),
    )
    scored = score_action(action)
    assert scored.score == pytest.approx((0.3 + 0.25 * 0.5 + 0.1 * 0.6) / 0.65)
    assert scored.missing_signals == ("usefulness", "credibility")


def test_ties_and_eligibility_and_override() -> None:
    signals = PrioritySignals(relevance=PrioritySignal(value=4, scale="1-5"))
    a = PriorityAction(action_id="a", signals=signals, verified_cost=2)
    b = PriorityAction(action_id="b", signals=signals, verified_cost=1)
    c = PriorityAction(action_id="c", signals=signals, ineligible_reasons=("gap closed",))
    assert [item.action.action_id for item in rank_actions((a, b, c))] == ["b", "a"]
    assert (
        choose_action((a, b), override_id="a", override_reason="new evidence").selected.action == a
    )
    with pytest.raises(ValueError):
        choose_action((a, b), override_id="a", override_reason=" ")
    with pytest.raises(ValueError):
        choose_action((a, b, c), override_id="c", override_reason="prefer it")
    assert choose_action((c,)) is None
