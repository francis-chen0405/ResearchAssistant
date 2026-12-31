"""Measure a synthetic production-composition run without network access.

Run with PYTHONPATH=backend/src .venv/bin/python scripts/benchmark_v3_timing.py.
For a baseline, point PYTHONPATH at the parent of the preserved backend package.
Setup includes client construction. Wall time includes run creation, settlement
and drain. Executor spans include nested submissions, so their summed times can
exceed wall time. Slot waits include immediate acquisition overhead. The
reference in report-0 points at already discovered report-1, which is not
separately pursued. No status polling is performed.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

from researchassistant.agents import v3_passages
from researchassistant.common.retrieval import LocalSearch
from researchassistant.contracts.model_contracts import (
    DiscoveryProvider,
    ResearchControls,
)
from researchassistant.contracts.query_planning import (
    V2QueryConceptGroup,
    V2QueryConcepts,
)
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_evidence import Settlement
from researchassistant.contracts.v3_synthesis import Draft, Interpretation, Statement
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.run_scheduler import POLICY, RunScheduler
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.providers.v3_budget import BudgetFinish
from researchassistant.research.v2_orchestrator import run_v3_production_pipeline
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_projection import validated
from researchassistant.storage.v3_rows import rows

NOW = datetime(2026, 12, 13, tzinfo=UTC)
DELAYS = dict(model=0.025, page=0.08, openalex=0.01, capture=0.035, slow_capture=0.3)


class Meter:
    def __init__(self) -> None:
        self.lock = Lock()
        self.started = 0.0
        self.times = defaultdict(list)
        self.active = self.peak = 0
        self.last_transport = 0.0
        self.first_admission = None
        self.captures: dict[UUID, float] = {}
        self.admissions: dict[str, float] = {}

    @contextmanager
    def span(self, name: str, transport: bool = False) -> Iterator[None]:
        start = monotonic()
        if transport:
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
        try:
            yield
        finally:
            end = monotonic()
            with self.lock:
                self.times[name].append(end - start)
                if transport:
                    self.active -= 1
                    self.last_transport = max(self.last_transport, end)

    def delay(self, name: str, duration: float) -> None:
        with self.span("provider/" + name, transport=True):
            sleep(duration)

    def summary(self) -> dict[str, dict[str, int | float]]:
        with self.lock:
            return {
                k: dict(count=len(v), summed_seconds=sum(v)) for k, v in sorted(self.times.items())
            }


@contextmanager
def instrument(meter: Meter) -> Iterator[None]:
    original_submit = ThreadPoolExecutor.submit
    original_service_slot = RunScheduler.service_slot
    original_slot = RunScheduler.model_slot
    original_transaction = journal._journal_transaction
    original_score = LocalSearch.score
    original_append = journal.append
    original_rank = v3_passages.rank_passages

    def submit(
        owner: ThreadPoolExecutor, function: Callable[..., object], *args: object, **kwargs: object
    ) -> Future[object]:
        queued = monotonic()

        def run() -> object:
            with meter.lock:
                meter.times["queue_wait/executor"].append(monotonic() - queued)
            with meter.span("active_work/executor"):
                return function(*args, **kwargs)

        return original_submit(owner, run)

    @contextmanager
    def service_slot(owner: RunScheduler, *args: object, **kwargs: object) -> Iterator[None]:
        with ExitStack() as stack:
            with meter.span("budget_wait/service_slot"):
                stack.enter_context(original_service_slot(owner, *args, **kwargs))
            yield

    @contextmanager
    def slot(owner: RunScheduler, *args: object, **kwargs: object) -> Iterator[Callable[[], None]]:
        with ExitStack() as stack:
            with meter.span("budget_wait/model_slot"):
                free = stack.enter_context(original_slot(owner, *args, **kwargs))
            yield free

    @contextmanager
    def transaction(*args: object, **kwargs: object) -> Iterator[object]:
        with meter.span("journal_transaction"):
            with original_transaction(*args, **kwargs) as result:
                yield result

    def append(
        path: Path, identity: journal.V3Run, event: journal.Event, created_at: datetime
    ) -> journal.Receipt:
        result = original_append(path, identity, event, created_at)
        elapsed = monotonic() - meter.started
        if isinstance(event, BudgetFinish) and event.capture:
            with meter.lock:
                meter.captures.setdefault(event.capture.snapshot.snapshot_id, elapsed)
        settlement = (
            event
            if isinstance(event, Settlement)
            else (
                event.outcome.result if isinstance(event, BudgetFinish) and event.outcome else None
            )
        )
        if isinstance(settlement, Settlement) and any(
            i.state == "admitted" for i in settlement.items
        ):
            with meter.lock:
                if meter.first_admission is None:
                    meter.first_admission = elapsed
                for item in settlement.items:
                    if item.state == "admitted":
                        meter.admissions.setdefault(item.finding_id, elapsed)
        return result

    def rank(*args: object, **kwargs: object) -> object:
        with meter.span("passage_scoring"):
            return original_rank(*args, **kwargs)

    def score(*args: object, **kwargs: object) -> object:
        with meter.span("local_retrieval"):
            return original_score(*args, **kwargs)

    with (
        patch.object(ThreadPoolExecutor, "submit", submit),
        patch.object(RunScheduler, "service_slot", service_slot),
        patch.object(RunScheduler, "model_slot", slot),
        patch.object(journal, "_journal_transaction", transaction),
        patch.object(journal, "append", append),
        patch.object(v3_passages, "rank_passages", rank),
        patch.object(LocalSearch, "score", score),
    ):
        yield


def concepts(term: str) -> V2QueryConcepts:
    return V2QueryConcepts(purpose="broad", required_concepts=(V2QueryConceptGroup(concept=term),))


def judgment(fid: str) -> dict[str, object]:
    return dict(
        finding_id=fid,
        statement="The study measured a change across sites.",
        relationship="challenges",
        limitations=[],
        addressed_gap_ids=[],
        axes=dict(
            entailment=5,
            evidence_quality=4,
            relevance=5,
            directness=4,
            quotation_usefulness=4,
        ),
        review=dict(claim_fit=4, basis="outcome", methodology=["Comparable baseline groups."]),
    )


def run(tmp_path: Path, *, reviewed: bool = False) -> None:
    setup = monotonic()
    expansion, stop = True, False

    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("external network must not be used")

    calls: Counter[str] = Counter()
    meter = Meter()

    def model(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        message = payload["messages"][0]["content"]
        kind = message.split("Requested Pydantic artifact: ", 1)[1].splitlines()[0]
        data = json.loads(
            message.split("<APPLICATION_CONTROLLED_STAGE_INPUT>\n", 1)[1].split(
                "\n</APPLICATION_CONTROLLED_STAGE_INPUT>", 1
            )[0]
        )
        meter.delay(kind, DELAYS["model"])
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
                    dict(
                        item_id=c["item_id"],
                        decision="retrieve",
                        rationale="Relevant fixture",
                    )
                    | (
                        dict(estimate="unclear", reference_field=None, reference_text=None)
                        if kind == "V3ScoutBatch"
                        else {}
                    )
                    for c in data["candidates"]
                ],
            )
        elif kind == "V2SourceSelectionModelOutput":
            answer = dict(
                recommendations=[
                    dict(source_id=c["item_id"], rationale="Fixture relevant", gap_ids=[])
                    for c in data["candidates"][:3]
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
        elif kind == "Draft" and not reviewed:
            raise httpx.ReadTimeout("simulated unknown draft outcome")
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
            answer = dict(
                draft_sha256=data["draft_sha256"],
                statements=[
                    dict(statement_id=sid, failed=[], reason="Checked against the passages")
                    for sid in data["statement_ids"]
                ],
                global_failures=[],
                reason="Checked the complete draft",
            )
        else:
            raise AssertionError(kind)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "service_tier": "default",
                "choices": [
                    {
                        "message": {"content": json.dumps(answer)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 100,
                    "total_tokens": 200,
                },
            },
        )

    def search(req: httpx.Request) -> httpx.Response:
        meter.delay("page", DELAYS["page"])
        calls["page"] += 1
        assert json.loads(req.content)["numResults"] == 10
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [
                    {
                        "url": f"https://example.org/report-{i}",
                        "title": f"Exact Claim study {i}",
                    }
                    for i in range(5)
                ],
            },
        )

    def empty_search(req: httpx.Request) -> httpx.Response:
        meter.delay("openalex", DELAYS["openalex"])
        calls["openalex"] += 1
        return httpx.Response(200, json={"meta": {"cost_usd": 0.001}, "results": []})

    def source(req: httpx.Request) -> httpx.Response:
        meter.delay(
            "capture",
            DELAYS["slow_capture"] if req.url.path == "/report-0" else DELAYS["capture"],
        )
        calls["capture"] += 1
        calls[req.url.path] += 1
        if req.url.path == "/report-4":
            return httpx.Response(404)
        reference = " See https://example.org/report-1. " if req.url.path == "/report-0" else ""
        html = (
            "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
            "participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
            + reference
            + f"Study location {req.url.path}. "
            + "The groups were similar at baseline. " * 50
            + "</p>"
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    multi, expansion, stop, linked = True, True, False, False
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
        {
            "LUNA_API_KEY": "fixture",
            "EXA_API_KEY": "fixture",
            "OPENALEX_API_KEY": "fixture",
        },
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
            base_url="https://api.openalex.org",
            transport=httpx.MockTransport(empty_search),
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
            clock=lambda: NOW,
        )
        started = monotonic()
        meter.started = started
        with instrument(meter), patch("socket.socket.connect", no_network):
            result = run_v3_production_pipeline("Exact Claim", **kwargs)
        elapsed = monotonic() - started
        # Retrospective fixture oracle. A title, Scout pick or bare admission
        # cannot establish that the displayed primary actually contains the result.
        inventory = rows(result, validated(result))
        admitted = [(r, f) for r in inventory if r.section == "analyzed" for f in r.findings]
        supports = [(r, f) for r, f in admitted if f.relationship == "supports"]
        usable = [
            (r, f)
            for r, f in supports
            if any(
                q.role == "primary" and "measured a 5% effect in Zürich" in q.text for q in f.quotes
            )
        ]
        print(
            json.dumps(
                {
                    "settings": {
                        "delays_seconds": DELAYS,
                        "workers": str(POLICY),
                        "polling": "none",
                        "metadata_depth": 10,
                        "providers": [p.value for p in providers],
                    },
                    "setup_seconds": started - setup,
                    "wall_seconds": elapsed,
                    "first_useful_capture_seconds": min(
                        (meter.captures[f.snapshot_id] for _, f in usable), default=None
                    ),
                    "first_analyzed_support_seconds": min(
                        (meter.admissions[f.finding_id] for _, f in usable), default=None
                    ),
                    "supporting_urls": sorted({r.url for r, _ in usable if r.url}),
                    "supporting_works": len({r.work_id for r, _ in usable}),
                    "qualifies": sum(f.relationship == "qualifies" for _, f in admitted),
                    "support_missing_fixture_result": len(supports) - len(usable),
                    "mock_transport_attempts": sum(
                        n for k, n in calls.items() if not k.startswith("/")
                    ),
                    "known_usd": str(
                        sum(b.spent for b in result.budget.balances if b.resource.endswith("/usd"))
                    ),
                    "unmeasured": len(result.budget.unmeasured),
                    "unresolved": len(result.budget.unresolved),
                    "finish_states": Counter(f.state for f in result.budget.finishes),
                    "calls": calls,
                    "post_transport_drain_seconds": monotonic() - meter.last_transport,
                    "first_admission_seconds": meter.first_admission,
                    "peak_transport": meter.peak,
                    "timings": meter.summary(),
                    "admitted": sum(
                        i.state == "admitted" for s in result.settlements for i in s.items
                    ),
                    "completed_sources": len(result.completed_sources),
                    "linked": len(result.linked),
                    "released": bool(result.release and result.release.publication),
                    "review": result.release.review_status if result.release else None,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reviewed",
        action="store_true",
        help="Supply a valid draft and independent mock review instead of an unknown draft outcome",
    )
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        run(Path(tmp), reviewed=args.reviewed)
