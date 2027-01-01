"""Offline production factory -> locked run -> durable release and export."""

import json
from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from threading import Event
from typing import Any, NoReturn
from uuid import UUID, uuid4

import httpx
import pytest
from test_v3_coordinator import concepts
from test_v3_grouped import judgment
from test_v3_handoffs import NOW

from researchassistant.agents.v3_director_view import assessed_sources, build_director_view
from researchassistant.api import live_service
from researchassistant.api.live_contracts import LiveRunRequest
from researchassistant.contracts.model_contracts import DiscoveryProvider, ResearchControls
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.contracts.v3_synthesis import Draft, Interpretation, Statement
from researchassistant.contracts.v3_transition import Stopping, StopReason
from researchassistant.evidence.brief_export import BriefExportFormat, export_released_brief
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
    build_v2_production_bundle,
)
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import ServiceBound, Work
from researchassistant.research.v2_orchestrator import (
    _run_injected_v3_production,
    run_v3_production_pipeline,
)
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.runtime import cli
from researchassistant.storage.v3_transactions import read_checkpoint


@pytest.mark.parametrize(
    "expansion,stop,multi,via_cli,via_api,review",
    [
        (False, True, False, False, False, "passed"),
        (True, False, False, False, False, "passed"),
        (True, True, True, False, False, "passed"),
        (False, True, True, True, False, "passed"),
        pytest.param(True, True, True, False, False, "lost-both", id="lost-both"),
        pytest.param(False, True, True, False, False, "lost-page", id="lost-page"),
        pytest.param(False, True, False, False, False, "batch-error", id="batch-error"),
        pytest.param(False, True, False, False, False, "ten-lost", id="ten-lost"),
        pytest.param(False, True, False, False, False, "lost-read", id="lost-read"),
        pytest.param(False, True, False, False, False, "failed", id="failed-review"),
        pytest.param(False, True, False, False, False, "unknown", id="unknown-review"),
        pytest.param(False, True, True, False, True, "passed", id="desktop-api"),
    ],
)
def test_factory_to_offline_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    expansion: bool,
    stop: bool,
    multi: bool,
    via_cli: bool,
    via_api: bool,
    review: str,
) -> None:
    lost_director = review == "lost-both"
    lost_page = review in {"lost-both", "lost-page"}
    if lost_page:
        review = "passed"
    batch_error = review == "batch-error"
    if batch_error:
        from researchassistant.research.v3_source_flow import SourceFlow

        review = "passed"
        process = SourceFlow.process_pages

        def fail_after_processing(self: SourceFlow, *args: Any, **kwargs: Any) -> NoReturn:
            process(self, *args, **kwargs)
            raise ValueError("private source content")

        monkeypatch.setattr(SourceFlow, "process_pages", fail_after_processing)

    lost_read = {"lost-read": 1, "ten-lost": 10}.get(review, 0)
    if lost_read:
        review = "passed"
        dispatch = RunBudget.dispatch_service

        def lose_reads(
            self: RunBudget,
            work: Work,
            *,
            concrete: Callable[[], ServiceBound],
            send: Callable[[ServiceBound], ServiceResult],
        ) -> ServiceResult:
            if work.stage == "capture" and work.index < lost_read:

                def lost(_: ServiceBound) -> ServiceResult:
                    calls["lost"] += 1
                    return ServiceResult(state="unknown", result_json="timeout")

                send = lost
            return dispatch(self, work, concrete=concrete, send=send)

        monkeypatch.setattr(RunBudget, "dispatch_service", lose_reads)
    linked = expansion and not stop
    stopped = Event()
    original_stop = RoundCoordinator.stop

    def record_stop(owner: RoundCoordinator, reason: StopReason, detail: str) -> Stopping:
        event = original_stop(owner, reason, detail)
        if event.reason == "strategy" or (lost_director and event.reason == "no_path"):
            stopped.set()
        return event

    monkeypatch.setattr(RoundCoordinator, "stop", record_stop)

    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("external network must not be used")

    monkeypatch.setattr("socket.socket.connect", no_network)
    calls: Counter[str] = Counter()

    def model(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        message = payload["messages"][0]["content"]
        kind = message.split("Requested Pydantic artifact: ", 1)[1].splitlines()[0]
        data = json.loads(
            message.split("<APPLICATION_CONTROLLED_STAGE_INPUT>\n", 1)[1].split(
                "\n</APPLICATION_CONTROLLED_STAGE_INPUT>", 1
            )[0]
        )
        calls[kind] += 1
        if kind == "V2InitialPlannerConceptsOutput":
            answer = dict(
                scope_interpretations=[
                    dict(
                        description="A study measuring the claimed effect across sites",
                        impact="Baseline similarity alone does not show a measured effect",
                    )
                ],
                queries=[
                    concepts(lane["strategy"].replace("_", " ")).model_dump(mode="json")
                    for lane in data["search_lanes"]
                ],
            )
        elif kind in {"ScoutBatch", "V3ScoutBatch"}:
            answer = dict(
                run_id=data["run_id"],
                items=[
                    dict(item_id=c["item_id"], decision="retrieve", rationale="Relevant fixture")
                    | (
                        dict(estimate="unclear", reference_field=None, reference_text=None)
                        if kind == "V3ScoutBatch"
                        else {}
                    )
                    for c in data["candidates"]
                ],
            )
        elif kind == "V2SourceSelectionModelOutput" and lost_read:
            answer = dict(
                recommendations=[
                    dict(source_id=data["candidates"][0]["item_id"], rationale="Relevant study")
                ]
            )
        elif kind == "FindingsResponse":
            answer = dict(
                candidates=[
                    dict(
                        measurement="effect",
                        period="study period",
                        scope="sites",
                        kind="observed",
                        proposition="The study measured an effect across sites.",
                        primary=dict(sentence_id=2, end_id=2),
                        supporting=None,
                        contextual=None,
                        material=False,
                        pointers=[],
                    )
                ]
            )
        elif kind == "AnalysisResponse":
            answer = dict(
                assessments=[
                    judgment(fid) | {"relationship": "supports"} for fid, _ in data["findings"]
                ]
            )
        elif kind == "DirectorDecision":
            if lost_director:
                raise httpx.ReadTimeout("lost director")
            answer = dict(
                sufficient=False,
                priorities=[],
                strategy="No further funded work" if stop else "Finish pending work",
                intent="stop" if stop else "continue",
                stop_reason="Fixture limit" if stop else None,
                override_id=None,
                justification=None,
                extension=None,
            )
            if expansion and stop and calls[kind] == 1:
                # The page is still in flight. A measured schema failure must
                # not cancel it or publish an invalid decision.
                del answer["priorities"]
        elif kind == "Draft":
            findings = data["findings"] if "findings" in data else data["evidence"]["findings"]
            evidence = data if "findings" in data else data["evidence"]
            answer = Draft(
                statements=tuple(
                    Statement(
                        finding_id=f["finding_id"],
                        ledger_id=UUID(f["ledger_id"]),
                        source_id=UUID(f["source_id"]),
                        passage_indexes=(0,),
                        relationship=f["relationship"],
                        text=f["passages"][0]["text"][:1000],
                        qualifiers=tuple(f["qualifiers"]),
                    )
                    for f in findings
                ),
                gap_ids=tuple(evidence["evidence_status"]["unresolved_gap_ids"]),
                interpretation=Interpretation(
                    finding_ids=tuple(f["finding_id"] for f in findings),
                    text="The findings describe the measured effect within the study scope.",
                )
                if evidence["evidence_status"]["status"] != "insufficient"
                else None,
            ).model_dump(mode="json")
        elif kind == "ReviewResponse":
            if review == "unknown":
                raise httpx.ReadTimeout("unconfirmed reviewer outcome")
            answer = dict(
                draft_sha256=data["draft_sha256"],
                statements=[
                    dict(statement_id=sid, failed=[], reason="Checked against the passages")
                    for sid in data["statement_ids"]
                ],
                global_failures=["causality"] if review == "failed" else [],
                reason="Checked the complete draft",
            )
        else:
            raise AssertionError(kind)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "service_tier": "default",
                "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200},
            },
        )

    def search(req: httpx.Request) -> httpx.Response:
        calls["page"] += 1
        if stop and expansion:
            # Hold the owned page until the Director has committed its decision.
            # An uncommitted stop can go stale as Scout candidates arrive.
            assert stopped.wait(15)
        assert json.loads(req.content)["numResults"] == 10
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": "https://example.org/report", "title": "Exact Claim study"}]
                + (
                    [
                        {
                            "url": f"https://example.org/second/{i}",
                            "title": f"Independent replication of Exact Claim in region {i}",
                        }
                        for i in range(9 if lost_read == 10 else 1)
                    ]
                    if lost_read
                    else []
                ),
            },
        )

    def empty_search(req: httpx.Request) -> httpx.Response:
        calls["openalex"] += 1
        if lost_page:
            raise httpx.ReadTimeout("lost provider")
        return httpx.Response(200, json={"meta": {"cost_usd": 0.001}, "results": []})

    def source(req: httpx.Request) -> httpx.Response:
        calls["capture"] += 1
        calls[req.url.path] += 1
        reference = " See https://example.org/original. " if req.url.path == "/report" else ""
        html = (
            "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
            "participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
            + reference
            + "The groups were similar at baseline. " * 50
            + "</p>"
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    providers = (
        (DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX) if multi else (DiscoveryProvider.EXA,)
    )
    controls = ResearchControls(
        discovery_providers=providers,
        metadata_depth=10,
        provider_request_limits={p: 1 for p in providers},
        seed_expansion_enabled=expansion,
    )
    prefs = V3InterfaceSettings(seedExpansionEnabled=expansion)
    factory = V2ProductionFactoryConfig.from_environment(
        {"LUNA_API_KEY": "fixture", "EXA_API_KEY": "fixture", "OPENALEX_API_KEY": "fixture"},
        ceilings=V2RunCeilings(max_total_cost_usd=Decimal("20" if linked else "0.20")),
        repository_revision="fixture",
        discovery_providers=controls.discovery_providers,
        research_controls=controls,
        stage_models=V3StageModelSelections(),
        wigolo=CaptureConfig(),
    )
    with (
        httpx.Client(
            base_url="https://api.openai.com/v1", transport=httpx.MockTransport(model)
        ) as llm,
        httpx.Client(base_url="https://api.exa.ai", transport=httpx.MockTransport(search)) as page,
        httpx.Client(
            base_url="https://api.openalex.org", transport=httpx.MockTransport(empty_search)
        ) as openalex,
        httpx.Client(transport=httpx.MockTransport(source)) as capture,
    ):
        clients = ProviderClients(
            llm=llm,
            search=page,
            openalex_search=openalex,
            source=capture,
            host_resolver=lambda _: ("93.184.216.34",),
        )
        bundle = build_v2_production_bundle(factory, clients=clients)
        path, rid = tmp_path / "run.db", uuid4()
        kwargs = dict(
            db_path=path,
            run_id=rid,
            directions=ResearchDirections(challenge_enabled=False),
            controls=controls,
            preferences=prefs,
            factory=factory,
            bundle=bundle,
            retention_allowlist=frozenset(f"discovery.{p.value}" for p in providers),
            acquisition_budgets=(
                V3ProviderBudget(provider="wigolo", max_cost_usd=Decimal(0), max_requests=2),
            ),
            clock=lambda: NOW,
        )
        if via_api:

            def api_bundle(config: V2ProductionFactoryConfig) -> V2ProductionProviderBundle:
                return build_v2_production_bundle(config, clients=clients)

            monkeypatch.setattr(live_service, "build_v2_production_bundle", api_bundle)
            monkeypatch.setattr(live_service, "repository_identity", lambda: "fixture")
            controller = live_service.LiveResearchController(
                environment={
                    "LUNA_API_KEY": "fixture",
                    "EXA_API_KEY": "fixture",
                    "OPENALEX_API_KEY": "fixture",
                }
            )
            try:
                request = LiveRunRequest(
                    raw_claim="Exact Claim",
                    db_path=str(path),
                    run_id=rid,
                    max_tokens=500000,
                    research_controls=controls,
                    directions=ResearchDirections(challenge_enabled=False),
                )
                started = controller.start(request)
                assert started.started, started.message
                with controller._lock:
                    active = controller._active.get((str(path.resolve()), rid))
                if active is not None:
                    active.future.result(timeout=60)
                snapshot = controller.snapshot(path, rid)
                assert snapshot.classification == "released", snapshot.message
                assert (
                    snapshot.research_controls.discovery_providers == controls.discovery_providers
                )
                assert snapshot.research_controls.metadata_depth == controls.metadata_depth
                assert snapshot.research_controls.seed_expansion_enabled is expansion
                assert (
                    snapshot.research_controls.provider_request_limits
                    == controls.provider_request_limits
                )
                result = read_checkpoint(path, rid)
                before_retry = calls.copy()
                retry = controller.start(request)
                assert not retry.started and retry.classification == "configuration_error"
                assert calls == before_retry
            finally:
                controller.shutdown(timeout=10)
        elif via_cli:

            def cli_bundle(config: V2ProductionFactoryConfig) -> V2ProductionProviderBundle:
                return build_v2_production_bundle(config, clients=clients)

            monkeypatch.setattr(cli, "build_v2_production_bundle", cli_bundle)
            for name in ("LUNA_API_KEY", "EXA_API_KEY", "OPENALEX_API_KEY"):
                monkeypatch.setenv(name, "fixture")
            monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
            argv = [
                "run",
                "Exact Claim",
                "--db-path",
                str(path),
                "--run-id",
                str(rid),
                "--max-tokens",
                "500000",
                "--metadata-depth",
                "10",
                "--no-seed-expansion",
            ]

            def fail(*args: object, **kwargs: object) -> None:
                raise RuntimeError("fixture failure before dispatch")

            failed_argv = argv.copy()
            failed_argv[failed_argv.index("--db-path") + 1] = str(tmp_path / "failed.db")
            failed_id = uuid4()
            failed_argv[failed_argv.index("--run-id") + 1] = str(failed_id)
            with monkeypatch.context() as patch:
                patch.setattr(RoundCoordinator, "drive", fail)
                assert (
                    cli.main(failed_argv, identity_provider=lambda: "fixture")
                    == cli.CLIExitCode.FAILED
                )
            from researchassistant.storage.store import read_run

            assert read_run(str(tmp_path / "failed.db"), failed_id).status.value == "failed"
            assert (
                cli.main(failed_argv, identity_provider=lambda: "fixture") == cli.CLIExitCode.FAILED
            )
            assert not calls

            class AbruptInterruption(BaseException):
                """Simulate process interruption without recording a handled failure."""

            def interrupt(*args: object, **kwargs: object) -> None:
                raise AbruptInterruption("fixture interruption before dispatch")

            with monkeypatch.context() as patch:
                patch.setattr(RoundCoordinator, "drive", interrupt)
                with pytest.raises(AbruptInterruption, match="before dispatch"):
                    cli.main(argv, identity_provider=lambda: "fixture")
            assert not calls
            assert read_checkpoint(path, rid).identity.raw_claim == "Exact Claim"
            changed = argv.copy()
            changed[1] = "Changed Claim"
            assert (
                cli.main(changed, identity_provider=lambda: "fixture")
                == cli.CLIExitCode.CONFIGURATION_ERROR
            )
            assert not calls
            code = cli.main(argv, identity_provider=lambda: "fixture")
            assert code == cli.CLIExitCode.RELEASED
            result = read_checkpoint(path, rid)
        else:
            with pytest.raises(IncompatibleRun, match="retention permission"):
                _run_injected_v3_production(
                    "Exact Claim", **(kwargs | {"retention_allowlist": frozenset()})
                )
            assert not path.exists() and not calls
            del kwargs["retention_allowlist"], kwargs["acquisition_budgets"]
            result = run_v3_production_pipeline("Exact Claim", **kwargs)
            expected_budgets = [
                V3ProviderBudget(provider="ncbi", max_cost_usd=Decimal(0), max_requests=180),
            ]
            if multi:
                expected_budgets.append(
                    V3ProviderBudget(provider="openalex", max_cost_usd=Decimal(0), max_requests=60)
                )
            expected_budgets.append(
                V3ProviderBudget(provider="wigolo", max_cost_usd=Decimal(0), max_requests=120)
            )
            assert result.identity.settings.budgets.acquisition_budgets == tuple(expected_budgets)
        assert len(result.pages) == 1
        assert all(
            "body" not in json.loads(f.result_json)
            for f in result.budget.finishes
            if f.result_json and "v3-page-physical-v1" in f.result_json
        )

        if lost_read == 10:
            from researchassistant.storage.store import read_run
            from researchassistant.storage.v3_metrics import unsuccessful_source_reads

            assert calls["lost"] == unsuccessful_source_reads(result) == 10
            assert not result.budget.blocking_unresolved
            assert not result.budget.holds
            assert read_run(str(path), rid).status.value in {"blocked", "completed"}
            assert read_checkpoint(path, rid) == result
            return
        if review != "passed":
            from researchassistant.storage.store import read_run
            from researchassistant.storage.v3_projection import validated
            from researchassistant.storage.v3_release import ReviewBlocked, compile_release

            saved = read_checkpoint(path, rid)
            assert not saved.release and validated(saved).evidence
            assert read_run(str(path), rid).status.value == (
                "failed" if review == "unknown" else "blocked"
            )
            assert bool(saved.budget.unresolved) == (review == "unknown")
            assert calls["ReviewResponse"] == (1 if review == "unknown" else 2)
            with pytest.raises(ReviewBlocked):
                compile_release(saved)
            return
        assert result.release is not None, (
            tuple(
                (type(r).__name__, getattr(r, "reason", None), getattr(r, "outcome", None))
                for r in result.rounds
            ),
            calls,
            result.reviews,
        )
        assert result == read_checkpoint(path, rid)
        if batch_error:
            from researchassistant.contracts.v3_transition import ActionDone
            from researchassistant.storage.v3_metrics import metrics
            from researchassistant.storage.v3_projection import validated

            issues = [
                r.source_issue
                for r in result.rounds
                if isinstance(r, ActionDone) and r.source_issue
            ]
            assert issues and all("ValueError" in i and "private" not in i for i in issues)
            assert metrics(result, validated(result)).source_processing_issues
        director_view = build_director_view(result)
        assert director_view.observations
        assert all(o.new for o in director_view.observations)
        assert (
            director_view.assessed_sources
            == assessed_sources(result)
            == tuple(sorted(result.completed_sources, key=str))
        )
        previous_view = build_director_view(result, previous_sources=director_view.assessed_sources)
        assert previous_view.observations and all(not o.new for o in previous_view.observations)
        assert not result.budget.holds and not result.budget.blocking_unresolved
        assert len(result.budget.unresolved) == lost_read + int(lost_director) + int(lost_page)
        assert calls["lost"] == lost_read
        if lost_read:
            from researchassistant.storage.v3_metrics import unsuccessful_source_reads

            assert unsuccessful_source_reads(result) == 1
        expected = 1 + int(linked)
        if lost_director:
            assert calls["DirectorDecision"] == 1
            assert any(isinstance(e, Stopping) and e.reason == "no_path" for e in result.rounds)
        elif expansion and stop:
            assert calls["DirectorDecision"] == 2
            invalid = [f for f in result.budget.finishes if f.state == "invalid_output"]
            assert len(invalid) == 1 and invalid[0].result_json is None
            assert invalid[0].validation_code == "schema_validation_failure"
            assert invalid[0].validation_field == "priorities"
        assert calls["page"] == calls["/report"] + calls["/second/0"] == 1
        assert calls["openalex"] == int(multi)
        if lost_page:
            assert result.budget.balance("provider/openalex/usd").committed > 0
        elif multi:
            assert result.budget.balance("provider/openalex/usd").spent == Decimal("0.001")
        assert calls["/original"] == int(linked)
        assert calls["capture"] == len(result.completed_sources) == expected
        assert len(result.linked) == int(linked)
        assert calls["V2InitialPlannerConceptsOutput"] == 1
        assert calls["V3ScoutBatch"] == expected + lost_read and not calls["ScoutBatch"]
        assert calls["FindingsResponse"] == calls["AnalysisResponse"] == expected
        assert calls["Draft"] == calls["ReviewResponse"] == 1
        assert result.release.review_status == "passed"
        assert result.budget.balance("model/usd").spent <= Decimal("0.20")
        assert result.budget.balance("provider/exa/usd").spent == Decimal("0.007")
        before = calls.copy()
        if via_api:
            pass
        elif via_cli:
            assert (
                cli.main(
                    [
                        "run",
                        "Exact Claim",
                        "--db-path",
                        str(path),
                        "--run-id",
                        str(rid),
                        "--max-tokens",
                        "500000",
                        "--metadata-depth",
                        "10",
                        "--no-seed-expansion",
                    ],
                    identity_provider=lambda: "fixture",
                )
                == cli.CLIExitCode.CONFIGURATION_ERROR
            )
        else:
            with pytest.raises(IncompatibleRun):
                run_v3_production_pipeline("Exact Claim", **kwargs)
        assert calls == before
        exported = tmp_path / "report.md"
        export_released_brief(
            path, str(rid), exported, BriefExportFormat.MARKDOWN, generated_at=NOW
        )
        assert "Exact Claim" in exported.read_text()
