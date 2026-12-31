"""Optional synthetic production smoke diagnostics. Run with backend/src on PYTHONPATH.

No acceptance verdict is possible. The isolated V2 and current V3 use a shared
authored corpus, but their provider adapters and scheduling controls differ.
"""

from __future__ import annotations

import json
import subprocess
import sys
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
from uuid import uuid4

import httpx

from evaluations.v3_smoke_corpus import CLAIM, RECORDS, SOURCE_TEXT, corpus_digest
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
from researchassistant.platform_support.desktop_settings import V3InterfaceSettings
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.llm import LLMStage
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.run_scheduler import POLICY, RunScheduler
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.providers.v3_budget import BudgetFinish, BudgetSnapshot
from researchassistant.research.v2_orchestrator import run_v3_production_pipeline
from researchassistant.storage import v3_transactions as journal

NOW = datetime(2026, 12, 13, tzinfo=UTC)
DELAYS = dict(model=0, page=0, openalex=0, capture=0, slow_capture=0)


def stage_meter(budget: BudgetSnapshot) -> dict[str, dict[str, int | str | None]]:
    """Aggregate synthetic model receipts, keeping unmeasured charges unknown."""
    stages = {stage.value for stage in LLMStage}
    finishes = {finish.physical_id: finish for finish in budget.finishes}
    grouped = defaultdict(list)
    for start in budget.starts:
        stage = start.quote.work.stage
        if stage in stages:
            finish = finishes.get(start.physical_id)
            grouped[stage].append(finish.usage if finish else None)
    result = {}
    for stage, usages in sorted(grouped.items()):
        costs = [u.cost_usd if u else None for u in usages]
        tokens = [
            u.input_tokens + u.output_tokens
            if u and u.input_tokens is not None and u.output_tokens is not None
            else None
            for u in usages
        ]
        result[stage] = {
            "physical_calls": len(usages),
            "tokens": sum(tokens) if all(t is not None for t in tokens) else None,
            "usd": str(sum(costs, Decimal(0))) if all(c is not None for c in costs) else None,
        }
    return result


class Meter:
    def __init__(self) -> None:
        self.lock = Lock()
        self.started = 0.0
        self.times = defaultdict(list)
        self.active = self.peak = 0
        self.last_transport = 0.0
        self.first_admission = None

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
                    meter.first_admission = monotonic() - meter.started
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
        statement=(
            "Surveyed adults reported course completion more often in the regional "
            "program than with standard materials."
        ),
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
        review=dict(claim_fit=4, basis="attributed", methodology=["Comparable baseline groups."]),
    )


def run(tmp_path: Path) -> dict[str, object]:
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
                        description="A study measuring course completion in the regional program",
                        impact="Reported completion may differ from the program's causal effect",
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
                        proposition=(
                            "Surveyed adults reported course completion more often in the regional "
                            "program than with standard materials."
                        ),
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
        elif kind == "Draft":
            answer = dict(
                statements=[
                    dict(
                        finding_id=f["finding_id"],
                        ledger_id=f["ledger_id"],
                        source_id=f["source_id"],
                        passage_indexes=[0],
                        relationship=f["relationship"],
                        text=f["statement"],
                        quote=None,
                        qualifiers=f["qualifiers"],
                    )
                    for f in data["findings"]
                ],
                gap_ids=data["evidence_status"]["unresolved_gap_ids"],
                interpretation=(
                    dict(
                        finding_ids=[f["finding_id"] for f in data["findings"]],
                        text="The observed comparison suggests higher reported completion, "
                        "with limits on causal interpretation.",
                    )
                    if data["evidence_status"]["status"] != "insufficient"
                    else None
                ),
            )
        elif kind == "ReviewResponse":
            answer = dict(
                draft_sha256=data["draft_sha256"],
                statements=[
                    dict(statement_id=sid, failed=[], reason="Fixture review")
                    for sid in data["statement_ids"]
                ],
                global_failures=[],
                reason="Fixture review",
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
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [
                    {
                        "url": RECORDS[i][0],
                        "title": RECORDS[i][1],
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
            DELAYS["slow_capture"]
            if req.url.path == "/regional-evaluation-0"
            else DELAYS["capture"],
        )
        calls["capture"] += 1
        calls[req.url.path] += 1
        html = f"<p>{SOURCE_TEXT} Capture location: {req.url}.</p>"
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    expansion, stop, linked = True, False, False
    providers = (DiscoveryProvider.EXA,)
    controls = ResearchControls(
        discovery_providers=providers,
        metadata_depth=30,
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
        with (
            instrument(meter),
            patch("socket.socket.connect", no_network),
            patch("socket.getaddrinfo", no_network),
        ):
            result = run_v3_production_pipeline(CLAIM, **kwargs)
        elapsed = monotonic() - started
        return {
            "settings": {
                "delays_seconds": DELAYS,
                "workers": str(POLICY),
                "stage_models": V3StageModelSelections().model_dump(mode="json"),
                "ceilings": factory.ceilings.model_dump(mode="json"),
                "polling": "none",
                "metadata_depth": 30,
                "providers": [p.value for p in providers],
            },
            "setup_seconds": started - setup,
            "wall_seconds": elapsed,
            "calls": calls,
            "post_transport_drain_seconds": monotonic() - meter.last_transport,
            "first_admission_seconds": meter.first_admission,
            "peak_transport": meter.peak,
            "timings": meter.summary(),
            "withheld_reasons": [
                i.reason for s in result.settlements for i in s.items if i.state != "admitted"
            ],
            "admitted": sum(i.state == "admitted" for s in result.settlements for i in s.items),
            "completed_sources": len(result.completed_sources),
            "linked": len(result.linked),
            "released": result.release is not None,
            "state": "released" if result.release else "unreleased",
            "sources": [r.model_dump(mode="json") for r in result.release.rankings]
            if result.release
            else None,
            "publication": result.release.publication.model_dump(mode="json")
            if result.release and result.release.publication
            else None,
            "findings": [
                {
                    "source_id": str(s.group.source.source_id),
                    "item": i.model_dump(mode="json"),
                }
                for s in result.settlements
                for i in s.items
            ],
            "budget": result.budget.progress().model_dump(mode="json"),
            "model_stage_meter": stage_meter(result.budget),
        }


def main() -> None:
    from evaluations.v3_baseline import COMMIT, MANIFEST, export, inventory, validate
    from evaluations.v3_comparison_v2 import identity, production_identity

    manifest = validate(MANIFEST.read_bytes())
    with export() as root:
        if inventory(root) != manifest["source_sha256"]:
            raise ValueError("frozen V2 export identity mismatch")
        child = Path(__file__).with_name("v3_smoke_v2.py").resolve()
        child_start = monotonic()
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(child)],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        child_elapsed = monotonic() - child_start
        baseline = json.loads(proc.stdout)
    with TemporaryDirectory() as tmp:
        candidate = run(Path(tmp))
    print(
        json.dumps(
            {
                "origin": "synthetic",
                "verdict": "diagnostic_only_unpaired_non_acceptance",
                "reason": (
                    "Different provider adapters, budgets, scheduling and discovery controls; "
                    "no human review."
                ),
                "v2_commit": COMMIT,
                "v3_checkout": identity(),
                "v3_production_identity": production_identity(),
                "v2_process_seconds_including_startup_and_drain": child_elapsed,
                "corpus_sha256": corpus_digest(),
                "network": "blocked; all provider responses are synthetic",
                "claim": CLAIM,
                "directions": ["support"],
                "v2": baseline,
                "v3": candidate,
            },
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
