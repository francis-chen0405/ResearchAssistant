"""Owned capture settlement, restart, exact locations and tamper rejection."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4, uuid5

import httpx
import pytest
from test_metadata_ranking import _item
from test_v3_budget import Plan, owner, pair, service
from test_v3_handoffs import NOW, sample
from test_v3_pdf_capture import _pdf
from test_v3_structure import ruled

from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_passages import NoUsefulPassage, prepare_source
from researchassistant.contracts.discovery_v2 import V2MetadataDiscoveryPolicy
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Assignment, SourceRef, mapped_passages
from researchassistant.contracts.v3_capture import MappedSnapshot, UnusableCapture
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_discovery import DiscoveryPlan, ExcerptVote, QueryContext
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.research.metadata_ranking import rank_metadata
from researchassistant.research.source_preview import build_capture_windows
from researchassistant.research.v3_source_flow import SourceFlow
from researchassistant.storage.v3_rows import capture_diagnostics
from researchassistant.storage.v3_transactions import append, read_checkpoint


@pytest.mark.parametrize(
    "html,reason",
    [
        ("inaccessible", "access_failed"),
        ("extraction_failure", "text_mapping_failed"),
        ("<h1>Just a moment...</h1><p>Checking your browser</p>", "unusable_browser_check"),
        ("<h1>Login required</h1><p>Sign in to continue</p>", "unusable_login"),
        ("<h1>Disclosure</h1><p>All rights reserved</p>", "unusable_navigation"),
        ("<h1>Study title</h1>", "unusable_navigation"),
        ("<h2>Abstract</h2><p>Drug X reduced mortality.</p>", None),
        ("<h2>Abstract</h2><p>CAPTCHA reduced spam.</p>", None),
    ],
)
def test_capture_rejects_shells_but_keeps_short_abstract(
    tmp_path: Path, html: str, reason: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "content.sqlite"
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, headers={"content-type": "text/html"}, text=html)
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    if html in {"inaccessible", "extraction_failure"}:
        from researchassistant.providers.scraper import ScraperProviderError

        def fail(*args: object, **kwargs: object) -> None:
            raise ScraperProviderError(html, "synthetic capture failure")

        monkeypatch.setattr(adapter, "capture", fail)
    request = ScrapeRequest(url="https://example.org/study", timeout_seconds=10)
    with owner(path) as b:
        history, _, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        template = service("capture")
        inputs = adapter.capture_input(request, b.run.raw_claim)
        work = template.model_copy(
            update={
                "owner": history.actions[0].action_id,
                "bound": template.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        result = capture_source(b, work, adapter, request)
        if reason:
            assert result.state == "failed" and result.capture is None
            if reason.startswith("unusable_"):
                assert UnusableCapture.model_validate_json(result.result_json).code == reason
            assert capture_diagnostics(read_checkpoint(path, b.run.run_id))[request.url] == reason
        else:
            assert (
                result.capture
                and ("CAPTCHA reduced spam." if "CAPTCHA" in html else "Drug X reduced mortality.")
                in result.capture.snapshot.normalized_text
            )
        assert capture_source(b, work, adapter, request) == result


@pytest.mark.parametrize("foreign_source", [False, True])
@pytest.mark.parametrize("origin", ["collection", "query", "foreign"])
def test_no_passage_releases_only_unused_source_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, foreign_source: bool, origin: str
) -> None:
    path = tmp_path / "no-passage.sqlite"
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    text="<p>Drug X reduced mortality.</p>",
                )
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url="https://example.org/study", timeout_seconds=10)
    with owner(path) as b:
        history, _, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        template = service("capture")
        inputs = adapter.capture_input(request, b.run.raw_claim)
        action = history.actions[0]
        actual_action = action.model_copy(update={"action_id": uuid4()})
        if origin != "collection":
            append(path, b.run, actual_action, NOW)
        target = Target(url=request.url, title="Study")
        item = _item(0)
        rank = rank_metadata(
            (item,), exact_claim=b.run.raw_claim, policy=V2MetadataDiscoveryPolicy()
        )[0]
        discovery = DiscoveryPlan(
            run=b.run.ref,
            owner=action.action_id,
            round_number=action.round_number,
            input_sha256=fingerprint(action),
            status=None,
            targets=((item.item_id, target),),
            query_context=(
                (
                    item.item_id,
                    QueryContext(
                        query_id=actual_action.action_id if origin == "query" else action.action_id,
                        conceptual_query_id=uuid4(),
                        terms=(),
                        comparisons=(),
                        measurements=(),
                    ),
                ),
            ),
            metadata=(rank,),
            ranks=(rank,),
            votes=(
                ExcerptVote(
                    item_id=item.item_id,
                    selected_sha256=None,
                    bonus_points=0,
                    state="metadata_only",
                ),
            ),
            conflicts=(),
            batches=((item.item_id,),),
            request_hashes=(fingerprint(item),),
            gap_ids=(),
        )
        append(path, b.run, discovery, NOW)
        capture_action = action if origin == "collection" else actual_action
        work = template.model_copy(
            update={
                "owner": capture_action.action_id,
                "bound": template.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        work_id = target.aliases[0]
        source_id = uuid5(b.run.run_id, f"source/{'foreign' if foreign_source else work_id}")
        extraction, analyst = pair(b, source_id)
        plan_id = uuid5(work.owner, f"capture/{work.index}")
        assert b.choose(
            (Plan(priority="capture", steps=(work, extraction, analyst)),), plan_id=plan_id
        ).hold
        result = capture_source(b, work, adapter, request)
        assert result.capture
        snapshot = result.capture.snapshot
        source = SourceRef(
            run=b.run.ref,
            source_id=source_id,
            work_id=work_id,
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
        )
        monkeypatch.setattr(
            "researchassistant.agents.v3_passages.rank_passages",
            lambda *_: SimpleNamespace(windows=()),
        )
        with pytest.raises(NoUsefulPassage):
            prepare_source(b, source, (capture_action.action_id,), analyst)
        flow = object.__new__(SourceFlow)
        flow.owner = SimpleNamespace(budget=b)
        if foreign_source or origin == "foreign":
            with pytest.raises(ValueError, match="downstream source differs"):
                flow._release_no_passage(work, result)
            assert read_checkpoint(path, b.run.run_id).budget.holds
            return
        flow._release_no_passage(work, result)
        flow._release_no_passage(work, result)
        state = read_checkpoint(path, b.run.run_id)
        assert not state.budget.holds
        assert state.budget.no_passage_releases[0].detail == "no_useful_passage"
        assert capture_diagnostics(state)[request.url] == "no_useful_passage"
        assert len(state.budget.starts) == 1
        assert not state.assignments


@pytest.mark.parametrize("structured", [False, True])
def test_checkpoint_reuse_and_map_binding(tmp_path: Path, structured: bool) -> None:
    path = tmp_path / "capture.sqlite"
    run_id = uuid4()
    payload = ruled(6) if structured else _pdf(6, 50)
    calls = []

    def fetch(request: httpx.Request) -> httpx.Response:
        assert b.scheduler.transport_running == 1
        calls.append(request.url)
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=payload)

    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture", max_pdf_pages=2),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url="https://example.org/p.pdf", timeout_seconds=10)
    template = service("capture")
    inputs = adapter.capture_input(request, "Exact Claim")
    work = template.model_copy(
        update={"bound": template.bound.model_copy(update={"request_sha256": fingerprint(inputs)})}
    )
    with owner(path, run_id=run_id) as b:
        history, template_assignment, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        work = work.model_copy(update={"owner": history.actions[0].action_id})
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        result = capture_source(b, work, adapter, request)
        assert b.scheduler.transport_running == 0
        assert result.capture
        s = result.capture.snapshot
        assert s.mapping.extracted_pages == (1, 6)
        assert s.mapping.omissions[0].first_page == 2 and s.mapping.omissions[0].last_page == 5
        spans = mapped_passages(s)
        assert spans[0].page == 1 and spans[-1].page == 6
        before, after = s.mapping.blocks
        with pytest.raises(ValueError, match="boundary"):
            s.verify_span(
                before.end - 5, after.start + 5, s.normalized_text[before.end - 5 : after.start + 5]
            )
        windows = build_capture_windows(s)
        if structured:
            assert windows and len(s.mapping.tables) == 2
            assert s.mapping.tables[1].numeric_context(2, 2).currencies == ("EUR",)
        for window in windows:
            s.mapping.region(
                window.start - len(window.context_before), window.end + len(window.context_after)
            )
        source = template_assignment.source.model_copy(
            update=dict(snapshot_id=s.snapshot_id, snapshot_sha256=s.snapshot_sha256)
        )
        assigned = Assignment.model_validate(
            template_assignment.model_copy(
                update=dict(snapshot=s, source=source, selected=(spans[0], spans[-1]))
            )
        )
        append(path, b.run, assigned, NOW)
        with pytest.raises(ValueError, match="unmapped sentence"):
            Assignment.model_validate(
                assigned.model_copy(update={"selected": (spans[0].model_copy(update={"page": 6}),)})
            )
        swapped = s.mapping.model_copy(update={"sampled": False})
        with pytest.raises(ValueError, match="identity"):
            MappedSnapshot.model_validate(s.model_copy(update={"mapping": swapped}))
    with owner(path, run_id=run_id) as reopened:
        replayed = capture_source(reopened, work, adapter, request)
        assert fingerprint(replayed) == fingerprint(result)
        assert len(calls) == 1
        saved = read_checkpoint(path, run_id)
        assert len(saved.budget.starts) == 1
        assert fingerprint(saved.assignments[0]) == fingerprint(assigned)
        with pytest.raises(ValueError, match="authorized input"):
            capture_source(
                reopened, work, adapter, request.model_copy(update={"timeout_seconds": 1.0})
            )


@pytest.mark.parametrize(
    "browser,allowance", [(False, 8), (True, 8), (True, 1), (True, -1), (None, 8)]
)
def test_scholarly_recovery_is_mapped_and_replayed(
    tmp_path: Path, browser: bool | None, allowance: int
) -> None:
    import json
    from decimal import Decimal

    from test_v3_execution_settings import settings

    from researchassistant.contracts.v3_settings import V3ProviderBudget
    from researchassistant.providers.model_choices import V3StageModelSelections
    from researchassistant.providers.v2_routing import V2RoutingConfig
    from researchassistant.providers.v3_budget import Plan, ServiceBound, Work
    from researchassistant.research.v2_orchestrator import _v3_budget_scope
    from researchassistant.research.v3_academic_flow import AcademicFlow

    config = settings()
    budgets = tuple(
        sorted(
            (
                V3ProviderBudget(provider="fixture", max_cost_usd=Decimal(0), max_requests=2),
                V3ProviderBudget(
                    provider="ncbi", max_cost_usd=Decimal(0), max_requests=max(1, allowance)
                ),
            ),
            key=lambda b: b.provider,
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

    def fetch(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if allowance == -1:
            raise httpx.ReadTimeout("response lost", request=request)
        if "BioC_json" in request.url.path:
            passages = [
                {
                    "text": "Checking your browser"
                    if browser
                    else f"Drug X reduced mortality in trial {i}.",
                    "infons": {"section_type": "RESULTS", "type": "paragraph"},
                }
                for i in range(230 if not browser else 1)
            ]
            body = [{"documents": [{"id": "PMC123", "passages": passages}]}]
            return httpx.Response(200, content=json.dumps(body).encode())
        return httpx.Response(
            200,
            content=b"""<PubmedArticleSet><PubmedArticle>
          <MedlineCitation><PMID>456</PMID><Article><ArticleTitle>Study</ArticleTitle>
          <Abstract><AbstractText Label="RESULTS">Drug X reduced mortality in this trial.
          </AbstractText>
          </Abstract></Article></MedlineCitation><PubmedData><ArticleIdList>
          <ArticleId IdType="pmc">PMC123</ArticleId>
          </ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>""",
        )

    primary = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: pytest.fail("scholarly landing must not be scraped")
            )
        ),
    )
    flow = AcademicFlow(primary, client=httpx.Client(transport=httpx.MockTransport(fetch)))
    path = tmp_path / "scholarly.sqlite"
    run_id = uuid4()
    request = ScrapeRequest(
        url="https://pubmed.ncbi.nlm.nih.gov/456/"
        if browser is None
        else "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/",
        timeout_seconds=10,
    )
    target = Target(url=request.url, pmid="456", pmcid=None if browser is None else "PMC123")
    with _v3_budget_scope(path, run_id, "Exact Claim", config, lambda: NOW, routing) as b:
        history, _, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        inputs = primary.capture_input(request, b.run.raw_claim)
        work = Work(
            owner=history.actions[0].action_id,
            round_number=6,
            stage="capture",
            bound=ServiceBound(
                provider="fixture",
                request_sha256=fingerprint(inputs),
                max_cost_usd=Decimal(0),
                basis="documented_free",
            ),
        )
        extraction, analyst = pair(b)
        assert b.choose(
            (Plan(priority="capture", steps=(work, extraction, analyst)),),
            plan_id=uuid5(work.owner, "capture/0"),
        ).hold
        if allowance == -1:
            for _ in range(2):
                assert flow.capture(b, work, request, target).state == "unknown"
            assert len(calls) == 1
            assert read_checkpoint(path, run_id).budget.unresolved
            source_flow = object.__new__(SourceFlow)
            source_flow.owner = SimpleNamespace(budget=b)
            source_flow._release_failed_capture(work)
            assert not read_checkpoint(path, run_id).budget.holds
            return
        result = flow.capture(b, work, request, target)
        if allowance == 1:
            assert not result.capture
            assert len(calls) == 1
            assert flow.capture(b, work, request, target) == result
            assert len(calls) == 1
            source_flow = object.__new__(SourceFlow)
            source_flow.owner = SimpleNamespace(budget=b)
            source_flow._release_failed_capture(work)
            source_flow._release_failed_capture(work)
            ledger = read_checkpoint(path, run_id).budget
            assert not ledger.holds
            assert len(ledger.starts) == 1
            return
        assert result.capture
        snap = result.capture.snapshot
        assert snap.mapping.document
        assert snap.mapping.document.access == ("abstract_only" if browser else "full_text")
        start = snap.normalized_text.index("Drug X reduced mortality")
        assert snap.verify_span(
            start, start + len("Drug X reduced mortality"), "Drug X reduced mortality"
        )
        count = len(calls)
        assert count == (2 if browser or browser is None else 1)
        assert flow.capture(b, work, request, target) == result
        assert len(calls) == count
        assert work.key not in read_checkpoint(path, run_id).budget.holds


def test_academic_redirect_cannot_scrape_pmc(tmp_path: Path) -> None:
    calls = []

    def fetch(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(
            302, headers={"location": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/"}
        )

    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url="https://example.org/study", timeout_seconds=10)
    with owner(tmp_path / "restricted.sqlite") as budget:
        history, _, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions):
            append(budget.path, budget.run, event, NOW)
        template = service("capture")
        inputs = adapter.capture_input(request, budget.run.raw_claim)
        work = template.model_copy(
            update={
                "owner": history.actions[0].action_id,
                "bound": template.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        assert budget.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        result = capture_source(budget, work, adapter, request, target=Target(url=request.url))
        assert result.state == "failed" and result.result_json == "access_denied"
        assert calls == ["example.org"]


@pytest.mark.parametrize("use_fallback", [False, True])
def test_publisher_full_text_precedes_abstract_and_replays(
    tmp_path: Path, use_fallback: bool
) -> None:
    from decimal import Decimal

    from pydantic import SecretStr
    from test_v3_execution_settings import settings

    from researchassistant.contracts.v3_settings import V3ProviderBudget
    from researchassistant.providers.config import FirecrawlConfig
    from researchassistant.providers.firecrawl import FirecrawlAcquisitionAdapter
    from researchassistant.providers.model_choices import V3StageModelSelections
    from researchassistant.providers.v2_routing import V2RoutingConfig
    from researchassistant.providers.v3_budget import ServiceBound, Work
    from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
    from researchassistant.research.v2_orchestrator import _v3_budget_scope
    from researchassistant.research.v3_academic_flow import AcademicFlow

    config = settings()
    budgets = tuple(
        sorted(
            (
                V3ProviderBudget(provider="fixture", max_cost_usd=Decimal(0), max_requests=2),
                V3ProviderBudget(provider="ncbi", max_cost_usd=Decimal(0), max_requests=3),
                V3ProviderBudget(
                    provider="firecrawl", max_cost_usd=Decimal("0.02"), max_requests=2
                ),
            ),
            key=lambda b: b.provider,
        )
    )
    config = config.model_copy(
        update={"budgets": config.budgets.model_copy(update={"acquisition_budgets": budgets})}
    )
    calls = []

    def wigolo(request: httpx.Request) -> httpx.Response:
        calls.append("wigolo")
        if request.url.path == "/ra/network-policy":
            return httpx.Response(200, json={"identity": "ra-public-network-v1"})
        if use_fallback:
            return httpx.Response(200, json={"status": "failed"})
        return httpx.Response(
            200, json={"status": "ok", "markdown": "# Results\n\nDrug X reduced mortality."}
        )

    def firecrawl(request: httpx.Request) -> httpx.Response:
        calls.append("firecrawl")
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "# Results\n\nDrug X reduced mortality.",
                    "metadata": {"sourceURL": "https://example.org/study", "statusCode": 200},
                },
            },
        )

    primary = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    text="<html><script>void 0</script></html>",
                )
            )
        ),
        wigolo_client=httpx.Client(
            base_url="http://localhost", transport=httpx.MockTransport(wigolo)
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    fire_config = FirecrawlConfig(api_key=SecretStr("offline"))
    fire = FirecrawlAcquisitionAdapter(
        fire_config,
        client=httpx.Client(
            base_url=fire_config.base_url, transport=httpx.MockTransport(firecrawl)
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    fallback = V3FirecrawlAdapter(primary, fire, fire_config)
    flow = AcademicFlow(
        primary,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda _: pytest.fail("abstract should not be requested"))
        ),
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    path = tmp_path / "publisher.sqlite"
    with _v3_budget_scope(path, uuid4(), "Exact Claim", config, lambda: NOW, routing) as budget:
        history, _, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions):
            append(path, budget.run, event, NOW)
        request = ScrapeRequest(url="https://example.org/study", timeout_seconds=10)
        target = Target(url=request.url, pmid="456")
        inputs = primary.capture_input(request, budget.run.raw_claim)
        work = Work(
            owner=history.actions[0].action_id,
            round_number=6,
            stage="capture",
            bound=ServiceBound(
                provider="fixture",
                request_sha256=fingerprint(inputs),
                max_cost_usd=Decimal(0),
                basis="documented_free",
            ),
        )
        extraction, analyst = pair(budget)
        assert budget.choose(
            (Plan(priority="capture", steps=(work, extraction, analyst)),),
            plan_id=uuid5(work.owner, "capture/0"),
        ).hold
        result = flow.capture(budget, work, request, target, fallback=fallback)
        assert result.capture.snapshot.mapping.document.access == "full_text"
        assert ("firecrawl" in calls) == use_fallback
        count = len(calls)
        assert flow.capture(budget, work, request, target, fallback=fallback) == result
        assert len(calls) == count
