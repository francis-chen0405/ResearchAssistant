"""Fresh round keys and shared caps without changing historical keys."""

import pytest
from pydantic import ValidationError

from researchassistant.contracts.artifact_keys import (
    discovery_round_keys,
    v3_round_stage_key,
    versioned_discovery_round_keys,
)
from researchassistant.contracts.v3_rounds import V3RoundLimits, V3RoundSummary, V3RunRoundSummary


def summary(number: int, **changes: int) -> V3RoundSummary:
    return V3RoundSummary(
        **(
            {
                "round_number": number,
                "raw_results": 0,
                "new_survivors": 0,
                "selection_input_tokens": 0,
                "physical_calls": 0,
                "model_tokens": 0,
            }
            | changes
        )
    )


def test_explicit_dispatch_preserves_existing_keys_and_isolates_v3() -> None:
    for number in range(1, 5):
        expected = discovery_round_keys(number)
        assert versioned_discovery_round_keys("researchassistant-v2", number) == expected
    assert versioned_discovery_round_keys("researchassistant-v2", 4) == (
        "post-phase-13-round-4-discovery-scout-v1",
        "post-phase-13-round-4-acquisition-probe-v1",
    )
    keys = {
        v3_round_stage_key("researchassistant-v3", number, stage)
        for number in range(1, 7)
        for stage in ("discovery", "acquisition", "selection", "provider-accounting")
    }
    assert len(keys) == 24
    assert versioned_discovery_round_keys("researchassistant-v3", 6) == (
        "researchassistant-v3-round-6-discovery-v1",
        "researchassistant-v3-round-6-acquisition-v1",
    )


@pytest.mark.parametrize("number", [0, 5, 7, True, 1.0])
def test_v2_rejects_invalid_rounds(number: int) -> None:
    with pytest.raises(ValueError):
        versioned_discovery_round_keys("researchassistant-v2", number)


@pytest.mark.parametrize("number", [0, 7, True, 1.0])
def test_v3_rejects_invalid_rounds(number: int) -> None:
    with pytest.raises(ValueError):
        versioned_discovery_round_keys("researchassistant-v3", number)
    with pytest.raises(ValidationError):
        summary(number)


def test_unknown_family_and_stage_fail_closed() -> None:
    with pytest.raises(ValueError):
        versioned_discovery_round_keys("researchassistant-v2-phase-1", 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        v3_round_stage_key("researchassistant-v2", 1, "discovery")
    with pytest.raises(ValueError):
        v3_round_stage_key("researchassistant-v3", 1, "other")  # type: ignore[arg-type]


def test_six_rounds_share_limits_and_each_selection_input_has_its_own_cap() -> None:
    rounds = tuple(
        summary(n, raw_results=100, new_survivors=40, selection_input_tokens=24000)
        for n in range(1, 7)
    )
    result = V3RunRoundSummary(limits=V3RoundLimits(), rounds=rounds)
    assert V3RunRoundSummary.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        V3RunRoundSummary(
            limits=V3RoundLimits(), rounds=rounds[:-1] + (summary(6, new_survivors=41),)
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [("raw_results", 301), ("selection_input_tokens", 24001)],
)
def test_round_limits(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        V3RunRoundSummary(limits=V3RoundLimits(), rounds=(summary(6, **{field: value}),))


@pytest.mark.parametrize(
    ("field", "value"),
    [("raw_results", 201), ("physical_calls", 81), ("model_tokens", 2500001)],
)
def test_run_totals_across_rounds(field: str, value: int) -> None:
    values = (200, 200, 200, 200, value) if field == "raw_results" else (value - 1, value)
    with pytest.raises(ValidationError):
        V3RunRoundSummary(
            limits=V3RoundLimits(),
            rounds=tuple(summary(n, **{field: count}) for n, count in enumerate(values, 1)),
        )


def test_lower_limits_and_duplicate_rounds_are_enforced() -> None:
    with pytest.raises(ValidationError):
        V3RunRoundSummary(
            limits=V3RoundLimits(survivors_per_run=10),
            rounds=(summary(1, new_survivors=6), summary(6, new_survivors=5)),
        )
    with pytest.raises(ValidationError):
        V3RunRoundSummary(limits=V3RoundLimits(), rounds=(summary(1), summary(1)))
