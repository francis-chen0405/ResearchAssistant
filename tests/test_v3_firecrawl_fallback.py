"""Offline coverage of separately admitted Firecrawl capture and replay."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample

from researchassistant.agents.v3_capture import capture_source
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import FirecrawlConfig, WigoloConfig
from researchassistant.providers.firecrawl import FirecrawlAcquisitionAdapter
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_admission import AdmissionDenied
from researchassistant.providers.v3_budget import Plan, ServiceBound, Work
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.research.v2_orchestrator import _v3_budget_scope
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize(
    "failure", [None, "timeout", "connection", "forbidden", "key", "preflight_timeout"]
)
def test_firecrawl_is_separately_admitted_once_and_replayed(
    tmp_path: Path, failure: str | None
) -> None:
    run_id = uuid4()
    config = settings()
    acquisition = tuple(
        sorted(
            (
                *config.budgets.acquisition_budgets,
                V3ProviderBudget(
                    provider="firecrawl", max_cost_usd=Decimal("0.02"), max_requests=1
                ),
            ),
            key=lambda b: b.provider,
        )
    )
    config = config.model_copy(
        update={"budgets": config.budgets.model_copy(update={"acquisition_budgets": acquisition})}
    )
    calls = []
    source_calls = []

    def source(request: httpx.Request) -> httpx.Response:
        source_calls.append(request)
        if failure == "preflight_timeout" and len(source_calls) > 1:
            raise httpx.ReadTimeout("source preflight timed out", request=request)
        if failure == "forbidden":
            return httpx.Response(403)
        return httpx.Response(
            200, headers={"content-type": "text/html"}, text="<html><script>void 0</script></html>"
        )

    def firecrawl(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if failure == "key":
            return httpx.Response(401)
        if failure == "timeout":
            raise httpx.ReadTimeout("response lost", request=request)
        if failure == "connection":
            raise httpx.ReadError("connection lost", request=request)
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "# Study\n\nA measured effect was observed.",
                    "metadata": {"sourceURL": "https://example.org/study", "statusCode": 200},
                },
            },
        )

    def resolve(_: str) -> tuple[str, ...]:
        return ("93.184.216.34",)

    primary = WigoloAcquisitionAdapter(
        WigoloConfig(provider_name="fixture"),
        source_client=httpx.Client(transport=httpx.MockTransport(source)),
        wigolo_client=httpx.Client(
            base_url="http://localhost",
            transport=httpx.MockTransport(lambda _: httpx.Response(503)),
        ),
        host_resolver=resolve,
    )
    fire_config = FirecrawlConfig(api_key=SecretStr("offline"))
    fire = FirecrawlAcquisitionAdapter(
        fire_config,
        client=httpx.Client(
            base_url=fire_config.base_url, transport=httpx.MockTransport(firecrawl)
        ),
        host_resolver=resolve,
    )
    fallback = V3FirecrawlAdapter(primary, fire, fire_config)
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    path = tmp_path / "capture.sqlite"
    request = ScrapeRequest(url="https://example.org/study", timeout_seconds=10)
    with _v3_budget_scope(path, run_id, "Exact Claim", config, lambda: NOW, routing) as budget:
        history, _, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions):
            append(path, budget.run, event, NOW)
        inputs = primary.capture_input(request, budget.run.raw_claim)
        work = Work(
            owner=history.actions[0].action_id,
            round_number=history.actions[0].round_number,
            stage="capture",
            bound=ServiceBound(
                provider=inputs.provider,
                request_sha256=fingerprint(inputs),
                max_cost_usd=Decimal(0),
                basis="documented_free",
            ),
        )
        assert budget.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        if failure is None:
            foreign = Mock(spec=V3FirecrawlAdapter)
            foreign.primary = object()
            with pytest.raises(ValueError, match="different primary adapter"):
                capture_source(budget, work, primary, request, fallback=foreign)
            assert not read_checkpoint(path, run_id).budget.starts
        if failure in {"forbidden", "key", "preflight_timeout"}:
            result = capture_source(budget, work, primary, request, fallback=fallback)
            assert result.state == "failed"
            assert result.result_json == (
                "inaccessible"
                if failure == "forbidden"
                else "timeout"
                if failure == "preflight_timeout"
                else "authentication_failure"
            )
            assert capture_source(budget, work, primary, request, fallback=fallback) == result
            assert len(calls) == int(failure == "key")
            if failure == "preflight_timeout":
                assert result.cost_usd == 0
                assert not read_checkpoint(path, run_id).budget.unresolved
            return
        if failure:
            with pytest.raises(AdmissionDenied) as blocked:
                capture_source(budget, work, primary, request, fallback=fallback)
            assert blocked.value.reason.reason == "unknown_outcome"
            checkpoint = read_checkpoint(path, run_id)
            paid = next(
                s for s in checkpoint.budget.starts if s.quote.work.bound.provider == "firecrawl"
            )
            finish = next(
                f for f in checkpoint.budget.finishes if f.physical_id == paid.physical_id
            )
            assert finish.state == "unknown" and finish.service_cost_usd is None
            with pytest.raises(AdmissionDenied) as replay:
                capture_source(budget, work, primary, request, fallback=fallback)
            assert replay.value.reason.reason == "unknown_outcome"
            assert len(calls) == 1
            return
        result = capture_source(budget, work, primary, request, fallback=fallback)
        assert result.capture
        assert result.capture.snapshot.provider_name == "firecrawl"
        assert result.capture.snapshot.mapping.converted_sha256
        assert result.capture.snapshot.verify_span(0, 5, "Study").kind == "heading"
        assert capture_source(budget, work, primary, request, fallback=fallback) == result
        checkpoint = read_checkpoint(path, run_id)
        assert len(checkpoint.budget.starts) == 2
        assert len(calls) == 1
        paid = next(
            s for s in checkpoint.budget.starts if s.quote.work.bound.provider == "firecrawl"
        )
        assert paid.quote.work.bound.max_cost_usd == Decimal("0.02")
        second = work.model_copy(update={"index": 1})
        assert budget.choose((Plan(priority="capture", steps=(second,)),), plan_id=uuid4()).hold
        failed = capture_source(budget, second, primary, request, fallback=fallback)
        assert failed.state == "failed"
        assert len(calls) == 1
        assert len(read_checkpoint(path, run_id).budget.starts) == 3
