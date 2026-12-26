from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import frontend.live_service as live_service
import researchassistant.runtime.cli as cli
from frontend.live_contracts import LiveRunRequest
from providers.config import RunCeilings
from providers.llm import LLMStage, V2CancellationRequested
from providers.mimo_factory import MimoProviderFactoryConfig
from providers.model_choices import ACTIVE_MODEL_STAGES, DEFAULT_STAGE_MODELS
from providers.v2_budget import V2BudgetSnapshot
from providers.v2_factory import V2ProductionFactoryConfig
from researchassistant.contracts.model_evidence import V2ProviderRunDiagnostics, V2RunDiagnostics
from researchassistant.contracts.models import (
    DiscoveryProvider,
    ResearchControls,
    ResearchDirections,
    Stage,
)
from researchassistant.contracts.provider_results import ProviderPipelineResult, ProviderRunStatus
from researchassistant.contracts.research_policy import V2PipelineIdentity
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.research.v2_orchestrator import (
    V2ProductionPipelineResult,
    V2ProductionState,
)
from researchassistant.runtime.cli import CLIExitCode

CLAIM = "The offline selection fixture is deterministic."
IDENTITY = "source-sha256:" + "a" * 64
NOW = datetime(2026, 9, 20, tzinfo=UTC)


def _environment() -> dict[str, str]:
    return {
        "MIMO_API_KEY": "mimo-test-secret",
        "MIMO_BASE_URL": "https://mimo.example.test/v1",
        "MIMO_MODEL": "mimo-v2.5-pro",
        "MIMO_V25_MODEL": "mimo-v2.5",
        "MIMO_V25_INPUT_USD_PER_TOKEN": "0.000001",
        "MIMO_V25_OUTPUT_USD_PER_TOKEN": "0.000002",
        "MIMO_V25_PRO_MODEL": "mimo-v2.5-pro",
        "MIMO_V25_PRO_INPUT_USD_PER_TOKEN": "0.000001",
        "MIMO_V25_PRO_OUTPUT_USD_PER_TOKEN": "0.000002",
        "LUNA_API_KEY": "luna-test-secret",
        "LUNA_BASE_URL": "https://luna.example.test/v1",
        "LUNA_MODEL": "luna-test-model",
        "LUNA_INPUT_USD_PER_TOKEN": "0.000003",
        "LUNA_OUTPUT_USD_PER_TOKEN": "0.000004",
        "EXA_API_KEY": "exa-test-secret",
        "OPENALEX_API_KEY": "openalex-test-secret",
    }


def _cli_argv(db_path: Path, run_id: UUID) -> list[str]:
    return [
        "run",
        CLAIM,
        "--db-path",
        str(db_path),
        "--run-id",
        str(run_id),
        "--max-tokens",
        "100000",
        "--max-cost-usd",
        "0.20",
    ]


def _v2_result(db_path: str, run_id: UUID, raw_claim: str) -> V2ProductionPipelineResult:
    providers = (DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
    diagnostics = V2RunDiagnostics(
        configured_providers=providers,
        provider_outcomes=tuple(V2ProviderRunDiagnostics(provider=item) for item in providers),
    )
    return V2ProductionPipelineResult(
        run_id=run_id,
        db_path=db_path,
        raw_claim=raw_claim,
        state=V2ProductionState.FAILED,
        current_stage=Stage.CLAIM_PLANNER,
        failure_reason="offline selection regression",
        diagnostics=diagnostics,
        budget=V2BudgetSnapshot(
            physical_calls_used=0,
            token_exposure=0,
            cost_exposure_usd=Decimal("0"),
            physical_calls_remaining=160,
            tokens_remaining=500_000,
            cost_remaining_usd=Decimal("0.20"),
        ),
        completed_at=NOW,
    )


def _legacy_result(db_path: str | Path, run_id: UUID, raw_claim: str) -> ProviderPipelineResult:
    return ProviderPipelineResult(
        run_id=run_id,
        status=ProviderRunStatus.FAILED,
        raw_claim=raw_claim,
        db_path=str(db_path),
        current_stage=Stage.CLAIM_PLANNER,
        failure_reason="offline selection regression",
    )


def _request(tmp_path: Path, run_id: UUID) -> LiveRunRequest:
    return LiveRunRequest(
        raw_claim=CLAIM,
        db_path=str(tmp_path / "live.sqlite3"),
        run_id=run_id,
        max_tokens=100_000,
        max_cost_usd=Decimal("0.20"),
        research_controls=ResearchControls(
            discovery_providers=(DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
        ),
    )


@pytest.mark.core
def test_cli_defaults_to_v3_even_when_legacy_compatibility_name_is_rebound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _environment()
    environment.update(
        MIMO_BASE_URL="https://api.xiaomimimo.com/v1",
        LUNA_BASE_URL="https://api.openai.com/v1",
        LUNA_MODEL="gpt-6-luna",
    )
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    legacy_calls: list[object] = []

    def historical_trap(*args: object, **kwargs: object) -> ProviderPipelineResult:
        legacy_calls.append((args, kwargs))
        raise AssertionError("historical runner rebinding must not select the pipeline")

    monkeypatch.setattr(cli, "run_mvp3b_pipeline", historical_trap, raising=False)
    bundle_calls: list[V2ProductionFactoryConfig] = []
    pipeline_calls: list[tuple[str, dict[str, object]]] = []
    bundle = SimpleNamespace(
        search_providers={DiscoveryProvider.EXA: object(), DiscoveryProvider.OPENALEX: object()},
        wigolo=object(),
        firecrawl=None,
        crossref_resolver=None,
        llm=object(),
    )

    def build_bundle(config: V2ProductionFactoryConfig) -> SimpleNamespace:
        bundle_calls.append(config)
        return bundle

    def run_v3(raw_claim: str, **kwargs: object) -> None:
        pipeline_calls.append((raw_claim, kwargs))

    monkeypatch.setattr(cli, "build_v2_production_bundle", build_bundle)
    monkeypatch.setattr(cli, "run_v3_production_pipeline", run_v3)
    monkeypatch.setattr(cli, "_inspect_run_command", lambda path, run_id: CLIExitCode.RUNNING)

    run_id = uuid4()
    result = cli.main(
        _cli_argv(tmp_path / "researchassistant.runtime.cli.sqlite3", run_id),
        identity_provider=lambda: IDENTITY,
    )

    assert result == CLIExitCode.RUNNING
    assert legacy_calls == []
    assert len(bundle_calls) == 1
    assert bundle_calls[0].routing.repository_revision == IDENTITY
    assert bundle_calls[0].routing.stage_models == V3StageModelSelections()
    assert (
        bundle_calls[0].routing.configuration_for_stage(LLMStage.SCOUT).route.physical_model
        == "gpt-6-luna"
    )
    assert len(pipeline_calls) == 1
    raw_claim, kwargs = pipeline_calls[0]
    assert raw_claim == CLAIM
    assert kwargs["run_id"] == run_id
    assert kwargs["directions"] == ResearchDirections(support_enabled=True, challenge_enabled=False)
    assert kwargs["factory"] == bundle_calls[0]
    assert kwargs["bundle"] is bundle
    assert kwargs["controls"].discovery_providers == (
        DiscoveryProvider.EXA,
        DiscoveryProvider.OPENALEX,
    )
    assert kwargs["_database_lock_owned"] is True


def test_v3_cli_reports_persisted_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = {
        "LUNA_API_KEY": "fixture",
        "EXA_API_KEY": "fixture",
        "OPENALEX_API_KEY": "fixture",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli, "build_v2_production_bundle", lambda config: object())

    def cancel(*args: object, **kwargs: object) -> None:
        raise V2CancellationRequested("cancelled")

    monkeypatch.setattr(cli, "run_v3_production_pipeline", cancel)
    monkeypatch.setattr(cli, "_inspect_run_command", lambda path, run_id: CLIExitCode.CANCELLED)
    assert (
        cli.main(
            _cli_argv(tmp_path / "cancel.sqlite3", uuid4()), identity_provider=lambda: IDENTITY
        )
        == CLIExitCode.CANCELLED
    )


def test_cli_resumes_v2_with_its_original_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import researchassistant.storage.v3_transactions as transactions

    for name, value in _environment().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LUNA_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LUNA_MODEL", "gpt-6-luna")
    monkeypatch.setattr(
        transactions, "saved_identity", lambda *args, **kwargs: V2PipelineIdentity()
    )
    monkeypatch.setattr(cli, "require_v2_resume_compatible", lambda *args: None)
    monkeypatch.setattr(
        cli,
        "build_v2_production_bundle",
        lambda config: SimpleNamespace(search_providers={}, wigolo=None, firecrawl=None, llm=None),
    )
    calls: list[dict[str, object]] = []

    def run_v2(raw_claim: str, **kwargs: object) -> V2ProductionPipelineResult:
        calls.append(kwargs)
        return _v2_result(str(kwargs["db_path"]), UUID(str(kwargs["run_id"])), raw_claim)

    monkeypatch.setattr(cli, "run_v2_production_pipeline", run_v2)
    result = cli.main(
        _cli_argv(tmp_path / "v2.sqlite3", uuid4()), identity_provider=lambda: IDENTITY
    )
    assert result == CLIExitCode.FAILED
    assert len(calls) == 1
    assert calls[0]["routing_config"].stage_models == DEFAULT_STAGE_MODELS


@pytest.mark.core
@pytest.mark.parametrize(
    ("override_name", "override_value", "all_mimo", "expected_error"),
    [
        ("LUNA_BASE_URL", "https://gateway.example.test/v1", False, "official API endpoint"),
        ("MIMO_BASE_URL", "https://gateway.example.test/v1", True, "official API endpoint"),
        ("LUNA_MODEL", "gateway-only-model", False, "standard OpenAI model override"),
    ],
)
def test_cli_rejects_selected_custom_route_before_provider_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    override_name: str,
    override_value: str,
    all_mimo: bool,
    expected_error: str,
) -> None:
    environment = _environment()
    environment.update(
        MIMO_BASE_URL="https://api.xiaomimimo.com/v1",
        LUNA_BASE_URL="https://api.openai.com/v1",
        LUNA_MODEL="gpt-6-luna",
    )
    environment[override_name] = override_value
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    def forbidden_bundle(config: V2ProductionFactoryConfig) -> None:
        pytest.fail("invalid CLI routing must not construct provider clients")

    monkeypatch.setattr(cli, "build_v2_production_bundle", forbidden_bundle)
    argv = _cli_argv(tmp_path / "rejected.sqlite3", uuid4())
    if all_mimo:
        for stage in ACTIVE_MODEL_STAGES:
            argv.extend(("--model", f"{stage.value}=mimo-v2.6-pro"))

    result = cli.main(argv, identity_provider=lambda: IDENTITY)

    output = capsys.readouterr()
    assert result == CLIExitCode.CONFIGURATION_ERROR
    assert expected_error in output.err
    for secret in (environment["MIMO_API_KEY"], environment["LUNA_API_KEY"]):
        assert secret not in output.out + output.err


def test_cli_ignores_unselected_openai_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _environment()
    environment["MIMO_BASE_URL"] = "https://api.xiaomimimo.com/v1"
    environment["LUNA_MODEL"] = "gateway-only-model"
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("LUNA_API_KEY")
    configured: list[V2ProductionFactoryConfig] = []

    class BundleCaptured(Exception):
        pass

    def capture_bundle(config: V2ProductionFactoryConfig) -> None:
        configured.append(config)
        raise BundleCaptured

    monkeypatch.setattr(cli, "build_v2_production_bundle", capture_bundle)
    argv = _cli_argv(tmp_path / "mimo-only.sqlite3", uuid4())
    for stage in ACTIVE_MODEL_STAGES:
        argv.extend(("--model", f"{stage.value}=mimo-v2.6-pro"))

    assert cli.main(argv, identity_provider=lambda: IDENTITY) == CLIExitCode.FAILED

    assert len(configured) == 1
    assert configured[0].routing.stage_models is not None
    assert all(
        item.route.provider_name == "xiaomi-mimo"
        for item in configured[0].routing.stage_configurations
    )


def test_cli_explicit_legacy_runner_receives_legacy_configuration_and_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _environment()
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    run_id = uuid4()
    received: dict[str, object] = {}

    def legacy_runner(
        raw_claim: str,
        *,
        db_path: str | Path,
        factory_config: MimoProviderFactoryConfig,
        run_id: UUID,
        research_controls: ResearchControls,
    ) -> ProviderPipelineResult:
        received.update(
            raw_claim=raw_claim,
            db_path=db_path,
            factory_config=factory_config,
            run_id=run_id,
            research_controls=research_controls,
        )
        return _legacy_result(db_path, run_id, raw_claim)

    monkeypatch.setattr(
        cli,
        "run_v2_production_pipeline",
        lambda *args: pytest.fail("explicit legacy selection must not invoke v2"),
    )
    result = cli.main(
        _cli_argv(tmp_path / "legacy.sqlite3", run_id),
        legacy_runner=legacy_runner,
        identity_provider=lambda: IDENTITY,
    )

    assert result == CLIExitCode.FAILED
    assert received["raw_claim"] == CLAIM
    assert received["run_id"] == run_id
    assert received["db_path"] == (tmp_path / "legacy.sqlite3").resolve()
    config = received["factory_config"]
    assert isinstance(config, MimoProviderFactoryConfig)
    assert config.repository_revision == IDENTITY
    assert config.ceilings == RunCeilings(max_tokens=100_000, max_cost_usd=Decimal("0.20"))
    assert received["research_controls"] == ResearchControls(
        discovery_providers=(DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
    )


@pytest.mark.core
def test_live_controller_default_configures_and_starts_v3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _environment()
    environment.update(
        MIMO_BASE_URL="https://api.xiaomimimo.com/v1",
        LUNA_BASE_URL="https://api.openai.com/v1",
        LUNA_MODEL="gpt-6-luna",
    )
    bundle_calls: list[V2ProductionFactoryConfig] = []
    pipeline_calls: list[dict[str, object]] = []
    pipeline_started = Event()
    bundle = SimpleNamespace(
        search_providers={}, wigolo=object(), firecrawl=None, crossref_resolver=None, llm=object()
    )

    def build_bundle(config: V2ProductionFactoryConfig) -> SimpleNamespace:
        bundle_calls.append(config)
        return bundle

    def run_v3(raw_claim: str, **kwargs: object) -> None:
        pipeline_calls.append({"raw_claim": raw_claim, **kwargs})
        pipeline_started.set()
        raise RuntimeError("offline dispatch observed")

    monkeypatch.setattr(live_service, "build_v2_production_bundle", build_bundle)
    monkeypatch.setattr(live_service, "run_v3_production_pipeline", run_v3)
    monkeypatch.setattr(live_service, "repository_identity", lambda: IDENTITY)

    controller = live_service.LiveResearchController(environment=environment)
    try:
        request = _request(tmp_path, uuid4())
        start = controller.start(request)
        assert start.started is True, start.message
        assert pipeline_started.wait(5)
        assert len(bundle_calls) == len(pipeline_calls) == 1
        assert bundle_calls[0].routing.stage_models == V3StageModelSelections()
        assert bundle_calls[0].firecrawl is None
        call = pipeline_calls[0]
        assert call["raw_claim"] == CLAIM
        assert call["run_id"] == start.run_id
        assert call["directions"] == request.directions
        assert call["controls"] == request.research_controls.model_copy(
            update={
                "seed_expansion_enabled": True,
                "metadata_depth": 30,
                "scholarly_search_mode": "lexical",
            }
        )
        assert call["factory"] == bundle_calls[0]
        assert call["bundle"] is bundle
        assert call["_database_lock_owned"] is True
    finally:
        assert controller.shutdown(timeout=5)


@pytest.mark.parametrize("keyword", ["legacy_runner", "runner"])
def test_live_controller_legacy_runner_selection_and_alias(tmp_path: Path, keyword: str) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    runner_called = Event()

    def legacy_runner(raw_claim: str, **kwargs: object) -> ProviderPipelineResult:
        calls.append((raw_claim, kwargs))
        runner_called.set()
        return _legacy_result(kwargs["db_path"], UUID(str(kwargs["run_id"])), raw_claim)

    controller = live_service.LiveResearchController(
        environment=_environment(),
        **{keyword: legacy_runner},
    )
    try:
        request = _request(tmp_path, uuid4())
        start = controller.start(request)
        assert start.started is True
        assert runner_called.wait(5)
        assert calls
        assert calls[0][0] == CLAIM
        assert calls[0][1]["run_id"] == start.run_id
        assert isinstance(calls[0][1]["factory_config"], MimoProviderFactoryConfig)
        assert calls[0][1]["research_controls"] == request.research_controls
    finally:
        assert controller.shutdown(timeout=5)


@pytest.mark.core
def test_live_controller_rejects_legacy_runner_alias_conflict_before_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = False

    class ExecutorTrap:
        def __init__(self, *args: object, **kwargs: object) -> None:
            nonlocal created
            created = True

    monkeypatch.setattr(live_service, "ThreadPoolExecutor", ExecutorTrap)

    def runner(*args: object, **kwargs: object) -> ProviderPipelineResult:
        raise AssertionError("runner should never be invoked")

    with pytest.raises(TypeError, match="either legacy_runner or its runner alias"):
        live_service.LiveResearchController(
            environment={},
            legacy_runner=runner,
            runner=runner,
        )
    assert created is False
