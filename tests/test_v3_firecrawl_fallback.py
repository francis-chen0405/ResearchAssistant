"""Offline coverage of separately admitted Firecrawl capture and replay."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample

from researchassistant.agents.v3_capture import _publisher_load_error, capture_source
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_capture import (
    CaptureDiagnostic,
    CaptureFailure,
    UnusableCapture,
)
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.evidence.v3_content import redirect_reason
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

LOAD_ERROR = (
    "A required part of this site couldn’t load. Check browser settings and "
    "disable ad blockers, then try a different browser."
)


def test_publisher_load_error_is_a_whole_page_match() -> None:
    text = LOAD_ERROR
    assert _publisher_load_error("  " + text.replace(" browser ", " browser\n") + "  ")
    assert _publisher_load_error(text.replace("’", "'"))
    assert not _publisher_load_error("An article about errors. " + text)
    assert not _publisher_load_error(text + " Further research appears here.")
    assert not _publisher_load_error(text.replace("ad blockers", "extensions"))
    assert not _publisher_load_error(
        text.replace("Check browser", "Details. " * 40 + "Check browser")
    )


@pytest.mark.parametrize(
    "url,reason",
    [
        ("https://example.org/captcha", "unusable_browser_check"),
        ("https://example.org/login?next=/study", "unusable_login"),
        ("https://example.org/articles/captcha-research", None),
    ],
)
def test_access_redirects(url: str, reason: str | None) -> None:
    assert redirect_reason("https://example.org/study", url) == reason


@pytest.mark.parametrize(
    "failure,limit",
    [
        (None, 1),
        (None, 10),
        ("timeout", 10),
        ("connection", 10),
        ("forbidden", 10),
        ("key", 10),
        ("preflight_timeout", 10),
        ("browser_content", 10),
        ("login_content", 10),
        ("navigation_content", 10),
        ("primary_browser", 10),
        ("primary_login", 10),
        ("primary_load_error", 10),
        ("interrupt", 10),
    ],
)
def test_firecrawl_is_separately_admitted_per_capture_and_replayed(
    tmp_path: Path, failure: str | None, limit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = uuid4()
    config = settings()
    acquisition = tuple(
        sorted(
            (
                V3ProviderBudget(
                    provider="fixture", max_cost_usd=Decimal(0), max_requests=limit + 1
                ),
                V3ProviderBudget(
                    provider="firecrawl", max_cost_usd=Decimal("0.02"), max_requests=limit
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
            200,
            headers={"content-type": "text/html"},
            text={
                "primary_browser": "<h1>Checking your browser</h1>",
                "primary_login": "<h1>Login required</h1><p>Sign in to continue</p>",
            }.get(failure, "<html><script>void 0</script></html>"),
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
                    "markdown": {
                        "browser_content": "# Just a moment...\n\nChecking your browser",
                        "login_content": "# Login required\n\nSign in to continue",
                        "navigation_content": "[Home](/) | [About](/about) | [Contact](/contact)",
                    }.get(failure, "# Study\n\nA measured effect was observed."),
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
    if failure == "primary_load_error":
        monkeypatch.setattr(
            primary,
            "capture",
            lambda *args, **kwargs: SimpleNamespace(text=LOAD_ERROR),
        )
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
        if failure == "interrupt":
            choose = budget.choose

            def interrupt(*args: object, **kwargs: object) -> object:
                raise RuntimeError("interrupted before alternate admission")

            monkeypatch.setattr(budget, "choose", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                capture_source(budget, work, primary, request, fallback=fallback)
            saved = read_checkpoint(path, run_id).budget
            assert len(saved.starts) == 1 and len(saved.finishes) == 1
            assert not calls
            monkeypatch.setattr(budget, "choose", choose)
        if failure is None:
            foreign = Mock(spec=V3FirecrawlAdapter)
            foreign.primary = object()
            with pytest.raises(ValueError, match="different primary adapter"):
                capture_source(budget, work, primary, request, fallback=foreign)
            assert not read_checkpoint(path, run_id).budget.starts
        if failure in {"browser_content", "login_content", "navigation_content"}:
            result = capture_source(budget, work, primary, request, fallback=fallback)
            assert result.state == "failed" and result.capture is None
            receipt = UnusableCapture.model_validate_json(result.result_json)
            assert (
                receipt.code
                == {
                    "browser_content": "unusable_browser_check",
                    "login_content": "unusable_login",
                    "navigation_content": "unusable_navigation",
                }[failure]
            )
            assert receipt.request.provider == "firecrawl"
            assert capture_source(budget, work, primary, request, fallback=fallback) == result
            assert len(calls) == 1
            return
        if failure in {"forbidden", "key", "preflight_timeout"}:
            result = capture_source(budget, work, primary, request, fallback=fallback)
            assert result.state == "failed"
            if failure == "preflight_timeout":
                assert result.result_json == "timeout"
            else:
                diagnostic = CaptureDiagnostic.model_validate_json(result.result_json)
                assert diagnostic.reason == "access_failed"
                assert diagnostic.provider_code == (
                    "inaccessible" if failure == "forbidden" else "authentication_failure"
                )
                assert diagnostic.request.provider == (
                    "fixture" if failure == "forbidden" else "firecrawl"
                )
            assert capture_source(budget, work, primary, request, fallback=fallback) == result
            assert len(calls) == int(failure == "key")
            if failure == "preflight_timeout":
                assert result.cost_usd == 0
                assert not read_checkpoint(path, run_id).budget.unresolved
            return
        if failure in {"timeout", "connection"}:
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
        if failure == "primary_load_error":
            failed = next(f for f in checkpoint.budget.finishes if f.state == "failed")
            assert (
                CaptureFailure.model_validate_json(failed.result_json).code == "extraction_failure"
            )
            return
        paid = next(
            s for s in checkpoint.budget.starts if s.quote.work.bound.provider == "firecrawl"
        )
        assert paid.quote.work.bound.max_cost_usd == Decimal("0.02") / limit
        for index in range(1, limit + 1):
            next_work = work.model_copy(update={"index": index})
            plan = Plan(priority="capture", steps=(next_work,))
            assert budget.choose((plan,), plan_id=uuid4()).hold
            outcome = capture_source(budget, next_work, primary, request, fallback=fallback)
            assert outcome.state == ("completed" if index < limit else "failed")
        assert capture_source(budget, work, primary, request, fallback=fallback) == result
        assert len(calls) == limit
        frozen = read_checkpoint(path, run_id).budget
        assert len(frozen.starts) == 2 * limit + 1
        assert frozen.balance("acquisition/firecrawl/calls").remaining == 0
        assert frozen.balance("acquisition/firecrawl/usd").committed == Decimal("0.02")
