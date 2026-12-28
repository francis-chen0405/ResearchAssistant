"""Versioned internal model catalog and the compatible fresh-v2 choices."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Literal

from pydantic import AliasChoices, ConfigDict, Field, field_validator

from researchassistant.contracts.models import StrictModel
from researchassistant.providers.llm import LLMStage, ModelAlias

CONFIGURABLE_PROFILE_ID = "configurable-2026-09"


class ModelChoice(StrEnum):
    GPT_6_LUNA_HIGH = "gpt-6-luna-high"
    GPT_6_LUNA_XHIGH = "gpt-6-luna-xhigh"
    MIMO_V26_PRO = "mimo-v2.6-pro"
    MIMO_V26_FLASH = "mimo-v2.6-flash"
    GPT_6_SOL_HIGH = "gpt-6-sol-high"
    GPT_5_6_TERRA_HIGH = "gpt-5.6-terra-high"


class StageModelSelections(StrictModel):
    """One immutable model choice for every active fresh-v2 model stage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planner: ModelChoice = ModelChoice.GPT_6_LUNA_XHIGH
    scout: ModelChoice = ModelChoice.GPT_6_LUNA_HIGH
    gap_analysis: ModelChoice = ModelChoice.GPT_6_LUNA_XHIGH
    search_agent: ModelChoice = ModelChoice.GPT_6_LUNA_XHIGH
    source_selection: ModelChoice = ModelChoice.GPT_6_LUNA_XHIGH
    extractor: ModelChoice = ModelChoice.GPT_6_LUNA_HIGH
    analyst: ModelChoice = ModelChoice.GPT_6_LUNA_XHIGH

    def for_stage(self, stage: LLMStage) -> ModelChoice:
        if stage in (LLMStage.REVIEWER, LLMStage.SYNTHESIZER):
            raise ValueError(f"{stage.value} is not an active fresh-v2 model stage")
        return getattr(self, stage.value)


DEFAULT_STAGE_MODELS = StageModelSelections()
ACTIVE_MODEL_STAGES = (
    LLMStage.PLANNER,
    LLMStage.SCOUT,
    LLMStage.GAP_ANALYSIS,
    LLMStage.SEARCH_AGENT,
    LLMStage.SOURCE_SELECTION,
    LLMStage.EXTRACTOR,
    LLMStage.ANALYST,
)


class ModelOption(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ModelChoice
    label: str
    provider: Literal["openai", "mimo"]
    model: str
    reasoning_effort: Literal["high", "xhigh"] | None = None
    input_per_million: Decimal
    cached_input_per_million: Decimal
    output_per_million: Decimal
    input_cap_per_million: Decimal
    output_cap_per_million: Decimal


MODEL_OPTIONS = (
    ModelOption(
        id=ModelChoice.GPT_6_LUNA_HIGH,
        label="GPT-6 Luna · High",
        provider="openai",
        model="gpt-6-luna",
        reasoning_effort="high",
        input_per_million=Decimal("0.10"),
        cached_input_per_million=Decimal("0.01"),
        output_per_million=Decimal("0.50"),
        input_cap_per_million=Decimal("0.25"),
        output_cap_per_million=Decimal("0.75"),
    ),
    ModelOption(
        id=ModelChoice.GPT_6_LUNA_XHIGH,
        label="GPT-6 Luna · XHigh",
        provider="openai",
        model="gpt-6-luna",
        reasoning_effort="xhigh",
        input_per_million=Decimal("0.10"),
        cached_input_per_million=Decimal("0.01"),
        output_per_million=Decimal("0.50"),
        input_cap_per_million=Decimal("0.25"),
        output_cap_per_million=Decimal("0.75"),
    ),
    ModelOption(
        id=ModelChoice.MIMO_V26_PRO,
        label="MiMo v2.6 Pro",
        provider="mimo",
        model="mimo-v2.6-pro",
        input_per_million=Decimal("0.435"),
        cached_input_per_million=Decimal("0.0036"),
        output_per_million=Decimal("0.87"),
        input_cap_per_million=Decimal("0.50"),
        output_cap_per_million=Decimal("1.00"),
    ),
    ModelOption(
        id=ModelChoice.MIMO_V26_FLASH,
        label="MiMo v2.6 Flash",
        provider="mimo",
        model="mimo-v2.6-flash",
        input_per_million=Decimal("0.14"),
        cached_input_per_million=Decimal("0.0028"),
        output_per_million=Decimal("0.28"),
        input_cap_per_million=Decimal("0.15"),
        output_cap_per_million=Decimal("0.30"),
    ),
    ModelOption(
        id=ModelChoice.GPT_6_SOL_HIGH,
        label="GPT-6 Sol · High",
        provider="openai",
        model="gpt-6-sol",
        reasoning_effort="high",
        input_per_million=Decimal("2.00"),
        cached_input_per_million=Decimal("0.20"),
        output_per_million=Decimal("10.00"),
        input_cap_per_million=Decimal("5.00"),
        output_cap_per_million=Decimal("15.00"),
    ),
    ModelOption(
        id=ModelChoice.GPT_5_6_TERRA_HIGH,
        label="GPT-5.6 Terra · High",
        provider="openai",
        model="gpt-5.6-terra",
        reasoning_effort="high",
        input_per_million=Decimal("2.00"),
        cached_input_per_million=Decimal("0.20"),
        output_per_million=Decimal("12.00"),
        input_cap_per_million=Decimal("5.00"),
        output_cap_per_million=Decimal("18.00"),
    ),
)


class ModelOptionsPayload(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    choices: tuple[ModelOption, ...]
    defaults: StageModelSelections


def model_options_payload() -> ModelOptionsPayload:
    return ModelOptionsPayload(choices=MODEL_OPTIONS, defaults=DEFAULT_STAGE_MODELS)


def option_for(choice: ModelChoice) -> ModelOption:
    for option in MODEL_OPTIONS:
        if option.id is choice:
            return option
    raise ValueError(f"unsupported model choice: {choice.value}")


def completion_limit_for(stage: LLMStage) -> int:
    if stage is LLMStage.SCOUT:
        return 4096
    if stage in (LLMStage.GAP_ANALYSIS, LLMStage.ANALYST, LLMStage.SYNTHESIZER):
        return 16384
    if stage is LLMStage.REVIEWER:
        return 8192
    if stage in ACTIVE_MODEL_STAGES:
        return 8192
    raise ValueError(f"{stage.value} is not an active fresh-v2 model stage")


# This catalog is selected by composition, never by an incoming profile string.
V3_CATALOG_VERSION = "research-models-2026-12-v1"
V3_PRICE_VERSION = "standard-text-2026-12-12"
ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max"]
V3_EFFORTS: tuple[ReasoningEffort, ...] = ("low", "medium", "high", "xhigh", "max")


class V3ModelOption(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ModelAlias
    label: str
    provider: Literal["openai", "mimo"]
    model: str
    reasoning_effort: ReasoningEffort | None
    fixed_thinking: bool
    base_url: str
    endpoint: Literal["/chat/completions"] = "/chat/completions"
    json_mode: Literal["json_object", "json_schema"] = "json_object"
    context_window: int
    max_input_tokens: int
    max_output_tokens: int = 128_000
    input_per_million: Decimal
    cached_input_per_million: Decimal
    output_per_million: Decimal
    input_cap_per_million: Decimal
    output_cap_per_million: Decimal
    price_version: str = V3_PRICE_VERSION
    catalog_version: str = V3_CATALOG_VERSION
    unavailable_reason: str | None = None

    @property
    def adapter_identity(self) -> str:
        digest = sha256(self.model_dump_json().encode()).hexdigest()
        return f"{self.catalog_version}:{self.price_version}:{digest}"


def _v3_catalog() -> tuple[V3ModelOption, ...]:
    options: list[V3ModelOption] = []
    for model, label, ordinary, cached, output in (
        ("gpt-6-luna", "GPT-6 Luna", "0.10", "0.01", "0.50"),
        ("gpt-6.1-terra", "GPT-6.1 Terra", "1", "0.05", "5"),
        ("gpt-6.2-sol", "GPT-6.2 Sol", "2", "0.10", "10"),
        ("gpt-6.3-astra", "GPT-6.3 Astra", "8", "0.40", "40"),
    ):
        for effort in V3_EFFORTS:
            options.append(
                V3ModelOption(
                    id=ModelAlias(f"{model}-{effort}"),
                    label=label,
                    provider="openai",
                    model=model,
                    reasoning_effort=effort,
                    fixed_thinking=False,
                    base_url="https://api.openai.com/v1",
                    context_window=1_050_000,
                    max_input_tokens=922_000
                    if model in ("gpt-6.2-sol", "gpt-6.3-astra")
                    else 1_050_000,
                    input_per_million=Decimal(ordinary),
                    cached_input_per_million=Decimal(cached),
                    output_per_million=Decimal(output),
                    input_cap_per_million=Decimal(ordinary) * Decimal("2.5"),
                    output_cap_per_million=Decimal(output) * Decimal("1.5"),
                )
            )
    for option in MODEL_OPTIONS:
        if option.provider == "mimo":
            options.append(
                V3ModelOption(
                    **option.model_dump(exclude={"id"}),
                    id=ModelAlias(option.id.value),
                    fixed_thinking=True,
                    base_url="https://api.xiaomimimo.com/v1",
                    context_window=1_000_000,
                    max_input_tokens=1_000_000,
                )
            )
    return tuple(options)


V3_MODEL_OPTIONS = _v3_catalog()
V3_RETIRED: dict[ModelAlias, ReasoningEffort] = {
    ModelAlias.GPT_6_SOL_HIGH: "high",
    ModelAlias.GPT_5_6_TERRA_HIGH: "high",
    ModelAlias.GPT_5_6_LUNA_HIGH: "high",
    ModelAlias.GPT_5_6_LUNA_XHIGH: "xhigh",
}


def v3_option_for(alias: ModelAlias) -> V3ModelOption:
    for option in V3_MODEL_OPTIONS:
        if option.id is alias:
            if option.unavailable_reason:
                raise ValueError(option.unavailable_reason)
            return option
    raise ValueError("Retired or unsupported model. Choose a replacement for this stage.")


def v3_stage_key(stage: LLMStage) -> str:
    if stage not in (*ACTIVE_MODEL_STAGES, LLMStage.SYNTHESIZER, LLMStage.REVIEWER):
        raise ValueError("Not an active model stage")
    return "research_director" if stage is LLMStage.GAP_ANALYSIS else stage.value


class V3SavedStageModels(StrictModel):
    """Only the preference reader may hold retired choices pending a deliberate edit."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    planner: ModelAlias = ModelAlias.GPT_6_LUNA_XHIGH
    scout: ModelAlias = ModelAlias.GPT_6_LUNA_HIGH
    research_director: ModelAlias = Field(
        default=ModelAlias.GPT_6_LUNA_XHIGH,
        validation_alias=AliasChoices("research_director", "gap_analysis"),
    )
    search_agent: ModelAlias = ModelAlias.GPT_6_LUNA_XHIGH
    source_selection: ModelAlias = ModelAlias.GPT_6_LUNA_XHIGH
    extractor: ModelAlias = ModelAlias.GPT_6_LUNA_HIGH
    analyst: ModelAlias = ModelAlias.GPT_6_LUNA_XHIGH

    @field_validator("*")
    @classmethod
    def known_model(cls, value: ModelAlias) -> ModelAlias:
        if value not in V3_RETIRED and not any(o.id is value for o in V3_MODEL_OPTIONS):
            raise ValueError("Unknown saved model pair")
        return value

    def for_stage(self, stage: LLMStage) -> ModelAlias:
        if stage is LLMStage.SYNTHESIZER:
            return self.analyst
        if stage is LLMStage.REVIEWER:
            return self.research_director
        return getattr(self, v3_stage_key(stage))


class V3StageModelSelections(V3SavedStageModels):
    """Fresh routes must resolve every pair, including inherited Gap Analysis."""

    @field_validator("*")
    @classmethod
    def active_model(cls, value: ModelAlias) -> ModelAlias:
        return v3_option_for(value).id
