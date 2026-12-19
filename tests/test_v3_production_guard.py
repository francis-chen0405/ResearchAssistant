from pathlib import Path
from typing import cast

import pytest
from test_pipeline_selection import IDENTITY, _cli_argv, _environment, _request
from test_v3_handoffs import NOW, run

from researchassistant.api import live_service
from researchassistant.contracts.models import ResearchDirections
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research.v2_orchestrator import run_v2_production_pipeline
from researchassistant.runtime import cli
from researchassistant.storage import store
from researchassistant.storage.v3_transactions import begin_run


@pytest.mark.parametrize("lock_owned", [False, True])
def test_v3_routes_rejected_before_database_or_transport(tmp_path: Path, lock_owned: bool) -> None:
    path = tmp_path / "run.db"
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with pytest.raises(IncompatibleRun, match="V3 model routes"):
        run_v2_production_pipeline(
            "Claim",
            db_path=path,
            directions=ResearchDirections(),
            discovery_providers=(),
            search_providers={},
            wigolo_provider=None,
            llm_provider=cast(LLMProvider, None),
            routing_config=routing,
            _database_lock_owned=lock_owned,
        )
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_ordinary_api_and_cli_refuse_staged_resume_before_provider_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    identity = run()
    request = _request(tmp_path, identity.run_id).model_copy(
        update={"raw_claim": identity.raw_claim}
    )
    path = Path(request.db_path)
    store.init_db(str(path))
    begin_run(path, identity, NOW)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    environment = _environment()
    environment.update(
        MIMO_BASE_URL="https://api.xiaomimimo.com/v1",
        LUNA_BASE_URL="https://api.openai.com/v1",
        LUNA_MODEL="gpt-6-luna",
    )
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("incompatible family must not construct a provider bundle")

    monkeypatch.setattr(live_service, "build_v2_production_bundle", forbidden)
    monkeypatch.setattr(cli, "build_v2_production_bundle", forbidden)
    controller = live_service.LiveResearchController(environment=environment)
    try:
        response = controller.start(request)
        assert not response.started and response.classification == "configuration_error"
        assert "Saved V3 run cannot resume" in response.message
        assert not controller.has_active_runs()
        snapshot = controller.snapshot(path, identity.run_id)
        assert snapshot.v3_metrics is not None and snapshot.raw_claim == identity.raw_claim
    finally:
        assert controller.shutdown(timeout=5)

    argv = _cli_argv(path, identity.run_id)
    argv[1] = identity.raw_claim
    assert cli.main(argv, identity_provider=lambda: IDENTITY) == cli.CLIExitCode.CONFIGURATION_ERROR
    assert "Saved V3 run cannot resume" in capsys.readouterr().err
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
