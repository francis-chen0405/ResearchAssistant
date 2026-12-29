"""Offline native V3 preference migration and concurrent edits."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from researchassistant.platform_support.desktop_settings import (
    CitationProvider,
    V3InterfaceSettings,
    V3PreferenceConflict,
    read_provider_preferences,
    read_v3_preferences,
    update_v3_preferences,
)
from researchassistant.providers.llm import ModelAlias


def test_defaults_and_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "preferences.json"
    initial = read_v3_preferences(path)
    assert not path.exists()
    assert initial.interface.stageModels.scout == ModelAlias.GPT_6_LUNA_HIGH
    changed = initial.interface.model_copy(update={"semanticRetrieval": False})
    saved = update_v3_preferences(path=path, interface=changed)
    assert saved.interface.revision == 1
    assert read_v3_preferences(path) == saved


def test_v2_migration_preserves_choices_and_file(tmp_path: Path) -> None:
    path = tmp_path / "preferences.json"
    original = (
        '{"version":1,"interface":{"modelProfile":"standard-2026-09",'
        '"stageModels":{"planner":"gpt-5.6-luna-high",'
        '"gap_analysis":"mimo-v2.6-pro","analyst":"gpt-6-sol-high"},'
        '"useExa":false,"useOpenAlex":true},'
        '"provider_settings":{"LUNA_MODEL":"gpt-5.6-luna"}}'
    )
    path.write_text(original, encoding="utf-8")
    loaded = read_v3_preferences(path)
    assert path.read_text(encoding="utf-8") == original
    assert loaded.interface.stageModels.planner == ModelAlias.GPT_5_6_LUNA_HIGH
    assert loaded.interface.stageModels.research_director == ModelAlias.MIMO_V26_PRO
    assert loaded.interface.stageModels.analyst == ModelAlias.GPT_6_SOL_HIGH
    with pytest.raises(ValidationError, match="replacement"):
        update_v3_preferences(path=path, interface=loaded.interface)
    assert path.read_text(encoding="utf-8") == original
    replacements = loaded.interface.stageModels.model_dump(mode="json")
    replacements["planner"] = "gpt-6-luna-high"
    replacements["analyst"] = "gpt-6.3-astra-max"
    interface = V3InterfaceSettings.model_validate(
        {**loaded.interface.model_dump(mode="json"), "stageModels": replacements}
    )
    saved = update_v3_preferences(path=path, interface=interface)
    assert saved.provider_settings == {"LUNA_MODEL": "gpt-5.6-luna"}
    assert saved.interface.useOpenAlex and not saved.interface.useExa
    assert read_v3_preferences(path) == saved


def test_older_v3_save_without_serper_scholar_loads_without_rewriting(tmp_path: Path) -> None:
    path = tmp_path / "preferences.json"
    interface = V3InterfaceSettings(
        maxCost="0.75",
        maxCalls=42,
        useExa=False,
        useOpenAlex=True,
        revision=3,
    ).model_dump(mode="json")
    del interface["useSerperScholar"]
    payload = {"version": 1, "interface": interface, "provider_settings": {}}
    original = json.dumps(payload)
    path.write_text(original, encoding="utf-8")
    for loaded in (read_v3_preferences(path), read_provider_preferences(path)):
        assert loaded.interface.useSerperScholar is False
        assert loaded.interface.maxCost == "0.75"
        assert loaded.interface.maxCalls == 42
        assert loaded.interface.revision == 3
        assert not loaded.interface.useExa and loaded.interface.useOpenAlex
    assert path.read_text(encoding="utf-8") == original

    # Direct saves still require every current field.
    with pytest.raises(ValueError, match="complete"):
        V3InterfaceSettings.model_validate(interface).require_complete_save()
    for invalid in (
        {**interface, "maxCost": "21"},
        {k: v for k, v in interface.items() if k != "maxCalls"},
    ):
        path.write_text(json.dumps({**payload, "interface": invalid}), encoding="utf-8")
        with pytest.raises(ValueError):
            read_v3_preferences(path)


def test_stale_write_does_not_replace_newer_edit(tmp_path: Path) -> None:
    path = tmp_path / "preferences.json"
    first = read_v3_preferences(path).interface
    second = read_v3_preferences(path).interface
    saved = update_v3_preferences(path=path, interface=first.model_copy(update={"useExa": False}))
    before = path.read_bytes()
    with pytest.raises(V3PreferenceConflict):
        update_v3_preferences(path=path, interface=second)
    assert path.read_bytes() == before
    assert read_v3_preferences(path) == saved


def test_citation_opt_ins_are_independent_and_gated() -> None:
    settings = V3InterfaceSettings(
        seedExpansionEnabled=False,
        useExa=True,
        useSerper=True,
        useOpenAlex=False,
        citationProviders=(CitationProvider.OPENALEX,),
    )
    assert settings.active_citation_providers() == ()
    enabled = settings.model_copy(update={"seedExpansionEnabled": True})
    assert enabled.active_citation_providers() == (CitationProvider.OPENALEX,)
    with pytest.raises(ValidationError, match="unique"):
        V3InterfaceSettings(citationProviders=(CitationProvider.OPENALEX,) * 2)
    with pytest.raises(ValidationError):
        V3InterfaceSettings(semanticRetrieval="true")
    with pytest.raises(ValidationError):
        V3InterfaceSettings(revision=True)
