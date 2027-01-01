"""Academic routes are optional and paid content requires an explicit allowance."""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.v3_budget import Plan, Work
from researchassistant.research.v3_product_config import academic_budgets


def test_academic_budgets_require_credentials_and_paid_opt_in() -> None:
    assert [b.provider for b in academic_budgets({}, 4)] == ["ncbi"]
    budgets = {
        b.provider: b
        for b in academic_budgets(
            {
                "OPENALEX_API_KEY": "fake",
                "UNPAYWALL_EMAIL": "researcher@example.org",
                "OPENALEX_CONTENT_MAX_COST_USD": "0.025",
            },
            4,
        )
    }
    assert budgets["ncbi"].max_requests == 12
    assert budgets["openalex"].max_cost_usd == 0
    assert budgets["openalex_content"].max_requests == 2
    assert budgets["openalex_content"].max_cost_usd == Decimal("0.02")
    assert budgets["unpaywall"].max_requests == 4
    assert "openalex_content" not in {
        b.provider for b in academic_budgets({"OPENALEX_API_KEY": "fake"}, 4)
    }
    for cost in ("NaN", "-1", "invalid"):
        with pytest.raises(ValueError):
            academic_budgets({"OPENALEX_API_KEY": "fake", "OPENALEX_CONTENT_MAX_COST_USD": cost}, 4)


@pytest.mark.parametrize("reservation", ["dedicated", "round", "changed"])
def test_openalex_tei_receipt_is_paid_once_and_replayed(tmp_path: Path, reservation: str) -> None:
    from uuid import uuid4, uuid5

    from test_v3_budget import pair, service
    from test_v3_budget import work as model_work
    from test_v3_execution_settings import settings
    from test_v3_handoffs import NOW, sample
    from test_v3_tei import TEI

    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_settings import V3ProviderBudget
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig
    from researchassistant.providers.llm import LLMStage
    from researchassistant.providers.model_choices import V3StageModelSelections
    from researchassistant.providers.v2_routing import V2RoutingConfig
    from researchassistant.providers.v3_budget import ServiceBound
    from researchassistant.research.v2_orchestrator import _v3_budget_scope
    from researchassistant.research.v3_academic_flow import AcademicFlow
    from researchassistant.storage.v3_metrics import acquisition_route_metrics
    from researchassistant.storage.v3_transactions import append, read_checkpoint

    config = settings()
    budgets = tuple(
        V3ProviderBudget(provider=name, max_cost_usd=cost, max_requests=count)
        for name, cost, count in (
            ("fixture", Decimal(0), 2),
            ("ncbi", Decimal(0), 2),
            ("openalex", Decimal(0), 2),
            ("openalex_content", Decimal("0.01"), 1),
        )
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

    def fetch(req: httpx.Request) -> httpx.Response:
        calls.append(req.url)
        if req.url.host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W123",
                    "doi": "https://doi.org/10.1234/paper",
                    "content_urls": {
                        "grobid_xml": "https://content.openalex.org/works/W123.grobid-xml"
                    },
                },
            )
        if req.url.host == "content.openalex.org":
            return httpx.Response(200, content=TEI)
        pytest.fail("unexpected endpoint")

    primary = WigoloAcquisitionAdapter(CaptureConfig(provider_name="fixture"))
    flow = AcademicFlow(
        primary,
        credentials={"OPENALEX_API_KEY": "secret-fixture"},
        client=httpx.Client(transport=httpx.MockTransport(fetch)),
    )
    request = ScrapeRequest(url="https://doi.org/10.1234/paper", timeout_seconds=10)
    target = Target(url=request.url, openalex="W123")
    path, run_id = tmp_path / "openalex.sqlite", uuid4()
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
        # The protected round slot predates selection of the actual paper.
        template = primary.capture_input(
            ScrapeRequest(url="https://example.org/", timeout_seconds=10), budget.run.raw_claim
        )
        protected = work.model_copy(
            update={
                "bound": work.bound.model_copy(update={"request_sha256": fingerprint(template)})
            }
        )
        if reservation == "changed":
            protected = work.model_copy(
                update={"bound": work.bound.model_copy(update={"request_sha256": "a" * 64})}
            )
        plan = (
            Plan(
                priority="targeted",
                steps=(
                    service("page").model_copy(update={"round_number": 6, "owner": work.owner}),
                    model_work(budget, LLMStage.SCOUT),
                    protected,
                    extraction,
                    analyst,
                ),
            )
            if reservation != "dedicated"
            else Plan(priority="capture", steps=(work, extraction, analyst))
        )
        assert budget.choose(
            (plan,),
            plan_id=uuid4() if reservation != "dedicated" else uuid5(work.owner, "capture/0"),
        ).hold
        if reservation == "changed":
            with pytest.raises(ValueError, match="academic replacement changed"):
                flow.capture(budget, work, request, target)
            assert any(
                q.work == protected
                for h in read_checkpoint(path, run_id).budget.holds
                for q in h.quotes
            )
            return
        result = flow.capture(budget, work, request, target)
        assert (
            result.capture and result.capture.snapshot.mapping.document.route == "openalex_content"
        )
        assert flow.capture(budget, work, request, target) == result
        assert len(calls) == 2
        state = read_checkpoint(path, run_id)
        assert "secret-fixture" not in state.model_dump_json()
        routes = {r.route: r for r in acquisition_route_metrics(state)}
        assert routes["openalex_tei"].full_text == 1
        assert routes["openalex_tei"].alternate_recovered == 1
        assert routes["openalex_tei"].budget_exhausted
        assert next(
            b for b in state.budget.balances if b.resource == "acquisition/openalex_content/usd"
        ).spent == Decimal("0.01")
