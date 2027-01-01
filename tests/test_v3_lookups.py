"""Only synthetic providers, a disposable locked run, and immutable local fixtures."""

from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import test_v3_findings as fixtures
from test_v3_budget import owner
from test_v3_execution_settings import settings

from researchassistant.agents.v3_link_scout import prepare_link_scout
from researchassistant.contracts.v3_actions import ActionHistory, Assignment
from researchassistant.contracts.v3_evidence import Extraction
from researchassistant.contracts.v3_lookup import (
    CitationReceipt,
    CitationTransportFailure,
    ParsedLookup,
)
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.contracts.v3_run import V3Run
from researchassistant.contracts.v3_settings import V3Setting, V3Settings
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_citations import choose_method, receipt
from researchassistant.research.v3_lookups import accept, lookup
from researchassistant.storage.v3_transactions import read_checkpoint

KEY = {"OPENALEX_API_KEY": "synthetic-key-private"}
SEED = Target(openalex="W12")


@contextmanager
def linked_report(
    path: Path, monkeypatch: pytest.MonkeyPatch, rid: UUID, work_id: str = "openalex:W12"
) -> Iterator[tuple[RunBudget, Assignment]]:
    from test_v3_handoffs import sample

    from researchassistant.research.v3_pursuits import investigate

    def identified(run: V3Run) -> tuple[ActionHistory, Assignment, Extraction]:
        h, a, e = sample(run)
        source = a.source.model_copy(update={"work_id": work_id})
        return h, a.model_copy(update={"source": source}), e

    monkeypatch.setattr(fixtures, "sample", identified)
    html = "".join(
        f'<h2>Results {i}</h2><p>According to <a href="https://example.org/source">the study</a>, '
        f"Exact Claim measured a {i}% effect in Zürich across the participating sites during "
        "the complete study period, with researchers observing comparable groups and "
        "carefully recording outcomes for all participants. "
        + ("The sites were similar in both groups at baseline. " * 21)
        + "</p>"
        for i in range(1, 13)
    )
    with fixtures.report(path, monkeypatch, rid, html=html) as (b, a):
        assert investigate(b, a.source.source_id)
        yield b, a


def options() -> V3Settings:
    s = settings()
    return s.model_copy(
        update={"ranking": (V3Setting(name="citation.openalex.storage", value=True), *s.ranking)}
    )


def test_selector_and_permissions() -> None:
    s = options()
    assert choose_method(s, SEED, "citing", {}) == "missing_credentials"
    assert choose_method(settings(), SEED, "cited", KEY) == "storage_denied"
    assert choose_method(s, Target(), "cited", KEY) == "missing_identity"
    disabled = s.expansion_permissions.model_copy(update={"citation_providers": ()})
    assert (
        choose_method(s.model_copy(update={"expansion_permissions": disabled}), SEED, "cited", KEY)
        == "disabled"
    )
    assert choose_method(s, SEED, "cited", KEY).provider == "openalex"


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_free_transport_failure_replays_without_another_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[httpx.HTTPError]
) -> None:
    from researchassistant.contracts.v3_settings import V3ProviderBudget

    def free_options() -> V3Settings:
        config = options()
        budgets = tuple(b for b in config.budgets.provider_budgets if b.provider != "pubmed")
        return config.model_copy(
            update={
                "expansion_permissions": config.expansion_permissions.model_copy(
                    update={"citation_providers": ("pubmed",)}
                ),
                "ranking": tuple(
                    sorted(
                        (
                            V3Setting(name="citation.pubmed.normalized_v1", value=True),
                            *config.ranking,
                        ),
                        key=lambda item: item.name,
                    )
                ),
                "budgets": config.budgets.model_copy(
                    update={
                        "provider_budgets": tuple(
                            sorted(
                                (
                                    *budgets,
                                    V3ProviderBudget(
                                        provider="pubmed", max_cost_usd=Decimal(0), max_requests=3
                                    ),
                                ),
                                key=lambda b: b.provider,
                            )
                        )
                    }
                ),
            }
        )

    monkeypatch.setattr(fixtures, "settings", free_options)
    path, rid, sends = tmp_path / "free-citation.db", uuid4(), []

    def send(request: httpx.Request) -> httpx.Response:
        sends.append(request)
        raise error("private transport detail")

    client = httpx.Client(transport=httpx.MockTransport(send))
    seed = Target(pmid="12345")
    with linked_report(path, monkeypatch, rid, "pmid:12345") as (budget, assignment):
        result = lookup(budget, assignment.source, seed, "citing", {}, client=client)
        assert isinstance(result, ParsedLookup) and result.status == "provider_failure"
        ledger = read_checkpoint(path, rid).budget
        assert not ledger.unresolved
        assert ledger.finishes[-1].state == "failed"
        assert ledger.finishes[-1].service_cost_usd == 0
        assert "private transport detail" not in ledger.finishes[-1].result_json
        failure = CitationTransportFailure.model_validate_json(ledger.finishes[-1].result_json)
        for change in ({"provider": "openalex"}, {"request_sha256": "b" * 64}):
            with pytest.raises(ValueError):
                receipt(result.intent, failure.model_copy(update=change).model_dump_json())
    with owner(path, run_id=rid) as budget:
        assert lookup(budget, assignment.source, seed, "citing", {}, client=client) == result
    assert len(sends) == 1


@pytest.mark.parametrize("mode", ["success", "empty", "rate", "unknown", "malformed"])
def test_physical_outcome_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    path = tmp_path / "citation.db"
    rid = uuid4()
    monkeypatch.setattr(fixtures, "settings", options)
    sends = []

    def send(request: httpx.Request) -> httpx.Response:
        sends.append(request.url.host)
        assert request.url.params["api_key"] == KEY["OPENALEX_API_KEY"]
        assert "Exact Claim" not in str(request.url)
        if mode == "unknown":
            raise httpx.ReadTimeout("synthetic")
        row = {
            "id": "https://openalex.org/W34",
            "title": "Original",
            "doi": "https://doi.org/10.1234/Original",
            "referenced_works": ["https://openalex.org/W12"],
        }
        return httpx.Response(
            429 if mode == "rate" else 200,
            headers={"Authorization": "hidden-header", "x-ratelimit-credits-used": "1"},
            json={} if mode == "malformed" else {"results": [] if mode == "empty" else [row, row]},
        )

    client = httpx.Client(transport=httpx.MockTransport(send))
    with linked_report(path, monkeypatch, rid) as (b, a):
        assert (
            lookup(b, a.source, SEED, "citing", {}, client=client).status == "missing_credentials"
        )
        assert not sends
        result = lookup(b, a.source, SEED, "citing", KEY, client=client)
        assert (
            result.status
            == dict(
                success="accepted",
                empty="no_useful_reference",
                unknown="interrupted",
                rate="rate_limited",
                malformed="provider_failure",
            )[mode]
        )
    if mode == "unknown":
        from researchassistant.contracts.v3_common import IncompatibleRun

        with (
            pytest.raises(IncompatibleRun, match="unresolved V3 transport"),
            owner(path, run_id=rid),
        ):
            pytest.fail("unknown outcome must block resume")
        assert read_checkpoint(path, rid).budget.unresolved and len(sends) == 1
        return
    with owner(path, run_id=rid) as b:
        assert lookup(b, a.source, SEED, "citing", KEY, client=client) == result
        cp = read_checkpoint(path, rid)
        assert (
            len(sends) == 1
            and "hidden-header" not in cp.model_dump_json()
            and KEY["OPENALEX_API_KEY"] not in cp.model_dump_json()
        )
        assert sum(s.quote.work.stage == "citation" for s in cp.budget.starts) == 1
        assert cp.budget.balance("provider/openalex/calls").spent == 1
        assert isinstance(result, ParsedLookup)
        raw = CitationReceipt.model_validate_json(cp.budget.finishes[-1].result_json)
        assert "body" not in raw.model_dump()
        for change in ({"provider": "pubmed"}, {"request_sha256": "b" * 64}):
            with pytest.raises(ValueError):
                receipt(result.intent, raw.model_copy(update=change).model_dump_json())
        if mode == "success":
            assert len(result.targets) == 1
            (p,) = accept(b, result)
            assert p.relation == "citing" and p.action
            assert prepare_link_scout(b, p).plan.owner == p.action.action_id
            assert not cp.settlements
            with pytest.raises(ValueError):
                accept(b, result.model_copy(update={"targets": ()}))


def test_shared_last_request_and_inverse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from decimal import Decimal

    from test_v3_budget import followup

    from researchassistant.platform_support.desktop_settings import (
        CitationProvider,
        V3InterfaceSettings,
    )
    from researchassistant.providers.v3_admission import ServiceResult
    from researchassistant.research.v3_settings import citation_permissions

    pref = V3InterfaceSettings(
        seedExpansionEnabled=True,
        useOpenAlex=False,
        useSerper=True,
        useExa=True,
        citationProviders=(CitationProvider.OPENALEX,),
    )
    perm, flags = citation_permissions(pref, allow_storage=frozenset({"openalex"}))
    s = options()
    config = V3Settings.model_validate(
        s.model_copy(
            update={
                "providers": tuple(p for p in s.providers if p.provider in {"exa", "serper"}),
                "expansion_permissions": perm,
                "ranking": flags,
                "budgets": s.budgets.model_copy(
                    update={
                        "provider_budgets": tuple(
                            p
                            for p in s.budgets.provider_budgets
                            if p.provider in {"exa", "serper", "openalex"}
                        )
                    }
                ),
            }
        )
    )
    assert choose_method(config, SEED, "cited", KEY).provider == "openalex"
    inverse, _ = citation_permissions(
        pref.model_copy(update={"useOpenAlex": True, "citationProviders": ()}),
        allow_storage=frozenset({"openalex"}),
    )
    assert (
        choose_method(s.model_copy(update={"expansion_permissions": inverse}), SEED, "cited", KEY)
        == "disabled"
    )
    restricted = s.model_copy(
        update={
            "providers": tuple(
                p.model_copy(update={"request_limit": 1}) if p.provider == "openalex" else p
                for p in s.providers
            ),
            "budgets": s.budgets.model_copy(
                update={
                    "provider_budgets": tuple(
                        p.model_copy(update={"max_requests": 1}) if p.provider == "openalex" else p
                        for p in s.budgets.provider_budgets
                    )
                }
            ),
        }
    )
    monkeypatch.setattr(fixtures, "settings", lambda: restricted)
    with linked_report(tmp_path / "shared.db", monkeypatch, uuid4()) as (b, a):
        held = followup(b, extra=False).hold
        page = next(q.work for q in held.quotes if q.work.stage == "page")
        b.dispatch_service(
            page,
            concrete=lambda: page.bound,
            send=lambda _: ServiceResult(state="completed", cost_usd=Decimal("0.001")),
        )
        client = httpx.Client(
            transport=httpx.MockTransport(lambda _: pytest.fail("unauthorized send"))
        )
        assert lookup(b, a.source, SEED, "cited", KEY, client=client).status == "budget"


def test_restart_after_hold_resolves_one_backward_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid5

    from researchassistant.contracts.v3_lookup import LookupIntent
    from researchassistant.providers.v3_budget import Plan
    from researchassistant.providers.v3_citations import lookup_work, request_hash
    from researchassistant.research.v3_lookups import resolve_links
    from researchassistant.storage.v3_transactions import append

    path = tmp_path / "hold.db"
    rid = uuid4()
    monkeypatch.setattr(fixtures, "settings", options)
    sends = []

    def send(req: httpx.Request) -> httpx.Response:
        sends.append(req.url.path)
        if req.url.path.endswith("W12"):
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W12",
                    "referenced_works": ["https://openalex.org/W123"],
                },
            )
        return httpx.Response(
            200, json={"id": "https://openalex.org/W123", "doi": "10.1234/backward"}
        )

    client = httpx.Client(transport=httpx.MockTransport(send))
    with linked_report(path, monkeypatch, rid) as (b, a):
        q = choose_method(b.run.settings, SEED, "cited", KEY)
        intent = LookupIntent(
            parent=a.source, round_number=a.round_number, lookup=q, request_sha256=request_hash(q)
        )
        append(path, b.run, intent, b.clock())
        assert b.choose(
            (Plan(priority="citation", steps=(lookup_work(intent),)),),
            plan_id=uuid5(intent.owner, "hold"),
        ).hold
    with owner(path, run_id=rid) as b:
        parsed = lookup(b, a.source, SEED, "cited", KEY, client=client)
        results = resolve_links(b, parsed, KEY, client=client)
        assert results[-1].relation == "cited" and results[-1].action
        assert results[-1].target.doi == "10.1234/backward"
        assert sends == ["/works/W12", "/works/W123"]


def test_forward_capture_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_v3_budget import service
    from test_v3_grouped import Analyst
    from test_v3_scout import FakeScout

    from researchassistant.agents.v2_deep_analysis import analyze_v3_sources
    from researchassistant.agents.v3_analysis import analyst_template
    from researchassistant.agents.v3_discovery import scout_batch
    from researchassistant.agents.v3_link_scout import capture_link
    from researchassistant.agents.v3_passages import prepare_source
    from researchassistant.contracts.scraping import ScrapeRequest
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_findings import FindingsResponse
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig
    from researchassistant.providers.v3_budget import Plan
    from researchassistant.storage.v3_projection import validated

    monkeypatch.setattr(fixtures, "settings", options)
    row = {
        "id": "https://openalex.org/W34",
        "doi": "10.1234/forward",
        "title": "Unverified discovery lead",
        "referenced_works": ["https://openalex.org/W12"],
    }
    provider = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"results": [row]}))
    )
    html = (
        "<p>Exact Claim measured a 4% effect across the participating sites "
        "during the complete study period, with comparable groups and recorded observations.</p>"
        * 12
    )
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, headers={"content-type": "text/html"}, text=html)
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with linked_report(tmp_path / "evidence.db", monkeypatch, uuid4()) as (b, a):
        parsed = lookup(b, a.source, SEED, "citing", KEY, client=provider)
        (p,) = accept(b, parsed)
        scout_batch(b, prepare_link_scout(b, p), 0, FakeScout(b))
        assert not validated(read_checkpoint(b.path, b.run.run_id)).evidence
        request = ScrapeRequest(url=p.target.location, timeout_seconds=10)
        base = service("capture")
        w = base.model_copy(
            update={
                "owner": p.action.action_id,
                "bound": base.bound.model_copy(
                    update={
                        "request_sha256": fingerprint(
                            adapter.capture_input(request, b.run.raw_claim)
                        )
                    }
                ),
            }
        )
        assert b.choose((Plan(priority="capture", steps=(w,)),), plan_id=uuid4()).hold
        snapshot = capture_link(b, p, w, adapter, request).capture.snapshot
        ref = a.source.model_copy(
            update={
                "source_id": uuid4(),
                "work_id": p.work_id,
                "snapshot_id": snapshot.snapshot_id,
                "snapshot_sha256": snapshot.snapshot_sha256,
            }
        )
        assignment = prepare_source(b, ref, (p.action.action_id,), analyst_template(b, ref, 6))
        analyst = Analyst([FindingsResponse(candidates=fixtures.proposals(assignment)[:1])])
        state = analyze_v3_sources(b, (assignment,), lambda: analyst)
        (finding,) = validated(state).evidence
        assert finding.source == ref and "4% effect" in finding.candidate.quotes[0].location.text
