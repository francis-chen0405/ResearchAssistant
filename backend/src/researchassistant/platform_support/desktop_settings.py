"""Typed non-secret preferences with atomic writes and process exclusion."""

from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import Field, StrictBool, field_validator

from researchassistant.contracts.model_contracts import ProviderRequestLimits
from researchassistant.contracts.models import StrictModel
from researchassistant.contracts.research_policy import V2_MAX_TOTAL_TOKENS, V3_MAX_TOTAL_TOKENS
from researchassistant.platform_support.desktop_paths import application_data_dir
from researchassistant.platform_support.file_lock import FileLock
from researchassistant.providers.model_choices import (
    CONFIGURABLE_PROFILE_ID,
    DEFAULT_STAGE_MODELS,
    StageModelSelections,
    V3SavedStageModels,
    V3StageModelSelections,
)
from researchassistant.providers.model_profiles import ProfileId


class InterfaceSettings(StrictModel):
    modelProfile: ProfileId = CONFIGURABLE_PROFILE_ID
    stageModels: StageModelSelections = DEFAULT_STAGE_MODELS
    dbPath: str = ""
    maxTokens: int = Field(default=V2_MAX_TOTAL_TOKENS, ge=1, le=V2_MAX_TOTAL_TOKENS)
    maxCost: str = Field(default="0.20", pattern=r"^\d+(?:\.\d+)?$")
    maxCalls: int = Field(default=160, ge=1, le=160)
    supportEnabled: bool = True
    challengeEnabled: bool = False
    sourceTarget: Literal[5, 10, 15, 20, 30] = 10
    providerRequestLimits: ProviderRequestLimits = Field(default_factory=dict)
    metadataDepth: Literal[10, 20, 30, 50] = 30
    seedExpansionEnabled: StrictBool = True
    scholarlySearchMode: Literal["lexical", "semantic", "auto"] = "lexical"
    useSerpSearch: bool = True
    useExa: bool = True
    useOpenAlex: bool = True
    useArxiv: bool = False
    usePubmed: bool = False
    useBrave: bool = False
    useSerper: bool = False
    useSerperScholar: bool = False
    useCrossref: bool = True

    @field_validator("maxCost")
    @classmethod
    def validate_max_cost(cls, value: str) -> str:
        try:
            amount = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("maxCost must be a decimal amount") from exc
        if amount <= 0 or amount > Decimal("20.00"):
            raise ValueError("maxCost must be greater than $0 and at most $20.00")
        return value


SETTING_NAMES = frozenset(
    {
        "LUNA_BASE_URL",
        "LUNA_MODEL",
        "MIMO_V25_INPUT_USD_PER_TOKEN",
        "MIMO_V25_OUTPUT_USD_PER_TOKEN",
        "LUNA_INPUT_USD_PER_TOKEN",
        "LUNA_OUTPUT_USD_PER_TOKEN",
    }
)

_MIGRATED_STAGE_MODEL_CHOICES = {
    "gpt-5.6-luna-high": "gpt-6-luna-high",
    "gpt-5.6-luna-xhigh": "gpt-6-luna-xhigh",
}


class Preferences(StrictModel):
    version: Literal[1] = 1
    interface: InterfaceSettings = InterfaceSettings()
    provider_settings: dict[str, str] = Field(default_factory=dict)

    @field_validator("provider_settings")
    @classmethod
    def allow_only_settings(cls, value: dict[str, str]) -> dict[str, str]:
        if value.keys() - SETTING_NAMES:
            raise ValueError("Only non-secret provider settings may be persisted")
        return value


def read_preferences(path: Path | None = None) -> Preferences:
    path = path or application_data_dir() / "preferences.json"
    if not path.exists():
        return Preferences()
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    return _legacy_preferences_from_payload(payload)


def _legacy_preferences_from_payload(payload: object) -> Preferences:
    if isinstance(payload, dict):
        interface = payload.get("interface")
        if isinstance(interface, dict):
            stage_models = interface.get("stageModels")
            if isinstance(stage_models, dict):
                interface["stageModels"] = {
                    stage: _MIGRATED_STAGE_MODEL_CHOICES.get(choice, choice)
                    if isinstance(choice, str)
                    else choice
                    for stage, choice in stage_models.items()
                }
    preferences = Preferences.model_validate(payload)
    if preferences.interface.modelProfile == "standard-2026-09":
        migrated_interface = preferences.interface.model_copy(
            update={"modelProfile": CONFIGURABLE_PROFILE_ID}
        )
        return preferences.model_copy(update={"interface": migrated_interface})
    return preferences


def update_preferences(
    *,
    interface: InterfaceSettings | None = None,
    provider_settings: dict[str, str] | None = None,
    path: Path | None = None,
) -> Preferences:
    path = path or application_data_dir() / "preferences.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = FileLock(path.with_suffix(".lock"))
    if not lock.acquire(blocking=True):
        raise RuntimeError("Preferences are busy in another process")
    try:
        previous = read_preferences(path)
        result = Preferences(
            interface=interface if interface is not None else previous.interface,
            provider_settings={**previous.provider_settings, **(provider_settings or {})},
        )
        _write_preferences(path, result)
        return result
    finally:
        lock.release()


def _write_preferences(path: Path, preferences: Preferences | V3Preferences) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(preferences.model_dump_json(indent=2))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class CitationProvider(StrEnum):
    CROSSREF = "crossref"
    OPENALEX = "openalex"
    SEMANTIC_SCHOLAR = "semantic_scholar"
    OPENCITATIONS = "opencitations"
    PUBMED_PMC = "pubmed_pmc"


class V3InterfaceSettings(InterfaceSettings):
    maxTokens: int = Field(default=V3_MAX_TOTAL_TOKENS, ge=1, le=V3_MAX_TOTAL_TOKENS)
    modelProfile: Literal["configurable-2026-09"] = CONFIGURABLE_PROFILE_ID
    stageModels: V3SavedStageModels = Field(default_factory=V3SavedStageModels)
    settingsVersion: Literal["research-settings-1"] = "research-settings-1"
    semanticRetrieval: StrictBool = True
    firecrawlMaxCostUsd: str = Field(default="0", pattern=r"^\d+(?:\.\d+)?$")

    @field_validator("firecrawlMaxCostUsd")
    @classmethod
    def validate_firecrawl_cost(cls, value: str) -> str:
        if Decimal(value) > Decimal("20"):
            raise ValueError("Firecrawl estimated run budget must be at most $20")
        return value

    citationProviders: tuple[CitationProvider, ...] = ()
    revision: int = Field(default=0, ge=0, strict=True)

    @field_validator("citationProviders")
    @classmethod
    def unique_citation_providers(
        cls, value: tuple[CitationProvider, ...]
    ) -> tuple[CitationProvider, ...]:
        if len(value) != len(set(value)):
            raise ValueError("Citation providers must be unique")
        return value

    def require_complete_save(self) -> None:
        if self.model_fields_set != set(type(self).model_fields) or (
            self.stageModels.model_fields_set != set(type(self.stageModels).model_fields)
        ):
            raise ValueError("Save a complete, current set of preferences.")

    def active_citation_providers(self) -> tuple[CitationProvider, ...]:
        """Keep saved opt-ins while the overarching expansion switch is off."""
        return self.citationProviders if self.seedExpansionEnabled else ()


class V3Preferences(StrictModel):
    version: Literal[1] = 1
    interface: V3InterfaceSettings = Field(default_factory=V3InterfaceSettings)
    provider_settings: dict[str, str] = Field(default_factory=dict)

    @field_validator("provider_settings")
    @classmethod
    def allow_only_settings(cls, value: dict[str, str]) -> dict[str, str]:
        return Preferences.allow_only_settings(value)


class V3PreferenceConflict(ValueError):
    """Another save changed preferences since this version was read."""


def read_v3_preferences(path: Path) -> V3Preferences:
    """Read V3 or decode older preferences without rewriting the file."""
    if not path.exists():
        return V3Preferences()
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    return _v3_preferences_from_payload(payload)


def _v3_preferences_from_payload(payload: object) -> V3Preferences:
    if isinstance(payload, dict) and isinstance(payload.get("interface"), dict):
        interface = payload["interface"]
        if "settingsVersion" in interface and (
            set(V3InterfaceSettings.model_fields) - set(interface) == {"useSerperScholar"}
        ):
            # Earlier V3 saves predate the independent Serper Scholar switch.
            # Decode its historical default in memory and leave the file untouched.
            interface = {**interface, "useSerperScholar": False}
            payload = {**payload, "interface": interface}
        if (
            "settingsVersion" not in interface
            and interface.get("modelProfile") == "standard-2026-09"
        ):
            interface["modelProfile"] = CONFIGURABLE_PROFILE_ID
    result = V3Preferences.model_validate(payload)
    if "settingsVersion" in result.interface.model_fields_set:
        result.interface.require_complete_save()
    return result


def read_provider_preferences(path: Path | None = None) -> Preferences | V3Preferences:
    """Read the stored format without converting legacy preferences on disk."""
    path = path or application_data_dir() / "preferences.json"
    if not path.exists():
        return Preferences()
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        interface = payload.get("interface")
        if isinstance(interface, dict) and "settingsVersion" in interface:
            return _v3_preferences_from_payload(payload)
    return _legacy_preferences_from_payload(payload)


def update_provider_settings(
    provider_settings: dict[str, str], *, path: Path | None = None
) -> Preferences | V3Preferences:
    """Merge non-secret provider settings while preserving the stored format and revision."""
    path = path or application_data_dir() / "preferences.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = FileLock(path.with_suffix(".lock"))
    if not lock.acquire(blocking=True):
        raise RuntimeError("Preferences are busy in another process")
    try:
        previous = read_provider_preferences(path)
        merged = {**previous.provider_settings, **provider_settings}
        if isinstance(previous, V3Preferences):
            result: Preferences | V3Preferences = V3Preferences(
                interface=previous.interface, provider_settings=merged
            )
        else:
            result = Preferences(interface=previous.interface, provider_settings=merged)
        _write_preferences(path, result)
        return result
    finally:
        lock.release()


def update_v3_preferences(*, path: Path, interface: V3InterfaceSettings) -> V3Preferences:
    """Compare and replace under the same process lock used by V2 settings."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = FileLock(path.with_suffix(".lock"))
    if not lock.acquire(blocking=True):
        raise RuntimeError("Preferences are busy in another process")
    try:
        previous = read_v3_preferences(path)
        if interface.revision != previous.interface.revision:
            raise V3PreferenceConflict("Preferences changed; reload before saving")
        V3StageModelSelections.model_validate(interface.stageModels.model_dump(mode="json"))
        result = V3Preferences(
            interface=interface.model_copy(update={"revision": interface.revision + 1}),
            provider_settings=previous.provider_settings,
        )
        _write_preferences(path, result)
        return result
    finally:
        lock.release()
