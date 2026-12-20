"""CLI configuration diagnostics expose safe labels without rejected secret values."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from researchassistant.contracts.models import ResearchControls
from researchassistant.providers.config import ProviderConfigurationError
from researchassistant.providers.v2_factory import V2ProductionFactoryConfig
from researchassistant.runtime.cli import (
    CLIExitCode,
    _build_parser,
    _configuration_validation_message,
    _run_live_command,
)


def test_fresh_cli_uses_current_product_defaults_without_starting_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "never-created.sqlite3"
    args = _build_parser().parse_args(
        ["run", "A generated public claim.", "--db-path", str(path), "--max-tokens", "1000"]
    )
    seen: list[ResearchControls] = []

    def capture_config(
        cls: type[V2ProductionFactoryConfig], environment: object, **kwargs: object
    ) -> V2ProductionFactoryConfig:
        controls = kwargs["research_controls"]
        assert isinstance(controls, ResearchControls)
        seen.append(controls)
        raise ProviderConfigurationError("offline test stop before provider setup")

    monkeypatch.setattr(V2ProductionFactoryConfig, "from_environment", classmethod(capture_config))
    result = _run_live_command(
        args,
        environment={},
        legacy_runner=None,
        identity_provider=lambda: "offline-probe",
    )

    assert result is CLIExitCode.CONFIGURATION_ERROR
    assert len(seen) == 1
    assert seen[0].metadata_depth == 30
    assert seen[0].sources_per_stance_per_round == 10
    assert not path.exists()


@pytest.mark.parametrize(
    "url",
    [
        "http://u:probe-secret@localhost",
        "http://localhost?api_key=probe-secret",
        "http://localhost/#probe-secret",
    ],
)
def test_rejected_endpoint_credentials_never_appear_in_cli_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    path = tmp_path / "never-created.sqlite3"
    args = _build_parser().parse_args(
        [
            "run",
            "A generated public claim.",
            "--db-path",
            str(path),
            "--max-tokens",
            "1000",
        ]
    )
    result = _run_live_command(
        args,
        environment={"WIGOLO_BASE_URL": url},
        legacy_runner=None,
        identity_provider=lambda: pytest.fail("must fail before identity/provider setup"),
    )
    output = capsys.readouterr()
    assert result is CLIExitCode.CONFIGURATION_ERROR
    assert "configuration error" in output.err and "base_url" in output.err
    assert "probe-secret" not in output.err + output.out
    assert "input_value" not in output.err and not path.exists()


def test_error_context_and_untrusted_extra_field_names_are_redacted() -> None:
    error = ValidationError.from_exception_data(
        "SyntheticConfiguration",
        [
            {
                "type": "value_error",
                "loc": ("probe-secret",),
                "input": "probe-secret",
                "ctx": {"error": ValueError("probe-secret")},
            }
        ],
    )
    message = _configuration_validation_message(error)
    assert "probe-secret" not in message and "configuration error" in message


def test_missing_configuration_keeps_useful_safe_diagnostic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "never-created.sqlite3"
    args = _build_parser().parse_args(
        [
            "run",
            "A generated public claim.",
            "--db-path",
            str(path),
            "--max-tokens",
            "100000",
        ]
    )
    result = _run_live_command(
        args,
        environment={},
        legacy_runner=None,
        identity_provider=lambda: "offline-probe",
    )
    output = capsys.readouterr()
    assert result is CLIExitCode.CONFIGURATION_ERROR
    assert "OpenAI key" in output.err and "configuration error" in output.err
    assert not path.exists()


@pytest.mark.parametrize(
    ("error_type", "exit_code"),
    [
        (RuntimeError, CLIExitCode.FAILED),
        (ProviderConfigurationError, CLIExitCode.CONFIGURATION_ERROR),
    ],
)
def test_provider_error_redacts_configured_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error_type: type[Exception],
    exit_code: CLIExitCode,
) -> None:
    import researchassistant.runtime.cli as cli

    secret = "offline-provider-secret"
    args = _build_parser().parse_args(
        [
            "run",
            "A public claim",
            "--db-path",
            str(tmp_path / "run.sqlite3"),
            "--max-tokens",
            "100000",
        ]
    )

    def fail_bundle(config: V2ProductionFactoryConfig) -> None:
        raise error_type(f"provider failure included {secret}")

    monkeypatch.setattr(cli, "build_v2_production_bundle", fail_bundle)
    result = _run_live_command(
        args,
        environment={"LUNA_API_KEY": secret, "EXA_API_KEY": "exa", "OPENALEX_API_KEY": "alex"},
        legacy_runner=None,
        identity_provider=lambda: "offline-probe",
    )
    output = capsys.readouterr()
    assert result == exit_code
    assert "provider failure" in output.err
    assert secret not in output.out + output.err
