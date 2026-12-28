from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from researchassistant.api import service_manager
from researchassistant.runtime import cli
from researchassistant.runtime.cli import _build_parser
from scripts import run_v3_controlled as launcher


def test_command_matches_cli_and_bounds(tmp_path: Path) -> None:
    command = launcher.run_command(
        "Nuclear war is existential", tmp_path, "00000000-0000-4000-8000-000000000001"
    )
    args = _build_parser().parse_args(command[3:])
    assert args.claim == "Nuclear war is existential"
    assert args.text_provider == ["exa", "openalex"]
    assert args.sources_per_direction == 5 and args.metadata_depth == 20
    assert args.max_tokens == 1_000_000 and args.max_llm_calls == 160
    assert args.max_cost_usd == "0.20" and args.firecrawl_max_cost_usd == "0"
    assert args.seed_expansion is False
    default = _build_parser().parse_args(["run", "claim", "--db-path", "db", "--max-tokens", "1"])
    assert default.sources_per_direction == 10


def test_cli_builds_live_configuration_without_provider_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ReachedPipeline(BaseException):
        pass

    def intercept(*args: object, **kwargs: object) -> None:
        controls = kwargs["controls"]
        directions = kwargs["directions"]
        assert controls.sources_per_stance_per_round == 5
        assert controls.metadata_depth == 20
        assert directions.support_enabled and not directions.challenge_enabled
        assert kwargs["preferences"].firecrawlMaxCostUsd == "0"
        raise ReachedPipeline

    monkeypatch.setattr(cli, "run_v3_production_pipeline", intercept)
    command = launcher.run_command(
        "Nuclear war is existential", tmp_path, "00000000-0000-4000-8000-000000000001"
    )
    args = cli._build_parser().parse_args(command[3:])
    with pytest.raises(ReachedPipeline):
        cli._run_live_command(
            args,
            environment={key: "offline-test-key" for key in launcher.KEYS},
            legacy_runner=None,
            identity_provider=lambda: "offline-test-identity",
        )


def test_dry_run_never_prompts_or_creates_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    monkeypatch.setattr(launcher, "credentials", lambda _: pytest.fail("prompted"))
    monkeypatch.setattr(launcher, "run_live", lambda *_: pytest.fail("started service"))
    assert launcher.main(["--dry-run", "Nuclear war is existential"]) == 0
    assert list(tmp_path.iterdir()) == []


def test_live_keeps_only_selected_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    for name in launcher.KEYS:
        monkeypatch.setenv(name, "test-secret")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "other-secret")
    monkeypatch.setenv("OPENALEX_CONTENT_MAX_COST_USD", "10")

    def fake_run(command: list[str], directory: Path, environment: dict[str, str]) -> int:
        assert all(environment[key] == "test-secret" for key in launcher.KEYS)
        assert "FIRECRAWL_API_KEY" not in environment
        assert "OPENALEX_CONTENT_MAX_COST_USD" not in environment
        assert "test-secret" not in (directory / "details.txt").read_text()
        assert "test-secret" not in " ".join(command)
        assert "cancel-run" in (directory / "details.txt").read_text()
        assert directory.stat().st_mode & 0o077 == 0
        return 10

    monkeypatch.setattr(launcher, "run_live", fake_run)
    assert launcher.main(["--live", "Nuclear war is existential"]) == 10


@pytest.mark.parametrize("reuse", [True, False])
def test_wigolo_ownership_and_single_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reuse: bool
) -> None:
    events: list[str] = []

    class Manager:
        def __init__(self, **kwargs: object) -> None:
            assert kwargs["base_environment"] == {"PATH": "/bin"}

        def probe(self) -> SimpleNamespace:
            return SimpleNamespace(wigolo_ready=reuse or "start" in events, state="unhealthy")

        def start(self) -> None:
            events.append("start")

        def stop(self) -> None:
            events.append("stop")

    monkeypatch.setattr(service_manager, "WigoloServiceManager", Manager)
    monkeypatch.setattr(
        service_manager,
        "default_wigolo_launch",
        lambda: SimpleNamespace(command=("node",), model_dump=lambda: {}),
    )
    monkeypatch.setattr(service_manager, "WigoloLaunchConfig", lambda **kwargs: kwargs)

    def execute(*args: object, **kwargs: object) -> SimpleNamespace:
        events.append("run")
        assert kwargs["env"] == {"PATH": "/bin", "LUNA_API_KEY": "test"}
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(launcher.subprocess, "run", execute)
    assert launcher.run_live(["python"], tmp_path, {"PATH": "/bin", "LUNA_API_KEY": "test"}) == 0
    assert events == (["run"] if reuse else ["start", "run", "stop"])
