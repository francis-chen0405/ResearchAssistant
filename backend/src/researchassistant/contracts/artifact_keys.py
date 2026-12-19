"""Stable persisted stage keys shared by execution and readers."""

from typing import Literal

V2_ACQUISITION_PROBE_ARTIFACT_KEY = "phase-5-acquisition-probe"


def discovery_round_keys(round_number: int) -> tuple[str, str]:
    if type(round_number) is not int or not 1 <= round_number <= 4:
        raise ValueError("invalid V2 discovery round")
    if round_number == 1:
        return "phase-4-discovery-scout", "phase-5-acquisition-probe"
    if round_number == 4:
        return (
            "post-phase-13-round-4-discovery-scout-v1",
            "post-phase-13-round-4-acquisition-probe-v1",
        )
    return (
        f"phase-7-round-{round_number}-discovery-scout",
        f"phase-7-round-{round_number}-acquisition-probe",
    )


RoundFamily = Literal["researchassistant-v2", "researchassistant-v3"]
V3RoundStage = Literal["discovery", "acquisition", "selection", "provider-accounting"]


def versioned_discovery_round_keys(family: RoundFamily, round_number: int) -> tuple[str, str]:
    """Dispatch discovery keys without changing the historical V2 key function."""
    if family not in ("researchassistant-v2", "researchassistant-v3"):
        raise ValueError("unrecognized research family")
    maximum = 4 if family == "researchassistant-v2" else 6
    if type(round_number) is not int or not 1 <= round_number <= maximum:
        raise ValueError(f"research round must be an integer between 1 and {maximum}")
    if family == "researchassistant-v2":
        return discovery_round_keys(round_number)
    return (
        v3_round_stage_key(family, round_number, "discovery"),
        v3_round_stage_key(family, round_number, "acquisition"),
    )


def v3_round_stage_key(family: RoundFamily, round_number: int, stage: V3RoundStage) -> str:
    """Return a fresh-family key; V2 selection/accounting are not round-keyed."""
    if family != "researchassistant-v3":
        raise ValueError("round stage keys require the V3 research family")
    if type(round_number) is not int or not 1 <= round_number <= 6:
        raise ValueError("V3 research round must be an integer between 1 and 6")
    if stage not in ("discovery", "acquisition", "selection", "provider-accounting"):
        raise ValueError("unrecognized V3 round stage")
    return f"researchassistant-v3-round-{round_number}-{stage}-v1"


PHASE9_POST_FILTER_VERSION = "mlp4-expanded-retrieval-yield-v1"
PHASE9_LEDGER_ID_VERSION = "phase9-provider-ledger-id-v1"
PHASE9_RESEARCHERS_ARTIFACT = "phase9-researchers"
PHASE9_ANALYSIS_ARTIFACT = "phase9-analysis-ledger"
PHASE9_PLANNER_CHECKPOINT = "planner"
PHASE9_RESEARCHERS_CHECKPOINT = "researchers"
PHASE9_ANALYSIS_CHECKPOINT = "analysis-ledger"
PHASE9_SYNTHESIS_CHECKPOINT = "synthesis"
PHASE9_VALIDATION_CHECKPOINT = "validation-release"
MVP10_TARGETED_PLANNER_CHECKPOINT = "mvp10-targeted-planner"
MVP10_TARGETED_RESEARCHERS_CHECKPOINT = "mvp10-targeted-researchers"
MVP10_TARGETED_ANALYSIS_CHECKPOINT = "mvp10-targeted-analysis"
MVP10_TARGETED_PLANNER_ARTIFACT = "mvp10-targeted-planner"
MVP10_TARGETED_RESEARCHERS_ARTIFACT = "mvp10-targeted-researchers"
MVP10_TARGETED_ANALYSIS_ARTIFACT = "mvp10-targeted-analysis"
MVP11_ROUND_TWO_PLANNER_CHECKPOINT = "mvp11-round-two-planner"
MVP11_ROUND_TWO_RESEARCHERS_CHECKPOINT = "mvp11-round-two-researchers"
MVP11_ROUND_TWO_ANALYSIS_CHECKPOINT = "mvp11-round-two-analysis"
MVP11_ROUND_THREE_PLANNER_CHECKPOINT = "mvp11-round-three-planner"
MVP11_ROUND_THREE_RESEARCHERS_CHECKPOINT = "mvp11-round-three-researchers"
MVP11_ROUND_THREE_ANALYSIS_CHECKPOINT = "mvp11-round-three-analysis"
