"""Offline role separation, six rounds and late settlement through the shared SQLite owner."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
from pydantic import BaseModel, SecretStr
from test_v3_budget import Adapter, service
from test_v3_director import decision
from test_v3_execution_settings import settings
from test_v3_findings import proposals
from test_v3_grouped import Analyst
from test_v3_handoffs import NOW
from test_v3_scout import FakeScout

from researchassistant.agents.v2_deep_analysis import analyze_v3_sources
from researchassistant.agents.v3_analysis import analyst_template
from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_discovery import scout_batch
from researchassistant.agents.v3_passages import extraction_request, prepare_source
from researchassistant.agents.v3_search import Capacity
from researchassistant.common.retrieval import retrieval_settings
from researchassistant.contracts.model_contracts import DiscoveryProvider, ModelUsageMetadata
from researchassistant.contracts.query_planning import (
    V2InitialPlannerConceptsOutput,
    V2QueryConceptGroup,
    V2QueryConcepts,
)
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_director import Opportunities, ReviewResult
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.contracts.v3_settings import V3Setting
from researchassistant.contracts.v3_synthesis import (
    Draft,
    Interpretation,
    ReviewInput,
    ReviewResponse,
    Statement,
    StatementReview,
    SynthesisInput,
)
from researchassistant.contracts.v3_transition import (
    ActionDone,
    OpenRound,
    RoundSettled,
    SearchAnswer,
    SearchProposal,
)
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig, ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.research.v2_orchestrator import _v3_budget_scope, _v3_round_scope
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.storage.v3_checkpoint import Checkpoint


def concepts(term: str) -> V2QueryConcepts:
    return V2QueryConcepts(purpose="broad", required_concepts=(V2QueryConceptGroup(concept=term),))


class Roles(Adapter):
    def __init__(self, b: RunBudget) -> None:
        super().__init__(b)
        self.calls = Counter()

    def generate(self, r: LLMRequest) -> BaseModel:
        self.calls[r.stage] += 1
        if r.stage == LLMStage.SYNTHESIZER:
            data = r.input_artifact
            assert isinstance(data, SynthesisInput)
            return Draft(
                statements=tuple(
                    Statement(
                        finding_id=f.finding_id,
                        ledger_id=f.ledger_id,
                        source_id=f.source_id,
                        passage_indexes=(0,),
                        relationship=f.relationship,
                        text=f.passages[0].text[:1000],
                        qualifiers=f.qualifiers,
                    )
                    for f in data.findings
                ),
                gap_ids=data.evidence_status.unresolved_gap_ids,
                interpretation=Interpretation(
                    finding_ids=tuple(f.finding_id for f in data.findings),
                    text="The findings describe the measured effect within the study scope.",
                )
                if data.evidence_status.status != "insufficient"
                else None,
            )
        if r.stage == LLMStage.REVIEWER:
            data = r.input_artifact
            assert isinstance(data, ReviewInput)
            return ReviewResponse(
                draft_sha256=data.draft_sha256,
                statements=tuple(
                    StatementReview(statement_id=i, failed=(), reason="Checked")
                    for i in data.statement_ids
                ),
                global_failures=(),
                reason="Checked against the passages",
            )
        if r.stage == LLMStage.PLANNER:
            return V2InitialPlannerConceptsOutput(
                scope_interpretations=(
                    {
                        "description": "Direct evidence for the exact claim",
                        "impact": "An adjacent topic alone is insufficient",
                    },
                ),
                queries=tuple(
                    concepts(lane.strategy.replace("_", " "))
                    for lane in r.input_artifact.search_lanes
                ),
            )
        if r.stage == LLMStage.GAP_ANALYSIS:
            return decision(r.input_artifact.view.gaps[0])
        assert r.stage == LLMStage.SEARCH_AGENT
        data = r.input_artifact
        return SearchAnswer(
            queries=(
                SearchProposal(
                    gap_id=data.priorities[0].gap_id,
                    provider=DiscoveryProvider.EXA,
                    concepts=concepts(f"new comparison {data.round_number}"),
                ),
            )
        )


def opportunities(cp: Checkpoint) -> Opportunities:
    n = sum(isinstance(e, OpenRound) for e in cp.rounds)
    return Opportunities(
        round_number=n or 1, started=bool(n), promising=0, transition=True, productive=True
    )


@contextmanager
def session(
    path: Path, rid: UUID, *, claim: str = "Exact Claim"
) -> Iterator[tuple[RoundCoordinator, Roles]]:
    s = settings()
    p = next(p for p in s.providers if p.provider == "exa").model_copy(
        update={"mode": "provider_default", "request_limit": 12}
    )
    money = next(p for p in s.budgets.provider_budgets if p.provider == "exa").model_copy(
        update={"max_requests": 12}
    )
    s = s.model_copy(
        update={
            "expansion_permissions": s.expansion_permissions.model_copy(
                update={"citation_providers": ()}
            ),
            "providers": (p,),
            "directions": ResearchDirections(),
            "local_retrieval": retrieval_settings(False),
            "budgets": s.budgets.model_copy(update={"provider_budgets": (money,)}),
            "ranking": (V3Setting(name="discovery.exa.storage", value=True),),
        }
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(path, rid, claim, s, lambda: NOW, routing) as b:
        roles = Roles(b)
        with _v3_round_scope(
            b, planner=roles, director=roles, search=roles, opportunities=opportunities
        ) as owner:
            yield owner, roles


def capacity(b: RunBudget, n: int) -> Capacity:
    sid = uuid5(uuid5(b.run.run_id, f"round/{n}"), "source")
    source = SourceRef(
        run=b.run.ref,
        source_id=sid,
        work_id="template",
        snapshot_id=uuid4(),
        snapshot_sha256=digest("stub"),
    )
    from researchassistant.research.v3_capacity import scout_minimum
    from researchassistant.storage.v3_transactions import read_checkpoint

    scout = scout_minimum(b, read_checkpoint(b.path, b.run.run_id), n)
    capture = service("capture")
    capture = capture.model_copy(
        update={
            "bound": capture.bound.model_copy(
                update={"max_cost_usd": 0, "basis": "documented_free"}
            )
        }
    )
    return Capacity(
        scout=scout,
        capture=capture,
        extraction=b.model_work(extraction_request(b, source, (), 3), owner=sid, round_number=n),
        analysis=analyst_template(b, source, n),
        available=1,
    )


def next_round(o: RoundCoordinator, n: int) -> OpenRound:
    c = capacity(o.budget, n)
    job = o.advance(c)
    assert job
    if n > 1:
        review = job.result()
        assert isinstance(review, ReviewResult) and review.authorization
        job = o.advance(c)
        assert job
    opened = job.result()
    assert isinstance(opened, OpenRound) and opened.number == n
    return opened


def test_empty_rounds_continue_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "two.db"
    rid = uuid4()
    with session(path, rid) as (o, r):
        first = next_round(o, 1)
        assert len(first.searches) == 1 and r.calls == {LLMStage.PLANNER: 1}
    with session(path, rid) as (o, r):
        second = next_round(o, 2)
        o.complete(ActionDone(action_id=second.searches[0].action.action_id, outcome="empty"))
        assert o.reconcile() is None
        o.complete(ActionDone(action_id=first.searches[0].action.action_id, outcome="empty"))
        assert o.reconcile() is None
        for n in range(3, 7):
            opened = next_round(o, n)
            o.complete(ActionDone(action_id=opened.searches[0].action.action_id, outcome="empty"))
        assert o.reconcile().reason == "six_rounds"
        assert o.advance(capacity(o.budget, 6)) is None
        assert r.calls == {LLMStage.GAP_ANALYSIS: 5, LLMStage.SEARCH_AGENT: 5}
        assert not o.director.checkpoint().budget.holds


def test_diminishing_returns_requires_prior_improvement(tmp_path: Path) -> None:
    from researchassistant.storage.v3_transitions import two_misses

    with session(tmp_path / "progress.db", uuid4()) as (owner, _):
        for n in range(1, 4):
            opened = next_round(owner, n)
            owner.complete(
                ActionDone(action_id=opened.searches[0].action.action_id, outcome="empty")
            )
        settled = tuple(
            e for e in owner.director.checkpoint().rounds if isinstance(e, RoundSettled)
        )
        assert not two_misses(settled)
        first = settled[0].model_copy(
            update={
                "progress": settled[0].progress.model_copy(
                    update={"new_findings": (digest("finding"),)}
                )
            }
        )
        assert two_misses((first, *settled[1:]))


def test_no_capacity(tmp_path: Path) -> None:
    with session(tmp_path / "none.db", uuid4()) as (o, r):
        assert o.advance(capacity(o.budget, 1).model_copy(update={"available": 0})) is None
        assert o.reconcile().reason == "capacity"
        assert not r.calls


def admit(o: RoundCoordinator, opened: OpenRound, *, sections: int = 1) -> None:
    n = opened.number
    b = o.budget
    s = opened.searches[0]
    action = s.action
    url = f"https://example.org/report-{n}"

    def page(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": url, "title": f"Study {n}"}],
            },
        )

    exa = ExaSearchAdapter(
        ExaConfig(api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(page), base_url="https://api.exa.ai"),
    )
    result = o.page(s, exa).result()
    batch = o.prepare_scout(s, result, capacity=1)
    assert scout_batch(b, batch, 0, FakeScout(b)).items
    html = (
        f"<h2>Results {n}</h2><p>Exact Claim measured a {n}% effect in Zürich across "
        "the participating sites during the complete study period, with researchers observing "
        "comparable groups and carefully recording outcomes for all participants. "
        + ("The sites were similar in both groups at baseline. " * 25)
        + "</p>"
    )
    html = "".join(
        html.replace(f"Results {n}", f"Results {i}").replace(f"{n}% effect", f"{i}% effect")
        for i in range(n, n + sections)
    )
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, headers={"content-type": "text/html"}, content=html.encode()
                )
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    request = ScrapeRequest(url=url, timeout_seconds=10)
    base = capacity(b, n).capture
    work = base.model_copy(
        update={
            "owner": action.action_id,
            "round_number": n,
            "bound": base.bound.model_copy(
                update={
                    "request_sha256": fingerprint(adapter.capture_input(request, b.run.raw_claim))
                }
            ),
        }
    )
    snapshot = capture_source(b, work, adapter, request).capture.snapshot
    source = SourceRef(
        run=b.run.ref,
        source_id=uuid5(opened.plan_id, "source"),
        work_id=f"report-{n}",
        snapshot_id=snapshot.snapshot_id,
        snapshot_sha256=snapshot.snapshot_sha256,
    )
    preview = None
    if sections > 1:
        from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
        from researchassistant.research.source_preview import build_claim_preview

        key = f"preview/{n}"
        preview = build_claim_preview(
            V2PreviewRequest(
                run_id=b.run.run_id,
                identity_key=key,
                artifact_id=discovery_id(b.run.run_id, "V2PreviewRequest", key),
                exact_claim=b.run.raw_claim,
                direction=action.direction,
                directions=b.run.settings.directions,
                source_id=source.source_id,
                snapshot_id=source.snapshot_id,
                snapshot_hash=source.snapshot_sha256,
                preview_identity="source-claim-preview-v2",
            ),
            snapshot,
        )
    a = prepare_source(
        b, source, (action.action_id,), analyst_template(b, source, n), preview=preview
    )
    model = Analyst([FindingsResponse(candidates=proposals(a)[:1])])
    analyze_v3_sources(b, (a,), lambda: model)
    o.complete(ActionDone(action_id=action.action_id, outcome="settled"))


@pytest.mark.slow
def test_six_improving(tmp_path: Path) -> None:
    with session(tmp_path / "six.db", uuid4()) as (o, r):
        for n in range(1, 7):
            opened = next_round(o, n)
            admit(o, opened)
            cp = o.director.checkpoint()
            assert [s.progress.improved for s in cp.rounds if isinstance(s, RoundSettled)] == [
                True
            ] * n
        assert o.reconcile().reason == "six_rounds"
        assert o.advance(capacity(o.budget, 6)) is None
        assert r.calls == {LLMStage.PLANNER: 1, LLMStage.GAP_ANALYSIS: 5, LLMStage.SEARCH_AGENT: 5}


def test_delayed_first_round_reverses_apparent_dry_pair(tmp_path: Path) -> None:
    with session(tmp_path / "delayed.db", uuid4()) as (o, r):
        first = next_round(o, 1)
        second = next_round(o, 2)
        o.complete(ActionDone(action_id=second.searches[0].action.action_id, outcome="empty"))
        assert o.reconcile() is None
        admit(o, first)
        state = o.director.checkpoint()
        assert [
            (e.progress.round_number, e.progress.improved)
            for e in state.rounds
            if isinstance(e, RoundSettled)
        ] == [(2, False), (1, True)]
        assert next_round(o, 3).number == 3
        assert r.calls[LLMStage.PLANNER] == 1


def test_overlap_and_stale_page(tmp_path: Path) -> None:
    from time import perf_counter

    from test_v3_director import Slow

    from researchassistant.agents.v3_search import Unavailable

    with session(tmp_path / "overlap.db", uuid4()) as (o, roles):
        first = next_round(o, 1)
        g = o.director.checkpoint().history.gaps[0]
        slow = Slow(o.budget, g)
        o.director.provider = slow
        job = o.advance(capacity(o.budget, 2))
        assert slow.enter.wait(5)
        calls = []

        def handle(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.007},
                    "results": [{"url": "https://example.org/study", "title": "Study"}],
                },
            )

        adapter = ExaSearchAdapter(
            ExaConfig(api_key=SecretStr("fake")),
            client=httpx.Client(
                transport=httpx.MockTransport(handle), base_url="https://api.exa.ai"
            ),
        )
        begin = perf_counter()
        try:
            page = o.page(first.searches[0], adapter).result(5)
            assert page.response.results and not job.done()
            print("page hidden within review seconds", perf_counter() - begin)
        finally:
            slow.resume.set()
        assert job.result().authorization
        second = o.advance(capacity(o.budget, 2)).result()
        o.director.opportunities = lambda cp: opportunities(cp).model_copy(
            update={"closed": (g.gap_id,)}
        )
        with pytest.raises(Unavailable, match="stale"):
            o.page(second.searches[0], adapter).result()
        assert len(calls) == 1 and roles.calls[LLMStage.SEARCH_AGENT] == 1


@pytest.mark.parametrize(("settled", "reason"), [(4, "depletion"), (5, "five")])
def test_first_followup_at_source_frontier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settled: int, reason: str
) -> None:
    from researchassistant.agents import v3_director
    from researchassistant.contracts.v3_director import ReviewIntent

    sources: list[UUID] = []
    monkeypatch.setattr(v3_director, "assessed_sources", lambda _: tuple(sources))
    with session(tmp_path / "early.db", uuid4()) as (o, roles):
        first = next_round(o, 1)
        state = Opportunities(round_number=1, started=True, productive=True, promising=4)
        o.director.opportunities = lambda _: state
        c = capacity(o.budget, 2)
        for _ in range(4):
            sources.append(uuid4())
            assert o.advance(c) is None
        if settled == 4:
            state = state.model_copy(update={"promising": 2})
        else:
            sources.append(uuid4())
        second = next_round(o, 2)
        cp = o.director.checkpoint()
        assert [e.briefing.reason for e in cp.reviews if isinstance(e, ReviewIntent)] == [reason]
        assert roles.calls == {
            LLMStage.PLANNER: 1,
            LLMStage.GAP_ANALYSIS: 1,
            LLMStage.SEARCH_AGENT: 1,
        }
        assert first.number == 1 and second.number == 2
        assert not any(isinstance(e, RoundSettled) for e in cp.rounds)


@pytest.mark.parametrize("failure", ["invalid", "rate_limit"])
def test_failed_director_preserves_pending_page(tmp_path: Path, failure: str) -> None:
    from test_v3_budget import usage

    from researchassistant.contracts.v3_transition import Stopping
    from researchassistant.providers.mimo import MimoFailureCode, MimoProviderError

    class Malformed(Adapter):
        def generate(self, request: LLMRequest) -> BaseModel:
            self.sends += 1
            if failure == "rate_limit":
                raise MimoProviderError(
                    MimoFailureCode.RATE_LIMIT, "limited", retryable=True, http_status=429
                )
            raise MimoProviderError(
                MimoFailureCode.SCHEMA, "private provider content", retryable=True
            )

        def failure_usage_for(self) -> ModelUsageMetadata | None:
            return usage()

    with session(tmp_path / "invalid.db", uuid4()) as (o, roles):
        first = next_round(o, 1)
        adapter = Malformed(o.budget)
        o.director.provider = adapter
        pending = ("action/page",)
        o.director.opportunities = lambda cp: opportunities(cp).model_copy(
            update={"pending": pending, "transition": not pending}
        )
        c = capacity(o.budget, 2)
        assert o.advance(c).result().rejected == ("invalid" if failure == "invalid" else "failure")
        assert o.advance(c) is None
        cp = o.director.checkpoint()
        assert not any(isinstance(e, Stopping) for e in cp.rounds)
        assert adapter.sends == (2 if failure == "invalid" else 1)
        for finish in cp.budget.finishes[-adapter.sends :]:
            if failure == "invalid":
                assert finish.validation_code == "schema_validation_failure"
            assert "private provider content" not in finish.model_dump_json()
        admit(o, first)
        pending = ()
        o.director.provider = roles
        assert next_round(o, 2).number == 2


def test_search_retry_releases_protected_path(tmp_path: Path) -> None:
    with session(tmp_path / "search-retry.db", uuid4()) as (o, roles):
        next_round(o, 1)

        class ForeignLane(Roles):
            def generate(self, request: LLMRequest) -> BaseModel:
                answer = super().generate(request)
                assert isinstance(answer, SearchAnswer)
                if self.calls[LLMStage.SEARCH_AGENT] == 1:
                    bad = answer.queries[0].model_copy(update={"gap_id": digest("foreign")})
                    return answer.model_copy(update={"queries": (bad,)})
                return answer

        o.search = ForeignLane(o.budget)
        assert next_round(o, 2).number == 2
        assert o.search.calls[LLMStage.SEARCH_AGENT] == 2
        assert not any(
            q.work.stage == "search_agent"
            for hold in o.director.checkpoint().budget.holds
            for q in hold.quotes
        )


def test_followup_budget_denial_waits_for_pending_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.agents.v3_search import Unavailable
    from researchassistant.research import v3_coordinator

    with session(tmp_path / "deferred.db", uuid4()) as (owner, _):
        next_round(owner, 1)
        pending = Opportunities(
            round_number=1, started=True, productive=True, promising=0, pending=("action/page",)
        )
        owner.director.opportunities = lambda _: pending

        def denied(*args: object) -> None:
            raise Unavailable("budget", "model/tokens")

        monkeypatch.setattr(v3_coordinator, "transition", denied)
        c = capacity(owner.budget, 2)
        assert owner._plan(c, False) is None
        assert owner.deferred_budget
        assert owner.advance(c) is None
        assert not any(
            type(event).__name__ == "Stopping" for event in owner.director.checkpoint().rounds
        )


def test_followup_does_not_double_count_its_protected_path(tmp_path: Path) -> None:
    from researchassistant.agents.v3_director import rejection
    from researchassistant.contracts.v3_director import Invalidation
    from researchassistant.research.v3_capacity import authorized_path_hold, downstream_blocker

    with session(tmp_path / "protected.db", uuid4()) as (owner, _):
        first = next_round(owner, 1)
        owner.complete(ActionDone(action_id=first.searches[0].action.action_id, outcome="empty"))
        minimum = capacity(owner.budget, 2)
        observed = set()

        def frontier(cp: Checkpoint) -> Opportunities:
            blocker = downstream_blocker(owner.budget, cp, minimum)
            hold = authorized_path_hold(cp, 2)
            if hold:
                observed.add(hold.plan_id)
                foreign = hold.model_copy(update={"plan_id": uuid4()})
                changed = cp.budget.model_copy(
                    update={"holds": tuple(foreign if h == hold else h for h in cp.budget.holds)}
                )
                assert authorized_path_hold(cp.model_copy(update={"budget": changed}), 2) is None
                assert authorized_path_hold(cp, 3) is None
            return opportunities(cp).model_copy(update={"affordable": blocker is None})

        owner.director.opportunities = frontier
        review = owner.advance(capacity(owner.budget, 2)).result()
        cp = owner.director.checkpoint()
        assert (
            rejection(
                cp, frontier(cp).model_copy(update={"affordable": False}), review.authorization
            )
            == "budget"
        )
        opened = owner.advance(capacity(owner.budget, 2)).result()
        assert isinstance(opened, OpenRound) and opened.number == 2
        assert uuid5(owner.budget.run.run_id, "round/2") in observed
        assert uuid5(uuid5(review.authorization.review_id, "search"), "minimum") in observed
        assert not any(isinstance(e, Invalidation) for e in owner.director.checkpoint().reviews)


@pytest.mark.parametrize("legacy_stop", ["none", "planning", "unrelated"])
def test_lost_followup_stops_planning_and_releases_existing_evidence(
    tmp_path: Path, legacy_stop: str
) -> None:
    path = tmp_path / "lost-followup.db"
    rid = uuid4()
    with session(path, rid) as (o, roles):
        first = next_round(o, 1)
        admit(o, first)
        original = roles.generate

        def lose_followup(request: LLMRequest) -> BaseModel:
            if request.stage == LLMStage.SEARCH_AGENT:
                roles.calls[request.stage] += 1
                raise httpx.ReadTimeout("response lost")
            return original(request)

        roles.generate = lose_followup
        if legacy_stop != "none":
            original_stop = o.stop
            stop_detail = (
                "Planning attempt did not produce an executable decision"
                if legacy_stop == "planning"
                else "Unresolved physical request"
            )
            o.stop = lambda reason, detail: original_stop("unknown", stop_detail)
        pending = o.advance(capacity(o.budget, 2))
        assert pending and pending.result().authorization
        pending = o.advance(capacity(o.budget, 2))
        assert pending and pending.result() is None
        cp = o.director.checkpoint()
        assert len(cp.budget.unresolved) == 1
        assert cp.budget.balance("model/usd").committed > 0
        assert not cp.budget.blocking_unresolved
        assert roles.calls[LLMStage.SEARCH_AGENT] == 1
    with session(path, rid) as (o, roles):
        assert o.advance(capacity(o.budget, 2)) is None
        final = o.reconcile()
        assert final and final.reason == ("unknown" if legacy_stop == "unrelated" else "no_path")
        if legacy_stop == "unrelated":
            with pytest.raises(ValueError, match="eligible settled evidence"):
                o.release()
        else:
            assert o.release().publication
        assert roles.calls[LLMStage.SEARCH_AGENT] == 0
        cp = o.director.checkpoint()
        assert len(cp.budget.unresolved) == 1
        assert cp.budget.balance("model/usd").committed > 0


def test_interrupted_followup_recovers_without_resending(tmp_path: Path) -> None:
    path = tmp_path / "interrupted-followup.db"
    rid = uuid4()
    with session(path, rid) as (o, roles):
        first = next_round(o, 1)
        admit(o, first)
        original = roles.generate

        def interrupt(request: LLMRequest) -> BaseModel:
            if request.stage == LLMStage.SEARCH_AGENT:
                roles.calls[request.stage] += 1
                raise KeyboardInterrupt("interrupted physical response")
            return original(request)

        roles.generate = interrupt
        assert o.advance(capacity(o.budget, 2)).result().authorization
        with pytest.raises(KeyboardInterrupt):
            o.advance(capacity(o.budget, 2)).result()
        assert len(o.director.checkpoint().budget.blocking_unresolved) == 1
        assert roles.calls[LLMStage.SEARCH_AGENT] == 1
    with session(path, rid) as (o, roles):
        cp = o.director.checkpoint()
        assert len(cp.budget.unresolved) == 1
        assert not cp.budget.blocking_unresolved
        assert o.advance(capacity(o.budget, 2)) is None
        assert o.reconcile().reason == "no_path"
        assert o.release().publication
        assert roles.calls[LLMStage.SEARCH_AGENT] == 0
        assert o.director.checkpoint().budget.balance("model/usd").committed > 0
