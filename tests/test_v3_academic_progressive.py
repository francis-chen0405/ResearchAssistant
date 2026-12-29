"""Progressive scholarly recovery stops as soon as owned full text is available."""

from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
from test_v3_budget import pair
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample

from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_admission import Decision
from researchassistant.providers.v3_budget import Plan, ServiceBound, Work
from researchassistant.research.v2_orchestrator import _v3_budget_scope
from researchassistant.research.v3_academic_flow import AcademicFlow
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize(
    "route", ["direct", "openalex", "unpaywall", "legacy", "denied", "held", "redirect"]
)
def test_direct_and_openalex_routes_stop_before_later_lookups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    config = settings()
    budgets = tuple(
        V3ProviderBudget(
            provider=name,
            max_cost_usd=Decimal("0.01") if name == "openalex_content" else Decimal(0),
            max_requests=10,
        )
        for name in ("fixture", "ncbi", "openalex", "openalex_content", "unpaywall")
    )
    config = config.model_copy(
        update={"budgets": config.budgets.model_copy(update={"acquisition_budgets": budgets})}
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    calls = []
    full = "<h1>Study</h1><h2>Results</h2><p>Drug X reduced mortality in the trial.</p>"
    abstract = "<h1>Study</h1><h2>Abstract</h2><p>Drug X reduced mortality.</p>"

    def fetch_source(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if route == "redirect" and request.url.host == "publisher.org":
            return httpx.Response(302, headers={"location": "https://repository.org/paper"})
        if request.url.host == "publisher.org":
            if route in {"denied", "held"}:
                pytest.fail("a previously denied route was dispatched")
            html = full if route == "direct" else abstract
        elif request.url.host == "repository.org":
            html = abstract if route == "redirect" else full
        else:
            pytest.fail(f"unexpected source: {request.url.host}")
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    def fetch_metadata(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.openalex.org":
            payload = {
                "id": "https://openalex.org/W123",
                "doi": "https://doi.org/10.1234/paper",
                "content_urls": {
                    "grobid_xml": "https://content.openalex.org/works/W123.grobid-xml"
                },
            }
            if route in {"openalex", "legacy", "denied", "held"}:
                payload["best_oa_location"] = {
                    "is_oa": True,
                    "landing_page_url": "https://repository.org/paper",
                    "source": {"type": "repository"},
                }
            if route == "legacy":
                payload.pop("content_urls")
            return httpx.Response(200, json=payload)
        if request.url.host == "api.unpaywall.org" and route == "unpaywall":
            return httpx.Response(
                200,
                json={
                    "doi": "10.1234/paper",
                    "is_oa": True,
                    "best_oa_location": {"url_for_landing_page": "https://repository.org/paper"},
                },
            )
        pytest.fail(f"unexpected metadata request: {request.url.host}")

    primary = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch_source)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    flow = AcademicFlow(
        primary,
        credentials=(
            {}
            if route == "redirect"
            else {"OPENALEX_API_KEY": "fake", "UNPAYWALL_EMAIL": "test@example.org"}
        ),
        client=httpx.Client(transport=httpx.MockTransport(fetch_metadata)),
    )
    if route == "legacy":
        # Simulate an already journaled pre-progressive recovery. The next
        # invocation uses the normal flow and must reproduce that route.
        class LegacyFlow(AcademicFlow):
            @staticmethod
            def _work(
                original: Work,
                step: int,
                provider: str,
                request_hash: str,
                cost: Decimal = Decimal(0),
                route: str | None = None,
                *,
                progressive: bool = False,
            ) -> Work:
                return AcademicFlow._work(
                    original, step, provider, request_hash, cost, route, progressive=False
                )

        flow = LegacyFlow(primary, credentials={"OPENALEX_API_KEY": "fake"}, client=flow.client)
    request = ScrapeRequest(
        url="https://doi.org/10.1234/paper" if route == "legacy" else "https://publisher.org/paper",
        timeout_seconds=10,
    )
    target = Target(
        url=request.url,
        doi="10.1234/paper",
        alternate_urls=("https://repository.org/paper",) if route == "redirect" else (),
    )
    path, run_id = tmp_path / "progressive.sqlite", uuid4()
    with _v3_budget_scope(path, run_id, "Exact Claim", config, lambda: NOW, routing) as budget:
        history, _, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions):
            append(path, budget.run, event, NOW)
        work = Work(
            owner=history.actions[0].action_id,
            round_number=6,
            stage="capture",
            bound=ServiceBound(
                provider="fixture",
                request_sha256=fingerprint(primary.capture_input(request, budget.run.raw_claim)),
                max_cost_usd=Decimal(0),
                basis="documented_free",
            ),
        )
        extraction, analyst = pair(budget)
        assert budget.choose(
            (Plan(priority="capture", steps=(work, extraction, analyst)),),
            plan_id=uuid5(work.owner, "capture/0"),
        ).hold
        with monkeypatch.context() as patch:
            if route in {"denied", "held"}:
                choose = budget.choose
                direct_hash = fingerprint(primary.capture_input(request, budget.run.raw_claim))

                def temporarily_denied(plans: tuple[Plan, ...], *, plan_id: UUID) -> Decision:
                    candidate = plans[0].steps[0]
                    if (
                        candidate.stage == "resolve"
                        and candidate.bound.request_sha256 == direct_hash
                    ):
                        return Decision(hold=None, rejected=())
                    decision = choose(plans, plan_id=plan_id)
                    if (
                        route == "held"
                        and candidate.stage == "resolve"
                        and candidate.bound.provider == "openalex"
                        and decision.hold
                    ):
                        raise RuntimeError("interrupted after reservation")
                    return decision

                patch.setattr(budget, "choose", temporarily_denied)
            if route == "held":
                with pytest.raises(RuntimeError, match="interrupted after reservation"):
                    flow.capture(budget, work, request, target)
            else:
                result = flow.capture(budget, work, request, target)
        if route == "held":
            result = flow.capture(budget, work, request, target)
        if route == "redirect":
            assert (
                result.capture
                and result.capture.snapshot.mapping.document.access == "abstract_only"
            )
            assert calls == ["publisher.org", "repository.org"]
            assert flow.capture(budget, work, request, target) == result
            assert calls == ["publisher.org", "repository.org"]
            return
        assert result.capture and result.capture.snapshot.mapping.document.access == "full_text"
        expected = [] if route in {"legacy", "denied", "held"} else ["publisher.org"]
        if route != "direct":
            expected.append("api.openalex.org")
            if route == "unpaywall":
                expected.append("api.unpaywall.org")
            expected.append("repository.org")
        assert calls == expected
        if route == "legacy":
            flow = AcademicFlow(primary, credentials=flow.config, client=flow.client)
        assert flow.capture(budget, work, request, target) == result
        assert calls == expected
        starts = read_checkpoint(path, run_id).budget.starts
        assert all(
            s.quote.work.bound.route.startswith("academic_v2:") == (route != "legacy")
            for s in starts
            if s.quote.work.stage == "resolve"
        )
