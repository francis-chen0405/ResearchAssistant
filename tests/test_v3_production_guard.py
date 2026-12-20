from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from test_pipeline_selection import _environment, _request
from test_v3_handoffs import NOW, run

from researchassistant.api import live_service
from researchassistant.contracts.models import ResearchDirections
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research.v2_orchestrator import run_v2_production_pipeline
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


def test_api_rejects_changed_v3_claim_before_provider_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = run()
    request = _request(tmp_path, identity.run_id).model_copy(
        update={"raw_claim": "A different claim"}
    )
    path = Path(request.db_path)
    store.init_db(str(path))
    begin_run(path, identity, NOW)
    before = (path.read_bytes(), path.stat().st_mtime_ns)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("a changed claim must not construct a provider bundle")

    monkeypatch.setattr(live_service, "build_v2_production_bundle", forbidden)
    controller = live_service.LiveResearchController(environment=_environment())
    try:
        response = controller.start(request)
        assert not response.started and response.classification == "configuration_error"
        assert "claim differs" in response.message
        assert not controller.has_active_runs()
        snapshot = controller.snapshot(path, identity.run_id)
        assert snapshot.v3_metrics is not None and snapshot.raw_claim == identity.raw_claim
    finally:
        assert controller.shutdown(timeout=5)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_api_rejects_unavailable_citation_before_starting_worker(tmp_path: Path) -> None:
    request = _request(tmp_path, uuid4()).model_copy(
        update={"citation_providers": ("semantic_scholar",)}
    )
    controller = live_service.LiveResearchController(environment=_environment())
    try:
        response = controller.start(request)
        assert not response.started and response.classification == "configuration_error"
        assert "unavailable" in response.message.lower()
        assert not controller.has_active_runs()
        assert not Path(request.db_path).exists()
    finally:
        assert controller.shutdown(timeout=5)


def test_api_rejects_paid_fallback_without_a_saved_key(tmp_path: Path) -> None:
    request = _request(tmp_path, uuid4()).model_copy(
        update={"firecrawl_max_cost_usd": Decimal("0.01")}
    )
    controller = live_service.LiveResearchController(
        environment={
            "LUNA_API_KEY": "fixture",
            "EXA_API_KEY": "fixture",
            "OPENALEX_API_KEY": "fixture",
        }
    )
    try:
        response = controller.start(request)
        assert not response.started and response.classification == "configuration_error"
        assert "Firecrawl requires a saved API key" in response.message
        assert not controller.has_active_runs()
        assert not Path(request.db_path).exists()
    finally:
        assert controller.shutdown(timeout=5)
