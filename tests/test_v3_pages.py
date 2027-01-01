"""Physical page journal uses real adapters and synthetic offline responses."""

import json
from collections.abc import Callable, Mapping
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_budget import pair, service, work
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW

from researchassistant.contracts.discovery_v2 import (
    V2ConceptGroup,
    V2ConceptualQuery,
    V2MetadataDiscoveryPolicy,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider, SearchIntent
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.search import SearchRequest
from researchassistant.contracts.v3_actions import Action, Proposal
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_settings import V3Setting
from researchassistant.providers.config import ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMStage
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.search import SearchTimeoutError
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_budget import Plan, ServiceBound
from researchassistant.research.query_compiler import compile_query
from researchassistant.research.v2_orchestrator import _v3_budget_scope
from researchassistant.research.v3_pages import execute_page, page_work
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize("extras", [False, True])
@pytest.mark.parametrize("retain", [False, True, "normalized"])
@pytest.mark.parametrize("outcome", ["completed", "unknown", "unexpected_charge"])
def test_exa_journal_and_replay(
    tmp_path: Path, retain: bool | str, outcome: str, extras: bool
) -> None:
    from test_metadata_ranking import _item
    from test_query_execution import _round_one_query
    from test_v3_scout import FakeScout

    from researchassistant.agents.v3_discovery import _request, prepare_page_scout, scout_batch
    from researchassistant.common.retrieval import retrieval_settings
    from researchassistant.providers.search import SearchProviderError

    config = settings().model_copy(update={"local_retrieval": retrieval_settings(False)})
    config = config.model_copy(
        update={
            "ranking": (
                V3Setting(name="discovery.exa.capability_verified", value=extras),
                V3Setting(name="discovery.exa.extras", value=extras),
                V3Setting(name="discovery.exa.normalized_v1", value=retain == "normalized"),
                V3Setting(name="discovery.exa.price_verified", value=extras),
                V3Setting(name="discovery.exa.storage", value=retain is True),
                *config.ranking,
            )
        }
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(
        tmp_path / "journal.sqlite", uuid4(), "Exact Claim", config, lambda: NOW, routing
    ) as budget:
        run_id = budget.run.run_id
        conceptual = V2ConceptualQuery(
            run_id=run_id,
            artifact_id=discovery_id(run_id, "V2ConceptualQuery", "q"),
            identity_key="q",
            required_concepts=(V2ConceptGroup(concept="camera enforcement"),),
            purpose="broad",
            direction=ResearchDirection.SUPPORT,
            provider=DiscoveryProvider.EXA,
            round_number=1,
        )
        compiled = compile_query(
            conceptual,
            mode="provider_default",
            requested_depth=10,
            policy=V2MetadataDiscoveryPolicy(),
        )
        action = Action(
            run=budget.run.ref,
            action_id=uuid4(),
            kind="search",
            round_number=1,
            direction=ResearchDirection.SUPPORT,
            input_sha256=fingerprint(compiled),
            proposal=Proposal(gap_ids=(), rationale="fixture"),
            authorized_by="planner",
            reason="initial",
        )
        append(budget.path, budget.run, action, NOW)
        request = SearchRequest(
            run_id=run_id,
            provider=DiscoveryProvider.EXA,
            intent=SearchIntent.BROAD_WEB,
            query_text=compiled.query_text,
            limit=10,
            compiled_query=compiled,
        )
        extraction, analysis = pair(budget)
        template = _request(budget, 1, (_item(0, provider=DiscoveryProvider.EXA),), ())
        steps = (
            page_work(budget, action, request),
            budget.model_work(template, owner=action.action_id, round_number=1),
            service("capture").model_copy(
                update={
                    "bound": ServiceBound(
                        provider="fixture",
                        request_sha256=digest("capture"),
                        max_cost_usd=0,
                        basis="documented_free",
                    )
                }
            ),
            extraction,
            analysis,
        )
        steps = tuple(item.model_copy(update={"round_number": 1}) for item in steps)
        assert budget.choose((Plan(priority="targeted", steps=steps),), plan_id=uuid4()).hold
        calls = []

        def handle(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            if outcome == "unknown":
                raise httpx.ReadTimeout("unknown transport")
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.02 if outcome == "unexpected_charge" else 0.007},
                    "results": [
                        {
                            "url": "https://example.org/a",
                            "title": "Study",
                            "highlights": ["safe passage"],
                        }
                    ],
                },
            )

        adapter = ExaSearchAdapter(
            ExaConfig(api_key=SecretStr("fake")),
            client=httpx.Client(
                transport=httpx.MockTransport(handle), base_url="https://api.exa.ai"
            ),
        )
        if outcome == "unknown":
            with pytest.raises(SearchTimeoutError):
                execute_page(budget, action, request, adapter)
            ledger = read_checkpoint(budget.path, run_id).budget
            assert ledger.unresolved and ledger.finishes[0].state == "unknown"
            assert not ledger.blocking_unresolved
            with pytest.raises(
                SearchProviderError,
                match="unavailable after interruption" if retain == "normalized" else "unresolved",
            ):
                execute_page(budget, action, request, adapter)
            assert len(calls) == 1
            return
        if outcome == "unexpected_charge":
            with pytest.raises(SearchProviderError, match="charge outside"):
                execute_page(budget, action, request, adapter)
            ledger = read_checkpoint(budget.path, run_id).budget
            assert ledger.unresolved and ledger.finishes[0].state == "unknown"
            assert ledger.blocking_unresolved
            with pytest.raises(
                SearchProviderError,
                match="unavailable after interruption" if retain == "normalized" else "unresolved",
            ):
                execute_page(budget, action, request, adapter)
            assert len(calls) == 1
            return
        first = execute_page(budget, action, request, adapter)
        query = _round_one_query(compiled)
        scout = prepare_page_scout(budget, action.action_id, ((query, first),))
        assert ("safe passage" in scout.requests[0].rendered_prompt) is extras
        assert scout.plan.votes[0].state == ("selected" if extras else "missing")
        payload = json.loads(calls[0].content)
        assert ("contents" in payload) is extras
        if extras:
            assert payload["contents"]["highlights"]["maxCharacters"] == 500
        assert first.response.results[0].title == "Study"
        assert first.receipts[0].query == request.query_text
        assert first.receipts[0].lane == "support"
        ledger = read_checkpoint(budget.path, run_id).budget
        assert len(ledger.starts) == 1
        assert ledger.starts[0].quote.work.bound.depth == 10
        assert ledger.starts[0].quote.work.bound.max_cost_usd == Decimal("0.01")
        assert ledger.finishes[0].service_cost_usd == Decimal("0.007")
        assert ledger.finishes[0].usable_results == 1
        assert json.loads(ledger.finishes[0].result_json)["extra_status"] == (
            "present" if extras else "metadata_only"
        )
        assert json.loads(ledger.finishes[0].result_json)["optional_premium_usd"] == "0"
        model = FakeScout(budget)
        result = scout_batch(budget, scout, 0, model)
        assert model.sends == 1 and len(result.items) == 1
        if retain == "normalized":
            assert "body" not in json.loads(ledger.finishes[0].result_json)
            saved_page = read_checkpoint(budget.path, run_id).pages[0]
            # A valid physical receipt cannot authorize substituted results.
            from researchassistant.storage.v3_transactions import _journal_transaction

            altered = saved_page.results[0].model_copy(
                update={"original_url": "https://unrelated.example/forged"}
            )
            with _journal_transaction(budget.path, budget.run) as (_, replay):
                replay._normalized_page(saved_page)
                with pytest.raises(ValueError, match="normalized results differ"):
                    replay._normalized_page(saved_page.model_copy(update={"results": (altered,)}))
                receipt = saved_page.receipts[0]
                if receipt.records:
                    altered_record = receipt.records[0].model_copy(update={"description": "Forged"})
                    altered_receipt = receipt.model_copy(update={"records": (altered_record,)})
                    with pytest.raises(ValueError, match="normalized metadata differs"):
                        replay._normalized_page(
                            saved_page.model_copy(update={"receipts": (altered_receipt,)})
                        )
                for field in ("provider_name", "provider_version", "adapter_version"):
                    with pytest.raises(ValueError, match="normalized metadata differs"):
                        replay._normalized_page(saved_page.model_copy(update={field: "forged"}))
        if retain:
            again = execute_page(budget, action, request, adapter)
            assert again == first
            replay = prepare_page_scout(budget, action.action_id, ((query, again),))
            assert scout_batch(budget, replay, 0, model) == result
            assert model.sends == 1
        else:
            with pytest.raises(SearchProviderError, match="not retained"):
                execute_page(budget, action, request, adapter)
            assert "safe passage" not in read_checkpoint(budget.path, run_id).model_dump_json()
        assert len(calls) == 1


@pytest.mark.parametrize("enabled", [False, True])
def test_brave_optional_field_uses_scoped_observer(enabled: bool) -> None:
    from test_v2_metadata_pages import _action, _request

    from researchassistant.providers.discovery_transport import observe_physical_requests
    from researchassistant.providers.v3_excerpts import optional_request_fields
    from researchassistant.providers.web_search import WebSearchAdapter, WebSearchConfig

    class Observer:
        def optional_fields(self, request: SearchRequest) -> dict[str, object]:
            return optional_request_fields(
                "brave", enabled=enabled, capability_verified=True, price_verified=True
            )

        def request(
            self,
            request: SearchRequest,
            parameters: Mapping[str, str | int | bool],
            send: Callable[[], httpx.Response],
            *,
            request_kind: str,
            before_reservation: Callable[[Callable[[], bool] | None], None] | None = None,
        ) -> httpx.Response:
            assert parameters["extra_snippets"] is enabled
            return send()

    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"web": {"results": []}})

    action = _action(DiscoveryProvider.BRAVE, mode="lexical", depth=10)
    request = _request(action, page=1, limit=10)
    adapter = WebSearchAdapter(
        WebSearchConfig(provider=DiscoveryProvider.BRAVE, api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    with observe_physical_requests(Observer()):
        adapter.search(request)
    assert seen[0].url.params["extra_snippets"] == str(enabled).lower()


def test_pubmed_journals_both_requests_and_replays(tmp_path: Path) -> None:
    from researchassistant.contracts.v3_settings import V3ProviderBudget, V3ProviderPermission
    from researchassistant.providers.config import PubMedConfig
    from researchassistant.providers.pubmed import PubMedSearchAdapter

    config = settings()
    identity = config.providers[0].configuration
    providers = tuple(
        sorted(
            (
                *config.providers,
                V3ProviderPermission(
                    provider="pubmed",
                    enabled=True,
                    mode="lexical",
                    request_limit=3,
                    configuration=identity,
                ),
            ),
            key=lambda item: item.provider,
        )
    )
    budgets = config.budgets.model_copy(
        update={
            "provider_budgets": tuple(
                sorted(
                    (
                        *config.budgets.provider_budgets,
                        V3ProviderBudget(
                            provider="pubmed", max_cost_usd=Decimal(0), max_requests=3
                        ),
                    ),
                    key=lambda item: item.provider,
                )
            )
        }
    )
    config = config.model_copy(
        update={
            "providers": providers,
            "budgets": budgets,
            "ranking": (V3Setting(name="discovery.pubmed.storage", value=True), *config.ranking),
        }
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(
        tmp_path / "pubmed.sqlite", uuid4(), "Exact Claim", config, lambda: NOW, routing
    ) as budget:
        run_id = budget.run.run_id
        conceptual = V2ConceptualQuery(
            run_id=run_id,
            artifact_id=discovery_id(run_id, "V2ConceptualQuery", "pubmed"),
            identity_key="pubmed",
            required_concepts=(V2ConceptGroup(concept="camera enforcement"),),
            purpose="broad",
            direction=ResearchDirection.SUPPORT,
            provider=DiscoveryProvider.PUBMED,
            round_number=1,
        )
        compiled = compile_query(
            conceptual, mode="lexical", requested_depth=10, policy=V2MetadataDiscoveryPolicy()
        )
        action = Action(
            run=budget.run.ref,
            action_id=uuid4(),
            kind="search",
            round_number=1,
            direction=ResearchDirection.SUPPORT,
            input_sha256=fingerprint(compiled),
            proposal=Proposal(gap_ids=(), rationale="fixture"),
            authorized_by="planner",
            reason="initial",
        )
        append(budget.path, budget.run, action, NOW)
        request = SearchRequest(
            run_id=run_id,
            provider=DiscoveryProvider.PUBMED,
            intent=SearchIntent.ACADEMIC_STUDY,
            query_text=compiled.query_text,
            limit=10,
            compiled_query=compiled,
        )
        extraction, analysis = pair(budget)
        capture = service("capture").model_copy(
            update={
                "bound": ServiceBound(
                    provider="fixture",
                    request_sha256=digest("capture"),
                    max_cost_usd=0,
                    basis="documented_free",
                )
            }
        )
        steps = (
            page_work(budget, action, request),
            page_work(budget, action, request, "metadata"),
            work(budget, LLMStage.SCOUT),
            capture,
            extraction,
            analysis,
        )
        steps = tuple(item.model_copy(update={"round_number": 1}) for item in steps)
        assert budget.choose((Plan(priority="targeted", steps=steps),), plan_id=uuid4()).hold
        calls: list[httpx.Request] = []

        def handle(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            if req.url.path.endswith("esearch.fcgi"):
                return httpx.Response(200, json={"esearchresult": {"idlist": ["123"]}})
            return httpx.Response(
                200,
                json={
                    "result": {
                        "uids": ["123"],
                        "123": {
                            "uid": "123",
                            "title": "Synthetic article",
                            "pubdate": "2025",
                            "authors": [],
                        },
                    }
                },
            )

        clock = iter(range(100))
        adapter = PubMedSearchAdapter(
            PubMedConfig(),
            client=httpx.Client(
                base_url="https://eutils.ncbi.nlm.nih.gov", transport=httpx.MockTransport(handle)
            ),
            monotonic=lambda: float(next(clock)),
            sleep=lambda _: None,
        )
        result = execute_page(budget, action, request, adapter)
        assert result.response.results[0].title == "Synthetic article"
        assert len(read_checkpoint(budget.path, run_id).budget.starts) == 2
        assert execute_page(budget, action, request, adapter) == result
        assert len(calls) == 2
        assert calls[1].url.params["id"] == "123"


@pytest.mark.parametrize("failure", ["timeout", "oversize"])
def test_free_arxiv_failure_allows_other_provider_to_continue(tmp_path: Path, failure: str) -> None:
    from researchassistant.contracts.v3_settings import V3ProviderBudget, V3ProviderPermission
    from researchassistant.providers.arxiv import ArxivSearchAdapter
    from researchassistant.providers.config import ArxivConfig
    from researchassistant.providers.search import SearchFailureCode, SearchProviderError

    config = settings()
    config = config.model_copy(
        update={
            "providers": tuple(
                sorted(
                    (
                        *config.providers,
                        V3ProviderPermission(
                            provider="arxiv",
                            enabled=True,
                            mode="lexical",
                            request_limit=3,
                            configuration=config.providers[0].configuration,
                        ),
                    ),
                    key=lambda item: item.provider,
                )
            ),
            "budgets": config.budgets.model_copy(
                update={
                    "provider_budgets": tuple(
                        sorted(
                            (
                                *config.budgets.provider_budgets,
                                V3ProviderBudget(
                                    provider="arxiv",
                                    max_cost_usd=Decimal(0),
                                    max_requests=3,
                                ),
                            ),
                            key=lambda item: item.provider,
                        )
                    )
                }
            ),
        }
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(
        tmp_path / "free-search.sqlite", uuid4(), "Exact Claim", config, lambda: NOW, routing
    ) as budget:

        def search(provider: DiscoveryProvider) -> tuple[Action, SearchRequest]:
            key = provider.value
            conceptual = V2ConceptualQuery(
                run_id=budget.run.run_id,
                artifact_id=discovery_id(budget.run.run_id, "V2ConceptualQuery", key),
                identity_key=key,
                required_concepts=(V2ConceptGroup(concept="camera enforcement"),),
                purpose="broad",
                direction=ResearchDirection.SUPPORT,
                provider=provider,
                round_number=1,
            )
            compiled = compile_query(
                conceptual,
                mode="lexical" if provider == DiscoveryProvider.ARXIV else "provider_default",
                requested_depth=10,
                policy=V2MetadataDiscoveryPolicy(),
            )
            action = Action(
                run=budget.run.ref,
                action_id=uuid4(),
                kind="search",
                round_number=1,
                direction=ResearchDirection.SUPPORT,
                input_sha256=fingerprint(compiled),
                proposal=Proposal(gap_ids=(), rationale="fixture"),
                authorized_by="planner",
                reason="initial",
            )
            append(budget.path, budget.run, action, NOW)
            return action, SearchRequest(
                run_id=budget.run.run_id,
                provider=provider,
                intent=SearchIntent.ACADEMIC_STUDY,
                query_text=compiled.query_text,
                limit=10,
                compiled_query=compiled,
            )

        arxiv_action, arxiv_request = search(DiscoveryProvider.ARXIV)
        exa_action, exa_request = search(DiscoveryProvider.EXA)
        extraction, analysis = pair(budget)
        capture = service("capture").model_copy(
            update={
                "bound": ServiceBound(
                    provider="fixture",
                    request_sha256=digest("capture"),
                    max_cost_usd=0,
                    basis="documented_free",
                )
            }
        )
        steps = (
            page_work(budget, arxiv_action, arxiv_request),
            page_work(budget, exa_action, exa_request),
            work(budget, LLMStage.SCOUT),
            capture,
            extraction,
            analysis,
        )
        steps = tuple(item.model_copy(update={"round_number": 1}) for item in steps)
        assert budget.choose((Plan(priority="targeted", steps=steps),), plan_id=uuid4()).hold

        def fail_arxiv(_: httpx.Request) -> httpx.Response:
            if failure == "timeout":
                raise httpx.ReadTimeout("synthetic timeout")
            return httpx.Response(200, headers={"content-length": "999999999"})

        with httpx.Client(
            base_url="https://export.arxiv.org", transport=httpx.MockTransport(fail_arxiv)
        ) as client:
            adapter = ArxivSearchAdapter(ArxivConfig(), client=client)
            with pytest.raises(SearchProviderError):
                execute_page(budget, arxiv_action, arxiv_request, adapter)
        ledger = read_checkpoint(budget.path, budget.run.run_id).budget
        assert not ledger.unresolved
        assert ledger.finishes[0].state == "failed"
        assert ledger.finishes[0].service_cost_usd == 0
        expected = (
            SearchFailureCode.TIMEOUT
            if failure == "timeout"
            else SearchFailureCode.MALFORMED_RESPONSE
        )
        assert json.loads(ledger.finishes[0].result_json)["code"] == expected.value

        with httpx.Client(
            base_url="https://api.exa.ai",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [{"url": "https://example.org/a", "title": "Study"}],
                    },
                )
            ),
        ) as client:
            result = execute_page(
                budget,
                exa_action,
                exa_request,
                ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client),
            )
        assert result.response.results[0].title == "Study"
        assert not read_checkpoint(budget.path, budget.run.run_id).budget.unresolved


def test_ordered_pages_visits_first_pages_before_deeper_pages() -> None:
    from test_v2_metadata_pages import _action, _request

    from researchassistant.research.v3_pages import ordered_pages

    openalex = _action(DiscoveryProvider.OPENALEX, depth=50)
    arxiv = _action(DiscoveryProvider.ARXIV, depth=50)
    first = _request(openalex, page=1, limit=10)
    second = _request(arxiv, page=1, limit=10)
    deeper = _request(arxiv, page=2, limit=10)
    assert ordered_pages((deeper, first, second)) == (first, second, deeper)
    with pytest.raises(ValueError, match="duplicate"):
        ordered_pages((first, first))
