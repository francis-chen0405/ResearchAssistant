"""Credential settings migration using a disposable preferences file and fake vault."""

from pathlib import Path

import pytest

from researchassistant.platform_support import credential_store, desktop_settings


@pytest.mark.parametrize("v3", [False, True])
def test_credentials_preserve_preferences_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, v3: bool
) -> None:
    path = tmp_path / "preferences.json"
    if v3:
        preferences = desktop_settings.V3Preferences(
            interface=desktop_settings.V3InterfaceSettings(revision=7),
            provider_settings={"LUNA_MODEL": "saved-model"},
        )
    else:
        preferences = desktop_settings.Preferences(provider_settings={"LUNA_MODEL": "saved-model"})
    path.write_text(preferences.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(desktop_settings, "application_data_dir", lambda: tmp_path)
    monkeypatch.setattr(credential_store, "_keychain_available", lambda: True)
    vault = {
        "MIMO_API_KEY": "fake-secret",
        "LUNA_MODEL": "old-model",
        "LUNA_BASE_URL": "https://example.org",
    }
    monkeypatch.setattr(credential_store, "_read_secret", vault.get)
    monkeypatch.setattr(credential_store, "_write_keychain_secret", vault.__setitem__)

    credentials = credential_store.load_saved_credentials()
    assert credentials is not None
    assert credentials.luna_model == "saved-model"
    assert credentials.luna_base_url == "https://example.org"
    credential_store.save_credentials(credential_store.ProviderCredentials(luna_model="new-model"))
    saved = desktop_settings.read_provider_preferences(path)
    assert isinstance(saved, desktop_settings.V3Preferences) == v3
    assert saved.provider_settings == {
        "LUNA_MODEL": "new-model",
        "LUNA_BASE_URL": "https://example.org",
    }
    if isinstance(saved, desktop_settings.V3Preferences):
        assert saved.interface.revision == 7
    assert "fake-secret" not in path.read_text(encoding="utf-8")
