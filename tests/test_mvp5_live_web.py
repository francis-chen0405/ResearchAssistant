from __future__ import annotations

import io
import os
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import frontend.service_manager as service_manager_module
from frontend.api import ApiRuntime, create_app
from frontend.live_service import (
    LiveResearchController,
    LiveRunRequest,
    exit_code_for_status,
)
from frontend.security import redact_text
from frontend.service_manager import WigoloServiceManager
from providers.search import SearchFailureCode, SearchProviderError
from researchassistant.contracts.models import (
    DiscoveryProvider,
    PresentationTone,
    ReportLength,
    ResearchControls,
    ResearchDepth,
    RunManifest,
    RunStatus,
    Stage,
)
from researchassistant.contracts.provider_results import ProviderPipelineResult, ProviderRunStatus
from researchassistant.runtime.cli import CLIExitCode
from researchassistant.storage.store import init_db, insert_run

CLAIM = "The fixture policy improves student outcomes."
SECRET = "mvp5-secret-value-that-must-never-appear"
ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests" / "mvp4_subprocess_driver.py"


def _request(tmp_path: Path, *, run_id: UUID | None = None) -> LiveRunRequest:
    return LiveRunRequest(
        raw_claim=CLAIM,
        db_path=str(tmp_path / "live.sqlite3"),
        run_id=run_id,
        max_tokens=100_000,
        max_cost_usd=Decimal("0.15"),
    )


def _terminal_result(
    db_path: str,
    run_id: UUID,
    *,
    status: ProviderRunStatus = ProviderRunStatus.FAILED,
) -> ProviderPipelineResult:
    return ProviderPipelineResult(
        run_id=run_id,
        status=status,
        raw_claim=CLAIM,
        db_path=db_path,
        current_stage=Stage.CLAIM_PLANNER,
        failure_reason="mocked provider failure" if status is ProviderRunStatus.FAILED else None,
    )


def test_live_request_requires_exact_claim_and_explicit_budgets(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="leading or trailing"):
        _request(tmp_path).model_copy(update={"raw_claim": f" {CLAIM}"}).model_dump()
        LiveRunRequest(
            raw_claim=f" {CLAIM}",
            db_path=str(tmp_path / "live.sqlite3"),
            max_tokens=100,
            max_cost_usd=Decimal("0.01"),
        )
    with pytest.raises(ValidationError):
        LiveRunRequest(
            raw_claim=CLAIM,
            db_path=str(tmp_path / "live.sqlite3"),
            max_tokens=1_000_001,
            max_cost_usd=Decimal("0.01"),
        )
    unsafe = tmp_path / "notes.txt"
    unsafe.write_text("not sqlite", encoding="utf-8")
    with pytest.raises(ValidationError, match="not a SQLite file"):
        LiveRunRequest(
            raw_claim=CLAIM,
            db_path=str(unsafe),
            max_tokens=100,
            max_cost_usd=Decimal("0.01"),
        )


def test_missing_configuration_is_friendly_and_creates_no_database(tmp_path: Path) -> None:
    request = _request(tmp_path, run_id=uuid4())
    controller = LiveResearchController(environment={})
    result = controller.start(request)
    snapshot = controller.snapshot(request.db_path, result.run_id)

    assert result.classification == "configuration_error"
    assert snapshot.exit_code == CLIExitCode.CONFIGURATION_ERROR
    assert "OpenAI key" in snapshot.message
    assert not Path(request.db_path).exists()


def test_configuration_readiness_uses_selected_discovery_providers() -> None:
    environment = {
        "MIMO_API_KEY": "mimo-test-secret",
        "MIMO_V25_MODEL": "mimo-v2.5",
        "MIMO_V25_INPUT_USD_PER_TOKEN": "0.000001",
        "MIMO_V25_OUTPUT_USD_PER_TOKEN": "0.000002",
        "LUNA_API_KEY": "luna-test-secret",
        "LUNA_BASE_URL": "https://luna.example.test/v1",
        "LUNA_MODEL": "luna-test-model",
        "LUNA_INPUT_USD_PER_TOKEN": "0.000003",
        "LUNA_OUTPUT_USD_PER_TOKEN": "0.000004",
        "EXA_API_KEY": "exa-test-secret",
        "OPENALEX_API_KEY": "openalex-test-secret",
    }
    controller = LiveResearchController(environment=environment)

    default_message = controller.configuration_message()
    optional_only_message = controller.configuration_message(
        discovery_providers=(DiscoveryProvider.ARXIV, DiscoveryProvider.PUBMED)
    )

    assert default_message is not None
    assert "SERPSEARCH_API_KEY" in default_message
    assert optional_only_message is None


def test_duplicate_start_reconnects_without_second_worker(tmp_path: Path) -> None:
    entered = Event()
    release = Event()
    calls = 0
    run_id = uuid4()
    request = _request(tmp_path, run_id=run_id)

    def runner(raw_claim: str, **kwargs: object) -> ProviderPipelineResult:
        nonlocal calls
        calls += 1
        entered.set()
        release.wait(timeout=5)
        return _terminal_result(str(kwargs["db_path"]), UUID(str(kwargs["run_id"])))

    controller = LiveResearchController(
        environment={
            "MIMO_API_KEY": SECRET,
            "EXA_API_KEY": "exa-test-secret",
            "OPENALEX_API_KEY": "openalex-test-secret",
            "SERPSEARCH_API_KEY": "serpsearch-test-secret",
        },
        runner=runner,
    )
    first = controller.start(request)
    assert entered.wait(timeout=2)
    second = controller.start(request)
    same_database_other_run = controller.start(_request(tmp_path, run_id=uuid4()))
    release.set()
    snapshot = controller.snapshot(request.db_path, run_id)
    deadline = monotonic() + 2
    while snapshot.classification == "starting" and monotonic() < deadline:
        sleep(0.01)
        snapshot = controller.snapshot(request.db_path, run_id)

    assert first.started is True
    assert second.started is False
    assert second.classification == "duplicate_active"
    assert same_database_other_run.started is False
    assert same_database_other_run.classification == "duplicate_active"
    assert "already has an active research run" in same_database_other_run.message
    assert snapshot.classification == "failed"
    assert calls == 1


def test_completed_worker_state_is_evicted_and_unpersisted_result_is_one_shot(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path, run_id=uuid4())

    def runner(raw_claim: str, **kwargs: object) -> ProviderPipelineResult:
        return _terminal_result(str(kwargs["db_path"]), UUID(str(kwargs["run_id"])))

    controller = LiveResearchController(
        environment={
            "MIMO_API_KEY": SECRET,
            "EXA_API_KEY": "exa-test-secret",
            "OPENALEX_API_KEY": "openalex-test-secret",
            "SERPSEARCH_API_KEY": "serpsearch-test-secret",
        },
        runner=runner,
    )
    start = controller.start(request)
    key = (str(Path(request.db_path).resolve()), start.run_id)
    deadline = monotonic() + 2
    while monotonic() < deadline:
        with controller._lock:
            if key not in controller._active:
                break
        sleep(0.01)

    with controller._lock:
        assert key not in controller._active
        assert key in controller._early_results

    snapshot = controller.snapshot(request.db_path, start.run_id)

    assert snapshot.classification == "failed"
    with controller._lock:
        assert key not in controller._early_results
    with pytest.raises(KeyError, match="not found"):
        controller.snapshot(request.db_path, start.run_id)


@pytest.mark.slow
def test_unpersisted_early_results_are_bounded(tmp_path: Path) -> None:
    controller = LiveResearchController(environment={})
    requests = tuple(
        LiveRunRequest(
            raw_claim=CLAIM,
            db_path=str(tmp_path / f"run-{index}.sqlite3"),
            run_id=uuid4(),
            max_tokens=100_000,
            max_cost_usd=Decimal("0.15"),
        )
        for index in range(40)
    )

    for request in requests:
        result = controller.start(request)
        assert result.classification == "configuration_error"

    assert len(controller._early_results) < len(requests)


def test_live_controller_passes_requested_research_controls_to_runner(tmp_path: Path) -> None:
    controls = ResearchControls(
        depth=ResearchDepth.FOCUSED,
        length=ReportLength.BRIEF,
        tone=PresentationTone.NEUTRAL,
    )
    request = _request(tmp_path, run_id=uuid4()).model_copy(update={"research_controls": controls})
    received_controls: ResearchControls | None = None

    def runner(raw_claim: str, **kwargs: object) -> ProviderPipelineResult:
        nonlocal received_controls
        received_controls = kwargs["research_controls"]
        assert isinstance(received_controls, ResearchControls)
        return _terminal_result(str(kwargs["db_path"]), UUID(str(kwargs["run_id"])))

    controller = LiveResearchController(
        environment={
            "MIMO_API_KEY": SECRET,
            "EXA_API_KEY": "exa-test-secret",
            "OPENALEX_API_KEY": "openalex-test-secret",
            "SERPSEARCH_API_KEY": "serpsearch-test-secret",
        },
        runner=runner,
    )
    start = controller.start(request)
    snapshot = controller.snapshot(request.db_path, start.run_id)
    deadline = monotonic() + 2
    while snapshot.classification == "starting" and monotonic() < deadline:
        sleep(0.01)
        snapshot = controller.snapshot(request.db_path, start.run_id)

    assert start.started is True
    assert received_controls == controls
    assert snapshot.classification == "failed"


def test_worker_exception_is_redacted_from_ui_snapshot(tmp_path: Path) -> None:
    request = _request(tmp_path, run_id=uuid4())

    def runner(*args: object, **kwargs: object) -> ProviderPipelineResult:
        raise RuntimeError(f"Authorization: Bearer {SECRET}")

    controller = LiveResearchController(
        environment={
            "MIMO_API_KEY": SECRET,
            "EXA_API_KEY": "exa-test-secret",
            "OPENALEX_API_KEY": "openalex-test-secret",
            "SERPSEARCH_API_KEY": "serpsearch-test-secret",
        },
        runner=runner,
    )
    result = controller.start(request)
    snapshot = controller.snapshot(request.db_path, result.run_id)
    deadline = monotonic() + 2
    while snapshot.classification == "starting" and monotonic() < deadline:
        sleep(0.01)
        snapshot = controller.snapshot(request.db_path, result.run_id)

    assert snapshot.classification == "failed"
    assert SECRET not in snapshot.model_dump_json()
    assert "REDACTED" in snapshot.message


def test_history_reconnects_from_authoritative_database(tmp_path: Path) -> None:
    db_path = tmp_path / "history.sqlite3"
    init_db(str(db_path))
    now = datetime.now(UTC)
    manifest = RunManifest(
        run_id=uuid4(),
        status=RunStatus.RUNNING,
        raw_claim=CLAIM,
        current_stage=Stage.CLAIM_PLANNER,
        created_at=now,
        updated_at=now,
    )
    insert_run(str(db_path), manifest)

    controller = LiveResearchController(environment={"MIMO_API_KEY": SECRET})
    history = controller.history(db_path)

    assert len(history) == 1
    assert history[0].run_id == manifest.run_id
    assert history[0].raw_claim == CLAIM


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (ProviderRunStatus.RELEASED, CLIExitCode.RELEASED),
        (ProviderRunStatus.BLOCKED, CLIExitCode.BLOCKED),
        (ProviderRunStatus.FAILED, CLIExitCode.FAILED),
        (ProviderRunStatus.CANCELLED, CLIExitCode.CANCELLED),
        (ProviderRunStatus.RUNNING, CLIExitCode.RUNNING),
    ],
)
def test_exact_mvp4_exit_code_mapping(status: ProviderRunStatus, expected: CLIExitCode) -> None:
    assert exit_code_for_status(status) is expected


def test_redaction_covers_explicit_key_authorization_and_assignments() -> None:
    value = (
        f"{SECRET} Authorization: Bearer abc.def MIMO_API_KEY=another-secret token: final-secret"
    )
    safe = redact_text(value, secrets=(SECRET,))
    assert SECRET not in safe
    assert "abc.def" not in safe
    assert "another-secret" not in safe
    assert "final-secret" not in safe


def test_live_controller_redacts_every_provider_key_value() -> None:
    secrets = {
        "MIMO_API_KEY": "mimo-raw-secret",
        "EXA_API_KEY": "exa-raw-secret",
        "FIRECRAWL_API_KEY": "firecrawl-raw-secret",
    }
    controller = LiveResearchController(environment=secrets)

    safe = controller._redact(" ".join(secrets.values()))

    assert all(secret not in safe for secret in secrets.values())


def test_service_probe_requires_exact_wigolo_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    # Loopback service health must ignore workstation proxy settings, including
    # SOCKS URLs when the optional SOCKS transport extra is not installed.
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:9999")
    monkeypatch.setenv("all_proxy", "socks5://127.0.0.1:9999")
    monkeypatch.setenv("HTTP_PROXY", "socks5://127.0.0.1:9999")
    monkeypatch.setenv("http_proxy", "socks5://127.0.0.1:9999")

    class HealthyAdapter:
        def __init__(self, config: object, **kwargs: object) -> None:
            pass

        def verify_health(self) -> None:
            return None

    monkeypatch.setattr(service_manager_module, "WigoloSearchAdapter", HealthyAdapter)
    assert WigoloServiceManager(base_environment={}).probe().state == "healthy"

    class WrongAdapter(HealthyAdapter):
        def verify_health(self) -> None:
            raise SearchProviderError(
                SearchFailureCode.MISSING_CONFIGURATION,
                "loopback service is not the configured Wigolo 0.2.1 instance",
            )

    monkeypatch.setattr(service_manager_module, "WigoloSearchAdapter", WrongAdapter)
    diagnostic = WigoloServiceManager(base_environment={}).probe()
    assert diagnostic.state == "wrong_service"
    assert diagnostic.wigolo_ready is False


@pytest.mark.slow
def test_service_launch_excludes_secrets_and_stops_only_owned_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service_manager_module.sys, "platform", "darwin")
    # This test simulates POSIX on Windows too; host signal exports differ.
    monkeypatch.setattr(service_manager_module.signal, "SIGKILL", 9, raising=False)
    captured: dict[str, object] = {}

    class FakeProcess:
        pid = 4242
        returncode: int | None = None
        stdout = io.StringIO("")
        stderr = io.StringIO("")

        def poll(self) -> int | None:
            return self.returncode

        def wait(self, timeout: float) -> int:
            self.returncode = 0
            return 0

    process = FakeProcess()

    def popen(command: list[str], **kwargs: object) -> FakeProcess:
        captured["command"] = command
        captured["environment"] = kwargs["env"]
        return process

    class UnhealthyAdapter:
        def __init__(self, config: object, **kwargs: object) -> None:
            pass

        def verify_health(self) -> None:
            raise SearchProviderError(
                SearchFailureCode.CONNECTION,
                "Wigolo health check could not connect to loopback service",
                retryable=True,
            )

    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(service_manager_module, "WigoloSearchAdapter", UnhealthyAdapter)
    monkeypatch.setattr(
        service_manager_module.os,
        "killpg",
        lambda pid, sig: killed.append((pid, sig)),
        raising=False,
    )
    manager = WigoloServiceManager(
        popen=popen,
        launch=service_manager_module.WigoloLaunchConfig(),
        base_environment={"PATH": "/usr/bin", "HOME": "/tmp/home", "MIMO_API_KEY": SECRET},
    )

    started = manager.start()
    environment = captured["environment"]
    assert started.state == "starting"
    assert captured["command"] == ["npx", "-y", "wigolo@0.2.1", "serve"]
    assert isinstance(environment, dict)
    assert "MIMO_API_KEY" not in environment
    assert "WIGOLO_SEARCH" not in environment
    assert "SEARXNG_MODE" not in environment
    assert "EXA_API_KEY" not in environment
    assert "FIRECRAWL_API_KEY" not in environment

    stopped = manager.stop()
    assert stopped.state == "stopped"
    assert stopped.pid == process.pid
    assert killed and killed[0][0] == process.pid
    assert all(pid == process.pid for pid, _sig in killed)
    assert killed[-1] == (process.pid, service_manager_module.signal.SIGKILL)


def test_stop_never_kills_unowned_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(
        service_manager_module.os,
        "killpg",
        lambda pid, sig: killed.append((pid, sig)),
        raising=False,
    )
    stopped = WigoloServiceManager(base_environment={}).stop()
    assert stopped.message.startswith("No application-owned")
    assert killed == []


def test_live_next_surface_preserves_the_simplified_product_contract() -> None:
    owners = {
        "app/page.tsx": ("HistoryView", "HomeView", "ResearchPage", "AdvancedPanel"),
        "features/shell/views.tsx": (
            "<h1>New research</h1>",
            "Settings",
        ),
        "features/shell/home.tsx": ("Start research", "Open report", "Read exact passage"),
        "features/research/composer.tsx": ("Start research", "Spend cap"),
        "features/preferences/panel.tsx": (
            "ProviderSetup",
            "Research defaults",
            "Token ceiling",
            "Call ceiling",
            "Run ID",
            "SQLite database",
        ),
    }
    for path, expected_labels in owners.items():
        owner_source = " ".join((ROOT / "frontend" / path).read_text(encoding="utf-8").split())
        assert all(expected in owner_source for expected in expected_labels), path
    page = (ROOT / "frontend/app/page.tsx").read_text(encoding="utf-8")
    feature_sources = [
        path.read_text(encoding="utf-8") for path in (ROOT / "frontend/features").rglob("*.tsx")
    ]
    source = " ".join((page + "\n" + "\n".join(feature_sources)).split())

    assert "const trimmed = claim.trim();" in source
    assert "disabled={!trimmed || busy || !!blockedReason}" in source
    assert all(
        removed not in source
        for removed in (
            "Research depth",
            "Presentation tone",
            "Report length",
            "Focus: geographic area",
            "Focus: timeframe",
            "Focus: population",
            "Focus: analytical lens",
            "nature-window",
            "nature-sun",
            "nature-hill",
            "nature-path",
            "Research principles",
            "Human review still matters",
            "This is public and non-sensitive",
        )
    )


def test_provider_setup_modal_keeps_its_save_action_reachable_on_short_screens() -> None:
    stylesheet = (ROOT / "frontend" / "app" / "globals.css").read_text(encoding="utf-8")

    assert ".modal {" in stylesheet
    assert "max-height: calc(100dvh - 40px)" in stylesheet
    assert "overflow-y: auto" in stylesheet


def test_live_next_provider_setup_uses_password_fields() -> None:
    source = " ".join(
        (ROOT / "frontend/components/provider-setup.tsx").read_text(encoding="utf-8").split()
    )

    assert all(
        label in source
        for label in (
            "Xiaomi MiMo",
            "OpenAI",
            "SERP Search",
            "Brave Search",
            "Serper",
            "Exa",
            "OpenAlex",
            "PubMed",
            "Firecrawl",
            "luna_base_url",
            "luna_model",
            "Reset OpenAI endpoint",
        )
    )
    assert source.count('vault: "') == 9
    assert 'type="password"' in source
    assert "system credential vault" in source
    assert "roles and budget caps" not in source
    assert "setKeys({})" in source
    assert "Enter a key to replace the saved key" in source


@pytest.mark.slow
def test_mocked_released_run_reconnects_through_local_api(tmp_path: Path) -> None:

    db_path = tmp_path / "mocked-live-web.sqlite3"
    run_id = uuid4()
    environment = {
        **os.environ,
        "MIMO_API_KEY": SECRET,
        "EXA_API_KEY": "exa-test-secret",
        "OPENALEX_API_KEY": "openalex-test-secret",
        "SERPSEARCH_API_KEY": "serpsearch-test-secret",
        "MIMO_BASE_URL": "https://api.xiaomimimo.com/v1",
        "MIMO_MODEL": "mimo-v2.5-pro",
        "MVP4_DB_PATH": str(db_path),
        "MVP4_RUN_ID": str(run_id),
        "MVP4_MOCK_SCENARIO": "released",
        "MVP4_REPOSITORY_IDENTITY": "source-sha256:" + "a" * 64,
    }
    process = subprocess.run(
        [
            sys.executable,
            str(DRIVER),
            "run",
            CLAIM,
            "--db-path",
            str(db_path),
            "--run-id",
            str(run_id),
            "--max-tokens",
            "500000",
            "--max-cost-usd",
            "1.00",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        # Windows hosted runners can take over 30 seconds for the offline pipeline.
        timeout=90,
        check=False,
    )
    assert process.returncode == CLIExitCode.RELEASED
    assert SECRET not in process.stdout + process.stderr + db_path.read_bytes().decode(
        "utf-8", errors="ignore"
    )

    controller = LiveResearchController(environment={})
    snapshot = controller.snapshot(db_path, run_id)
    assert snapshot.supporting.model_attempts > 0
    assert snapshot.opposing.status == "disabled"
    assert snapshot.opposing.model_attempts == 0
    runtime = ApiRuntime(
        controller=controller,
        services=WigoloServiceManager(base_environment={}),
        environment={},
    )
    app = create_app(
        runtime,
        load_keychain_on_start=False,
        allowed_hosts=("testserver",),
        allowed_origins=("http://127.0.0.1:3000",),
    )
    response = TestClient(app).get(f"/api/research/{run_id}", params={"db_path": str(db_path)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["classification"] == "released"
    assert "Research completed and passed release validation." in payload["message"]
    assert payload["final_brief"]
    assert payload["rendered_brief_hash"]
    assert SECRET not in response.text
