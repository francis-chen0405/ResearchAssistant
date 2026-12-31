"""One Planner and one adaptive query path with the existing run budget."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import Decimal
from uuid import UUID, uuid5

from pydantic import BaseModel, Field

from researchassistant.agents.post_analysis_round import protect_v3_followup
from researchassistant.agents.v2_initial_planner import (
    _assemble_initial_plan,
    load_initial_planner_prompt,
)
from researchassistant.agents.v3_director import Director, open_gaps, strategy_request
from researchassistant.agents.v3_director_view import build_director_view
from researchassistant.agents.v3_initial_planner import (
    PlannerInput,
    V3InitialPlan,
    assemble_v3_initial_plan,
    load_v3_initial_planner_prompt,
)
from researchassistant.agents.v3_strategy_attempt import strategy_attempt
from researchassistant.contracts.discovery_v2 import (
    V2CompiledQueryAction,
    V2ConceptGroup,
    V2ProductDiscoveryPolicy,
    V3ConceptualQuery,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider, SearchIntent
from researchassistant.contracts.query_compiler import (
    QUERY_COMPILER_ID,
    V3_QUERY_COMPILER_ID,
    compile_query,
    conceptual_signature,
)
from researchassistant.contracts.query_planning import V2InitialPlannerConceptsOutput
from researchassistant.contracts.research_coverage import (
    V2ClaimCoverageDimension,
    V2InitialPlannerClaimComponent,
)
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_planning import (
    V2InitialPlannerInput,
    V2InitialPlannerOutput,
    V2InitialPlannerPolicy,
    V2ScopeInterpretation,
)
from researchassistant.contracts.search import (
    SearchRequest,
    V3SearchRequest,
    metadata_page_size,
)
from researchassistant.contracts.v3_actions import Action, Gap, Proposal
from researchassistant.contracts.v3_common import (
    IncompatibleRun,
    V3Model,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_director import Authorization
from researchassistant.contracts.v3_transition import (
    ActionDone,
    DiscoveryQuotaSkip,
    OpenRound,
    SearchAction,
    SearchAnswer,
    SearchBrief,
    SearchIntentRecord,
)
from researchassistant.providers.llm import (
    GenerationSettings,
    LLMProvider,
    LLMRequest,
    LLMStage,
)
from researchassistant.providers.query_prices import request_cost
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import (
    BudgetHold,
    BudgetRelease,
    ServiceBound,
    Work,
)
from researchassistant.research.v3_pages import page_work
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_progress import freeze_progress
from researchassistant.storage.v3_transitions import two_misses


class Capacity(V3Model):
    """Complete adapter templates supplied by the downstream worker owners."""

    scout: Work
    capture: Work
    extraction: Work
    analysis: Work
    selector: Work | None = None
    available: int = Field(ge=0, le=60)


class Unavailable(RuntimeError):
    def __init__(self, reason: str, resource: str | None = None) -> None:
        super().__init__(reason)
        self.resource = resource


def providers(cp: Checkpoint) -> tuple[DiscoveryProvider, ...]:
    remaining = {b.resource: b.remaining for b in cp.budget.balances}
    return tuple(
        p
        for p in DiscoveryProvider
        if any(
            s.enabled
            and s.provider == p.value
            and s.request_limit
            > sum(
                1
                for start in cp.budget.starts
                if start.quote.work.stage == "page" and start.quote.work.bound.provider == p.value
            )
            and remaining.get(f"provider/{p.value}/calls", 0) > 0
            and remaining.get(f"provider/{p.value}/usd", 0) >= request_cost(p, 1)
            for s in cp.identity.settings.providers
        )
    )


def policy(cp: Checkpoint) -> V2ProductDiscoveryPolicy:
    thresholds = {s.name: s.value for s in cp.identity.settings.thresholds}
    return V2ProductDiscoveryPolicy(
        metadata_depth=thresholds.get("policy.metadata_depth", 50),
        sources_per_direction_per_round=thresholds.get(
            "policy.sources_per_direction_per_round", 20
        ),
        seed_expansion_enabled=cp.identity.settings.expansion_permissions.seed_expansion_enabled,
    )


def _bounded_initial_focus(
    claim: str, response: V2InitialPlannerConceptsOutput
) -> V2InitialPlannerConceptsOutput:
    """Keep the fallback gap within its 500-character contract for long claims."""
    effect = V2ClaimCoverageDimension.EFFECT_OR_ASSOCIATION
    if len(claim) <= 500 or any(
        item.dimension == effect
        and re.search(
            r"(?<!\w)" + re.escape(item.claim_component.casefold()) + r"(?!\w)",
            claim.casefold(),
        )
        for item in response.claim_coverage_focus
    ):
        return response
    # Preserve an exact, word-bounded part of the claim for the fallback.
    # The complete claim remains unchanged in the run and model requests.
    match = re.search(r"(?<!\w)\S(?:.{0,498}\S)?(?=\s|$)", claim, re.DOTALL)
    if not match:
        raise ValueError("claim has no bounded component for initial research")
    focus = V2InitialPlannerClaimComponent(dimension=effect, claim_component=match.group())
    return response.model_copy(
        update={
            "claim_coverage_focus": (
                focus,
                *(item for item in response.claim_coverage_focus if item.dimension != effect),
            )
        }
    )


def initial(
    b: RunBudget, provider: LLMProvider, cp: Checkpoint
) -> tuple[V2CompiledQueryAction, ...]:
    run = b.run
    # Derive Planner lanes from immutable controls, including on replay after a hold.
    enabled = tuple(
        p
        for p in DiscoveryProvider
        if any(
            x.provider == p.value and x.enabled and x.request_limit for x in run.settings.providers
        )
    )
    if not enabled:
        raise Unavailable("capacity")
    directions = run.settings.directions
    lanes_input = V2InitialPlannerInput(
        run_id=run.run_id,
        raw_claim=run.raw_claim,
        directions=directions,
        discovery_providers=enabled,
        search_lanes=V2InitialPlannerPolicy().search_lanes(directions, enabled, expanded_web=True),
    )
    legacy = run.settings.compiler.version == QUERY_COMPILER_ID
    data = lanes_input if legacy else PlannerInput.from_lanes(lanes_input)
    prompt = load_initial_planner_prompt() if legacy else load_v3_initial_planner_prompt()
    stage = LLMStage.PLANNER
    request = LLMRequest(
        run_id=run.run_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=prompt.text + "\n" + data.model_dump_json(),
        input_artifact=data,
        input_artifact_ids=(run.run_id,),
        requested_output_type=V2InitialPlannerConceptsOutput,
        model_alias=b.routing.preflight().for_stage(stage).logical_alias,
        generation=GenerationSettings(temperature=None),
    )
    plan: V3InitialPlan | V2InitialPlannerOutput | None = None

    def validate(output: BaseModel) -> BaseModel:
        nonlocal plan
        response = _bounded_initial_focus(
            run.raw_claim, V2InitialPlannerConceptsOutput.model_validate(output)
        )
        # Check lane alignment and executable query uniqueness before settling
        # the model call, so a measured invalid answer can be retried once.
        if isinstance(data, V2InitialPlannerInput):
            plan = _assemble_initial_plan(
                planner_input=data,
                response=response,
                prompt_version=prompt.version,
                planned_at=b.clock(),
                query_modes={p: mode(b, p) for p in enabled},
                discovery_policy=policy(cp),
            )
            return response
        plan = assemble_v3_initial_plan(
            planner_input=data,
            response=response,
            query_modes={p: mode(b, p) for p in enabled},
            discovery_policy=policy(cp),
        )
        return response

    strategy_attempt(
        b,
        request,
        provider,
        owner=run.run_id,
        round_number=1,
        pre_dispatch=b.scheduler.check_cancelled,
        validate_output=validate,
    )
    if plan is None:
        raise RuntimeError("Planner validation did not produce a plan")
    for focus in plan.claim_coverage_focus:
        if focus.searchable:
            for direction in directions.enabled_directions:
                journal.append(
                    b.path,
                    run,
                    Gap(
                        run=run.ref,
                        direction=direction,
                        dimension=focus.dimension,
                        unsupported_component=focus.claim_component,
                    ),
                    b.clock(),
                )
    # Admission funds a prefix. Visit each provider/direction once before
    # repeating a strategy so a tight provider cap cannot starve later lanes.
    lanes: dict[tuple[DiscoveryProvider, ResearchDirection], list[V2CompiledQueryAction]] = {}
    compiled_searches = (
        plan.searches
        if isinstance(plan, V3InitialPlan)
        else tuple(s.compiled_query for s in plan.searches if s.compiled_query)
    )
    for compiled in compiled_searches:
        query = compiled.conceptual_query
        lanes.setdefault((query.provider, query.direction), []).append(compiled)
    return tuple(
        lane[index]
        for index in range(max(map(len, lanes.values()), default=0))
        for lane in lanes.values()
        if index < len(lane)
    )


def mode(b: RunBudget, p: DiscoveryProvider) -> str:
    return next(s.mode for s in b.run.settings.providers if s.provider == p.value)


def _joint_discovery(cp: Checkpoint) -> bool:
    return any(
        s.name == "discovery.collection_v1" and s.value is True
        for s in cp.identity.settings.ranking
    )


def _initial_discovery_order(
    plans: tuple[V2CompiledQueryAction, ...], claim: str
) -> tuple[V2CompiledQueryAction, ...]:
    """Order distinct first-pass jobs per direction, with fallback providers last."""
    biomedical = bool(
        re.search(
            r"\b(clinical|patient|disease|health|medical|medicine|drug|treatment|therapy|"
            r"cancer|biolog\w*|infection|vaccine|mortality|epidemiolog\w*)\b",
            claim,
            re.I,
        )
    )
    technical = bool(
        re.search(
            r"\b(ai|artificial intelligence|machine learning|comput\w*|algorithm\w*|"
            r"cyber\w*|neural|software|quantum|robot\w*|model\w*)\b",
            claim,
            re.I,
        )
    )
    lanes: dict[ResearchDirection, list[tuple[int, int, V2CompiledQueryAction]]] = {}
    for index, compiled in enumerate(plans):
        q = compiled.conceptual_query
        provider = q.provider
        if provider is DiscoveryProvider.EXA:
            priority = 0 if q.identity_key.endswith("/direct_evidence") else 2
        elif provider is DiscoveryProvider.OPENALEX:
            priority = 1
        elif provider is DiscoveryProvider.SERPER_SCHOLAR:
            priority = 3
        elif provider is DiscoveryProvider.PUBMED:
            if not biomedical and len({p.conceptual_query.provider for p in plans}) > 1:
                continue
            priority = 3
        elif provider is DiscoveryProvider.ARXIV:
            if not technical and len({p.conceptual_query.provider for p in plans}) > 1:
                continue
            priority = 3
        else:
            priority = 4
        lanes.setdefault(q.direction, []).append((priority, index, compiled))
    selected = {}
    for direction, candidates in lanes.items():
        counts: Counter[DiscoveryProvider] = Counter()
        jobs = []
        for _, _, compiled in sorted(candidates, key=lambda x: x[:2]):
            p = compiled.conceptual_query.provider
            if counts[p] >= (2 if p is DiscoveryProvider.EXA else 1):
                continue
            counts[p] += 1
            jobs.append(compiled)
        selected[direction] = jobs
    return tuple(
        jobs[i]
        for i in range(max(map(len, selected.values()), default=0))
        for jobs in selected.values()
        if i < len(jobs)
    )


def page_request(s: SearchAction) -> SearchRequest:
    c = s.compiled
    p = c.conceptual_query.provider
    return V3SearchRequest(
        run_id=c.run_id,
        provider=p,
        intent=SearchIntent.ACADEMIC_STUDY
        if p
        in {
            DiscoveryProvider.OPENALEX,
            DiscoveryProvider.ARXIV,
            DiscoveryProvider.PUBMED,
            DiscoveryProvider.SERPER_SCHOLAR,
        }
        else SearchIntent.BROAD_WEB,
        semantic=c.mode == "semantic",
        query_text=c.query_text,
        limit=s.limit,
        compiled_query=c,
    )


def path_hold(
    b: RunBudget,
    plan_id: UUID,
    capacity: Capacity,
    pages: tuple[Work, ...],
    search: Work | None,
    targeted: bool,
) -> BudgetHold:
    n = pages[0].round_number

    def slot(template: Work, owner: UUID) -> Work:
        return template.model_copy(update={"owner": owner, "round_number": n})

    owners = tuple(dict.fromkeys(p.owner for p in pages))
    source = uuid5(plan_id, "source")
    decision = protect_v3_followup(
        b,
        plan_id=plan_id,
        director=None,
        search_agent=search,
        selector=slot(capacity.selector, plan_id) if capacity.selector else None,
        pages=pages,
        scout_batches=tuple(slot(capacity.scout, o) for o in owners),
        capture=slot(capacity.capture, owners[0]),
        extraction=slot(capacity.extraction, source),
        analysis=slot(capacity.analysis, source),
        scout_capacity=capacity.available,
        targeted=targeted,
    )
    if not decision.hold:
        raise Unavailable(
            "capacity" if decision.rejected[-1].reason == "scout_capacity" else "budget",
            decision.rejected[-1].resource,
        )
    return decision.hold


def _planner_scope(cp: Checkpoint) -> tuple[V2ScopeInterpretation, ...]:
    """Reuse the settled Planner response without another call or mutable state."""
    planner_ids = {s.physical_id for s in cp.budget.starts if s.quote.work.stage == "planner"}
    for finish in cp.budget.finishes:
        if finish.physical_id in planner_ids and finish.state == "completed" and finish.result_json:
            return V2InitialPlannerConceptsOutput.model_validate_json(
                finish.result_json
            ).scope_interpretations
    return ()


def _confirmed_empty(cp: Checkpoint) -> tuple[str, ...]:
    """An empty source flow can also mean all returned candidates were screened out."""
    done = {e.action_id for e in cp.rounds if isinstance(e, ActionDone) and e.outcome == "empty"}
    pages = {p.owner: p for p in cp.pages if p.number == 1}
    starts = {
        s.physical_id: s.quote.work.owner
        for s in cp.budget.starts
        if s.quote.work.stage == "page" and s.quote.work.index == 0
    }
    completed = {
        starts[f.physical_id]: f.usable_results
        for f in cp.budget.finishes
        if f.physical_id in starts and f.state == "completed"
    }
    # arXiv and PubMed ID searches have no excerpt count. In normalized mode
    # successful pages always have a receipt, even if all candidates were skipped.
    # Only the adapter's EMPTY_RESULTS can settle a completed search empty without one.
    normalized = {s.name for s in cp.identity.settings.ranking if s.value is True}

    def empty(key: UUID, provider: DiscoveryProvider) -> bool:
        if key in pages:
            return not pages[key].results
        if key not in completed:
            return False
        return completed[key] == 0 or (
            completed[key] is None
            and provider in {DiscoveryProvider.ARXIV, DiscoveryProvider.PUBMED}
            and f"discovery.{provider.value}.normalized_v1" in normalized
        )

    return tuple(
        f"{s.compiled.conceptual_query.provider.value}: {s.compiled.query_text}"
        for o in cp.rounds
        if isinstance(o, OpenRound)
        for s in o.searches
        if (key := s.action.action_id) in done and empty(key, s.compiled.conceptual_query.provider)
    )[-24:]


def adaptive(
    d: Director,
    provider: LLMProvider,
    auth: Authorization,
    cp: Checkpoint,
    capacity: Capacity,
) -> tuple[V2CompiledQueryAction, ...]:
    b = d.budget
    n = auth.origin_round + 1
    owner = uuid5(auth.review_id, "search")
    record = next(
        (
            e
            for e in cp.rounds
            if isinstance(e, SearchIntentRecord)
            and e.review_id == auth.review_id
            and e.brief.round_number == n
        ),
        None,
    )
    if not record:
        enabled = providers(cp)
        if not enabled:
            raise Unavailable("capacity")
        current = d.opportunities(cp)
        view = build_director_view(
            cp,
            closed_gap_ids=tuple(
                g.gap_id
                for g in cp.history.gaps
                if g.gap_id not in open_gaps(cp) or g.gap_id in current.closed
            ),
            leads=current.leads,
            pending=current.pending,
        )
        previous = tuple(
            s.compiled.query_text[:200]
            for o in cp.rounds
            if isinstance(o, OpenRound)
            for s in o.searches
        )
        legacy = b.run.settings.compiler.version == QUERY_COMPILER_ID
        brief = SearchBrief(
            version="researchassistant-search-v1" if legacy else "researchassistant-search-v2",
            scope_interpretations=() if legacy else _planner_scope(cp),
            confirmed_empty=() if legacy else _confirmed_empty(cp),
            view=view,
            gap_ids=tuple(g.gap_id for g in view.gaps),
            priorities=auth.decision.priorities,
            strategy=auth.decision.strategy,
            providers=enabled,
            previous_queries=previous[-24:],
            round_number=n,
        )
        record = SearchIntentRecord(review_id=auth.review_id, owner=owner, brief=brief)
        journal.append(b.path, b.run, record, b.clock())
    if record.review_id != auth.review_id:
        raise Unavailable("stale")
    legacy = record.brief.version == "researchassistant-search-v1"
    request = strategy_request(
        b,
        owner,
        record.brief,
        SearchAnswer,
        LLMStage.SEARCH_AGENT,
        "v3_search_v1.md" if legacy else "v3_search_v2.md",
    )
    plan_id = uuid5(owner, "minimum")
    search = b.model_work(request, owner=owner, round_number=n)
    if not any(s.quote.work.key == search.key for s in cp.budget.starts) and not any(
        h.plan_id == plan_id for h in cp.budget.holds
    ):
        # A provisional page protects the cheapest eligible path until the model chooses lanes.
        blocked = Unavailable("budget")
        for p in sorted(record.brief.providers, key=lambda p: request_cost(p, 1)):
            price = request_cost(p, 1)
            bound = ServiceBound(
                provider=p.value,
                request_sha256=digest(str(owner)),
                max_cost_usd=price,
                basis="documented_free" if not price else "configured_upper_bound",
                depth=1,
            )
            pages = tuple(
                Work(owner=plan_id, round_number=n, stage="page", index=i, bound=bound)
                for i in range(2 if p == DiscoveryProvider.PUBMED else 1)
            )
            try:
                path_hold(b, plan_id, capacity, pages, search, True)
                break
            except Unavailable as exc:
                blocked = exc
        else:
            raise blocked

    def current() -> None:
        latest = d.checkpoint()
        if d.current(latest) != auth or two_misses(latest.rounds):
            raise Unavailable("stale")

    compiled: list[V2CompiledQueryAction] = []

    def validate(output: BaseModel) -> BaseModel:
        answer = SearchAnswer.model_validate(output)
        allowed = {p.gap_id for p in record.brief.priorities}
        # Compilation is part of semantic validation. A measured invalid answer
        # with no usable queries may be retried. Keep independently valid
        # proposals when a sibling cannot be compiled or authorized.
        gaps = {g.gap_id: g for g in cp.history.gaps}
        query_policy = policy(cp)
        actions = []
        for i, item in enumerate(answer.queries):
            if item.gap_id not in allowed or item.provider not in record.brief.providers:
                continue
            if item.gap_id not in gaps:
                raise RuntimeError("search priority lacks its registered gap")
            key = f"search/{n}/{i}"
            c = item.concepts
            query_mode = mode(b, item.provider)
            try:
                q = V3ConceptualQuery(
                    run_id=b.run.run_id,
                    artifact_id=discovery_id(b.run.run_id, "V3ConceptualQuery", key),
                    identity_key=key,
                    required_concepts=tuple(
                        V2ConceptGroup(concept=g.concept, synonyms=g.aliases)
                        for g in c.required_concepts
                    ),
                    methods=c.methods,
                    outcomes=c.outcomes,
                    purpose="gap",
                    provider=item.provider,
                    direction=gaps[item.gap_id].direction,
                    round_number=n,
                    target_gap_ids=(item.gap_id,),
                )
                action = compile_query(
                    q,
                    mode=query_mode,
                    requested_depth=query_policy.metadata_depth,
                    policy=query_policy,
                    _compiler_version=QUERY_COMPILER_ID if legacy else V3_QUERY_COMPILER_ID,
                )
            except IncompatibleRun:
                raise
            except ValueError:
                continue
            actions.append(action)
        if not actions:
            raise ValueError("no executable search proposals")
        compiled[:] = actions
        return answer

    strategy_attempt(
        b,
        request,
        provider,
        owner=owner,
        round_number=n,
        pre_dispatch=current,
        validate_output=validate,
    )
    cp = d.checkpoint()
    hold = next((h for h in cp.budget.holds if h.plan_id == plan_id), None)
    if hold:
        pid = next(
            s.physical_id
            for s in reversed(cp.budget.starts)
            if s.quote.work.owner == owner and s.quote.work.stage == "search_agent"
        )
        finish = next(f for f in cp.budget.finishes if f.physical_id == pid)
        b.release(
            BudgetRelease(
                run=b.run.ref,
                plan_id=plan_id,
                keys=tuple(q.work.key for q in hold.quotes),
                reason="planned",
                evidence_sha256=fingerprint(finish),
            )
        )
    current()
    return tuple(compiled)


def round_plan_id(cp: Checkpoint, number: int, auth: Authorization | None) -> UUID:
    """A replacement decision must never claim the stale decision's page holds."""
    if auth and any(
        isinstance(event, SearchIntentRecord)
        and event.brief.round_number == number
        and event.review_id != auth.review_id
        for event in cp.rounds
    ):
        return uuid5(auth.review_id, f"round/{number}")
    return uuid5(cp.identity.run_id, f"round/{number}")


def transition(
    d: Director, provider: LLMProvider, capacity: Capacity, auth: Authorization | None
) -> OpenRound:
    b = d.budget
    cp = d.checkpoint()
    opened = [o for o in cp.rounds if isinstance(o, OpenRound)]
    n = len(opened) + 1
    if (
        n > 6
        or two_misses(cp.rounds)
        or not capacity.available
        or capacity.scout.size > capacity.available
        or len(cp.assignments) >= b.run.settings.round_limits.survivors_per_run
    ):
        raise Unavailable("capacity")
    if not providers(cp) and not any(
        q.work.round_number == n and q.work.stage == "page"
        for h in cp.budget.holds
        for q in h.quotes
    ):
        raise Unavailable("capacity")
    if n > 1 and (
        not auth
        or auth != d.current(cp)
        or auth.origin_round != n - 1
        or auth.decision.intent not in {"broad", "targeted"}
    ):
        raise Unavailable("stale")
    if n == 1 and auth:
        raise ValueError("initial plan cannot consume a Director decision")
    plans = adaptive(d, provider, auth, cp, capacity) if auth else initial(b, provider, cp)
    cp = d.checkpoint()
    plan_id = round_plan_id(cp, n, auth)
    prior = [s.compiled for o in opened for s in o.searches]

    joint = _joint_discovery(cp)

    def keys(c: V2CompiledQueryAction) -> tuple[object, ...]:
        q = c.conceptual_query
        category = (
            tuple((p.name, p.value) for p in c.parameters if p.name == "category") if joint else ()
        )
        return (
            (q.provider, c.query_text.casefold(), category),
            (q.provider, conceptual_signature(q, c.mode), category),
        )

    seen = {k for c in prior for k in keys(c)}
    lanes = Counter()
    searches = []
    pages = []
    limits = b.run.settings.round_limits
    if n == 1 and joint:
        plans = _initial_discovery_order(plans, b.run.raw_claim)
    planned_calls: Counter[DiscoveryProvider] = Counter()
    planned_usd: dict[DiscoveryProvider, Decimal] = defaultdict(Decimal)
    quota_skips: dict[tuple[DiscoveryProvider, ResearchDirection], DiscoveryQuotaSkip] = {}
    holding = any(h.plan_id == plan_id for h in cp.budget.holds)
    remaining = min(
        limits.raw_per_round,
        limits.raw_per_run - sum(s.limit for o in opened for s in o.searches),
    )
    for c in plans:
        q = c.conceptual_query
        lane = q.direction, q.provider
        if not remaining or seen.intersection(keys(c)):
            continue
        if n == 1 and joint:
            if (
                sum(count for (direction, _), count in lanes.items() if direction == q.direction)
                >= 4
            ):
                continue
            if lanes[lane] >= (2 if q.provider is DiscoveryProvider.EXA else 1):
                continue
        if n >= 4 and (
            lanes[lane] >= 2 or (not lanes[lane] and sum(k[0] == q.direction for k in lanes) >= 2)
        ):
            continue
        if q.provider not in providers(cp) and not any(
            h.plan_id == plan_id for h in cp.budget.holds
        ):
            if joint:
                quota_skips[lane] = DiscoveryQuotaSkip(provider=q.provider, direction=q.direction)
            continue
        limit = min(
            remaining,
            c.effective_depth,
            metadata_page_size(c),
            25 if q.provider == DiscoveryProvider.EXA else 50,
        )
        if n == 1 and joint:
            limit = min(limit, 10)
        calls = 2 if q.provider is DiscoveryProvider.PUBMED else 1
        if joint and not holding:
            if (
                planned_calls[q.provider] + calls
                > cp.budget.balance(f"provider/{q.provider.value}/calls").remaining
                or planned_usd[q.provider] + request_cost(q.provider, limit)
                > cp.budget.balance(f"provider/{q.provider.value}/usd").remaining
            ):
                quota_skips[lane] = DiscoveryQuotaSkip(provider=q.provider, direction=q.direction)
                continue
        # A smaller first page may be the only useful choice at the current provider balance.
        if q.provider == DiscoveryProvider.EXA and not any(
            h.plan_id == plan_id for h in cp.budget.holds
        ):
            available = cp.budget.balance("provider/exa/usd").remaining
            while limit > 1 and request_cost(q.provider, limit) > available:
                limit -= 1
        action = Action(
            run=b.run.ref,
            action_id=uuid5(plan_id, fingerprint(c)),
            kind="search",
            round_number=n,
            direction=q.direction,
            input_sha256=fingerprint(c),
            proposal=Proposal(
                gap_ids=q.target_gap_ids,
                rationale=auth.decision.strategy if auth else "Initial Planner",
            ),
            authorized_by="director" if auth else "planner",
            reason="material_gap" if auth else "initial",
        )
        search = SearchAction(action=action, compiled=c, limit=limit)
        req = page_request(search)
        pages.append(page_work(b, action, req))
        if q.provider == DiscoveryProvider.PUBMED:
            pages.append(page_work(b, action, req, "metadata"))
        searches.append(search)
        remaining -= limit
        lanes[lane] += 1
        planned_calls[q.provider] += calls
        planned_usd[q.provider] += request_cost(q.provider, limit)
        seen.update(keys(c))
    if not searches:
        raise Unavailable("no_path")
    hold = path_hold(
        b,
        plan_id,
        capacity,
        tuple(pages),
        None,
        bool(auth and auth.decision.intent == "targeted"),
    )
    accepted = {q.work.owner for q in hold.quotes if q.work.stage == "page"}
    if auth and d.current(d.checkpoint()) != auth:
        raise Unavailable("stale")
    with journal.budget_transaction(b.path, b.run) as (conn, replay):
        b.scheduler.check_cancelled()
        result = OpenRound(
            baseline=freeze_progress(replay.checkpoint()),
            number=n,
            review_id=auth.review_id if auth else None,
            plan_id=plan_id,
            searches=tuple(s for s in searches if s.action.action_id in accepted),
            quota_skips=tuple(quota_skips.values()),
        )
        journal.publish(conn, replay, result, b.clock())
        for s in result.searches:
            journal.publish(conn, replay, s.action, b.clock())
    return result
