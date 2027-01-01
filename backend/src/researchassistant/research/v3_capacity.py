"""Checkpoint-derived coordinator inputs; snapshots never authorize dispatch.

Work bounds must come from the owners of the actual downstream transports. In
particular, an empty Scout request is not an upper bound on a future request.
"""

from collections.abc import Callable
from uuid import uuid5

from researchassistant.agents.v3_analysis import analyst_template
from researchassistant.agents.v3_passages import extraction_request
from researchassistant.agents.v3_search import Capacity, providers, round_plan_id
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_director import (
    Invalidation,
    Opportunities,
    ReviewIntent,
    ReviewResult,
)
from researchassistant.contracts.v3_transition import (
    ActionDone,
    OpenRound,
    RoundSettled,
    SearchIntentRecord,
)
from researchassistant.providers.v3_admission import Estimates, RunBudget
from researchassistant.providers.v3_budget import BudgetHold, ServiceBound, Work
from researchassistant.providers.v3_forecast import RequestBound
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_transitions import remaining_gaps


class MissingCapacityBound(ValueError):
    """The owner cannot establish a downstream reservation bound."""


def scout_minimum(budget: RunBudget, checkpoint: Checkpoint, round_number: int) -> Work:
    """Build a one-candidate upper bound using the actual Scout serializer.

    Each variable metadata character uses the longest JSON representation of
    a Unicode scalar value. The claim and directions are the immutable run
    inputs; six maximum-sized gaps cover future gap choices as well.
    """
    from researchassistant.agents.v2_discovery import _scout_request
    from researchassistant.agents.v3_discovery import scout_request
    from researchassistant.contracts.query_compiler import V3_QUERY_COMPILER_ID
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.v3_discovery import (
        ContextualScoutRequest,
        QueryContext,
    )

    if checkpoint.identity != budget.run:
        raise ValueError("checkpoint belongs to a different run")
    char = "\U0010ffff"
    candidate = ScoutCandidate(
        item_id=uuid5(budget.run.run_id, "capacity/scout/item"),
        direction=budget.run.settings.directions.enabled_directions[0],
        title=char * 400,
        source_url=char * 2048,
        snippet=char * 800,
        abstract=char * 2400,
        doi=char * 200,
        authors=tuple(char * 240 for _ in range(12)),
        publication_date=char * 80,
        source_type=char * 160,
    )
    data = _scout_request(
        budget.run.run_id,
        budget.run.settings.directions,
        999999,
        (candidate,),
        budget.run.raw_claim,
        tuple(char * 500 for _ in range(6)),
    )
    if budget.run.settings.compiler.version == V3_QUERY_COMPILER_ID:
        # One candidate has one originating query. Price its full serialized context
        # under the existing template checks, before any protected work is reserved.
        context = QueryContext(
            query_id=candidate.item_id,
            conceptual_query_id=candidate.item_id,
            terms=(char * 80,) * 8,
            comparisons=(char * 80,) * 4,
            measurements=(char * 80,) * 4,
        )
        data = ContextualScoutRequest(
            **data.model_dump(),
            query_context=(context,),
            candidate_queries=((candidate.item_id, context.query_id),),
        )
    try:
        return budget.model_work(
            scout_request(budget, data),
            owner=uuid5(budget.run.run_id, f"capacity/{round_number}/scout"),
            round_number=round_number,
            size=1,
        )
    except ValueError as exc:
        raise MissingCapacityBound("one bounded Scout candidate exceeds the model route") from exc


def round_capture_template() -> ScrapeRequest:
    """Reserve the first local read before the search identifies a URL."""
    return ScrapeRequest(url="https://example.org/", timeout_seconds=10)


def production_capacity(budget: RunBudget, checkpoint: Checkpoint, adapter: object) -> Capacity:
    """Construct an actual one-candidate path for the configured local adapter."""
    from researchassistant.contracts.v3_actions import Action, Proposal
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import WigoloConfig

    if type(adapter) is not WigoloAcquisitionAdapter or not isinstance(
        adapter._config, WigoloConfig
    ):
        raise MissingCapacityBound("local Wigolo adapter required")
    configured = next(
        (
            b
            for b in budget.run.settings.budgets.acquisition_budgets
            if b.provider == adapter._config.provider_name
        ),
        None,
    )
    if configured is None or configured.max_cost_usd != 0:
        raise MissingCapacityBound("local capture requires a configured zero-cost budget")

    def capture_bound(cp: Checkpoint, n: int) -> Work:
        owner = uuid5(cp.identity.run_id, f"capacity/{n}/capture")
        action = Action(
            run=cp.identity.ref,
            action_id=owner,
            kind="search",
            round_number=n,
            direction=cp.identity.settings.directions.enabled_directions[0],
            input_sha256=digest("capacity-template"),
            proposal=Proposal(gap_ids=(), rationale="capacity"),
            authorized_by="planner" if n == 1 else "director",
            reason="initial" if n == 1 else "material_gap",
        )
        return capture_work(
            budget,
            adapter,
            action,
            0,
            round_capture_template(),
        )

    minimum = capacity(
        budget,
        checkpoint,
        scout_bound=lambda cp, n: scout_minimum(budget, cp, n),
        capture_bound=capture_bound,
    )
    # Reserve the full bounded extraction envelope, not just the empty serializer.
    limit = min(
        32000,
        minimum.extraction.source_tokens
        - minimum.extraction.bound.output_tokens
        - minimum.analysis.bound.input_tokens
        - minimum.analysis.bound.output_tokens,
    )
    return minimum.model_copy(
        update={
            "extraction": bounded_model_template(
                minimum.extraction, max_serialized_input_bytes=limit
            )
        }
    )


def capacity(
    budget: RunBudget,
    checkpoint: Checkpoint,
    *,
    scout_bound: Callable[[Checkpoint, int], Work] | None,
    capture_bound: Callable[[Checkpoint, int], Work] | None,
    selector: Work | None = None,
) -> Capacity:
    """Build templates for a future round, failing closed without owner bounds.

    ``available`` is the remaining run survivor allowance, capped by the
    discovery contract. It does not represent currently idle scheduler slots.
    Only serialized budget admission grants resources; this value is a hint.
    """
    if checkpoint.identity != budget.run:
        raise ValueError("checkpoint belongs to a different run")
    n = sum(isinstance(e, OpenRound) for e in checkpoint.rounds) + 1
    if n > 6:
        raise MissingCapacityBound("round limit reached")
    if scout_bound is None or capture_bound is None:
        raise MissingCapacityBound("Scout and capture owner bounds are required")
    scout, capture = scout_bound(checkpoint, n), capture_bound(checkpoint, n)
    if scout.stage != "scout" or not isinstance(scout.bound, RequestBound):
        raise ValueError("invalid Scout model bound")
    if capture.stage != "capture" or not isinstance(capture.bound, ServiceBound):
        raise ValueError("invalid capture service bound")
    if scout.round_number != n or capture.round_number != n:
        raise ValueError("bound is for a different round")
    if selector is not None and (
        selector.stage != "source_selection" or selector.round_number != n
    ):
        raise ValueError("invalid selection bound")
    sid = uuid5(checkpoint.identity.run_id, f"capacity/{n}/source")
    source = SourceRef(
        run=checkpoint.identity.ref,
        source_id=sid,
        work_id="capacity-template",
        snapshot_id=uuid5(sid, "snapshot"),
        snapshot_sha256=digest("capacity-template"),
    )
    extraction = budget.model_work(
        extraction_request(budget, source, (), 3), owner=sid, round_number=n
    )
    analysis = analyst_template(budget, source, n)
    available = min(
        60,
        max(
            0,
            checkpoint.identity.settings.round_limits.survivors_per_run
            - len(checkpoint.assignments),
        ),
    )
    return Capacity(
        scout=scout,
        capture=capture,
        extraction=extraction,
        analysis=analysis,
        selector=selector,
        available=available,
    )


def opportunities(checkpoint: Checkpoint, *, affordable: bool) -> Opportunities:
    """Report known frontier facts; affordability must be established by the owner.

    The caller must compute affordability from a complete bounded path, not a
    balance alone. The eventual journal transaction remains authoritative.
    """
    opens = tuple(e for e in checkpoint.rounds if isinstance(e, OpenRound))
    n = len(opens)
    done = {e.action_id for e in checkpoint.rounds if isinstance(e, ActionDone)}
    pending = [
        f"action/{a.action_id}" for a in checkpoint.history.actions if a.action_id not in done
    ]
    pending.extend(
        f"source/{a.source.source_id}"
        for a in checkpoint.assignments
        if a.source.source_id not in checkpoint.completed_sources
    )
    pending.extend(f"analysis/{g}" for g in checkpoint.live.analysis_pending)
    pending.extend(f"request/{p}" for p in checkpoint.budget.blocking_unresolved)
    pending = list(dict.fromkeys(pending))
    # Frozen batches that have not yet started are genuine candidates, even
    # when the remainder of a page is being screened one batch at a time.
    started = {
        (s.quote.work.owner, s.quote.work.index)
        for s in checkpoint.budget.starts
        if s.quote.work.stage == "scout" and s.quote.work.number == 1
    }
    promising = sum(
        len(batch)
        for plan in (*checkpoint.discovery, *checkpoint.linked)
        if plan.owner not in done
        for index, batch in enumerate(plan.batches)
        if (plan.owner, index) not in started
    )
    settled = any(
        isinstance(e, RoundSettled) and e.progress.round_number == n for e in checkpoint.rounds
    )
    gaps = set(remaining_gaps(checkpoint))
    closed = tuple(g.gap_id for g in checkpoint.history.gaps if g.gap_id not in gaps)
    can_search = bool(gaps and providers(checkpoint) and n < 6)
    return Opportunities(
        round_number=n or 1,
        started=bool(n),
        promising=promising,
        productive=bool(pending or promising or can_search),
        transition=bool(n and settled and can_search),
        affordable=affordable,
        closed=closed,
        pending=tuple(pending),
    )


def downstream_path_available(budget: RunBudget, cp: Checkpoint, minimum: Capacity) -> bool:
    return downstream_blocker(budget, cp, minimum) is None


def authorized_path_hold(cp: Checkpoint, n: int) -> BudgetHold | None:
    """Find only the complete next-round path belonging to the live authorization."""
    latest = next(
        (r for r in reversed(cp.reviews) if isinstance(r, ReviewIntent | ReviewResult)),
        None,
    )
    if not isinstance(latest, ReviewResult) or not latest.authorization:
        return None
    auth = latest.authorization
    if (
        auth.run != cp.identity.ref
        or auth.origin_round + 1 != n
        or auth.decision.intent not in {"broad", "targeted"}
        or any(isinstance(r, Invalidation) and r.review_id == auth.review_id for r in cp.reviews)
    ):
        return None
    owner = uuid5(auth.review_id, "search")
    intent = next(
        (
            e
            for e in cp.rounds
            if isinstance(e, SearchIntentRecord)
            and e.review_id == auth.review_id
            and e.owner == owner
            and e.brief.round_number == n
        ),
        None,
    )
    if intent is None:
        return None
    final_id = round_plan_id(cp, n, auth)
    provisional_id = uuid5(owner, "minimum")
    for hold in cp.budget.holds:
        if hold.run != cp.identity.ref or hold.plan_id not in {
            final_id,
            provisional_id,
        }:
            continue
        works = tuple(q.work for q in hold.quotes)
        if any(w.round_number != n for w in works):
            continue
        pages = tuple(w for w in works if w.stage == "page")
        scouts = tuple(w for w in works if w.stage == "scout")
        captures = tuple(w for w in works if w.stage == "capture")
        extraction = tuple(w for w in works if w.stage == "extractor")
        analysis = tuple(w for w in works if w.stage == "analyst")
        page_owners = tuple(dict.fromkeys(w.owner for w in pages))
        source = uuid5(hold.plan_id, "source")
        if (
            not page_owners
            or (hold.plan_id == provisional_id and page_owners != (provisional_id,))
            or tuple(w.owner for w in scouts) != page_owners
            or len(captures) != 1
            or captures[0].owner != page_owners[0]
            or len(extraction) != 1
            or extraction[0].owner != source
            or len(analysis) != 1
            or analysis[0].owner != source
            or any(
                w.stage
                not in {
                    "page",
                    "scout",
                    "capture",
                    "extractor",
                    "analyst",
                    "search_agent",
                }
                for w in works
            )
            or any(
                w.stage == "search_agent" and (hold.plan_id != provisional_id or w.owner != owner)
                for w in works
            )
        ):
            continue
        return hold
    return None


def downstream_blocker(budget: RunBudget, cp: Checkpoint, minimum: Capacity) -> str | None:
    """Non-authorizing minimum-path check against the serialized live ledger.

    Strategy requests are checked using their concrete serializers by their
    existing owners; this check never reserves funds for a speculative query.
    """
    from researchassistant.contracts.model_contracts import DiscoveryProvider
    from researchassistant.providers.query_prices import request_cost

    if not minimum.available or cp.identity != budget.run:
        return "capacity"
    blocker = "search providers"
    n = minimum.scout.round_number
    with budget._transaction() as (conn, replay):
        live = replay.checkpoint()
        if replay.budget.blocking_unknown:
            return "unresolved transport"
        hold = authorized_path_hold(live, n)
        if hold:
            # The actual path is already protected. Check its remaining slots
            # with exactly those slots credited once, without adding a second
            # hypothetical path. Converted slots remain committed or spent.
            shortfall = replay.budget.check(
                hold.quotes, converting=tuple(q.work.key for q in hold.quotes)
            )
            return shortfall.resource if shortfall else None
        estimates = Estimates(conn)
        for provider in providers(live):
            owner = uuid5(budget.run.run_id, f"capacity/{n}/page/{provider.value}")
            cost = request_cost(provider, 1)
            bound = ServiceBound(
                provider=provider.value,
                request_sha256=digest(str(owner)),
                max_cost_usd=cost,
                basis="configured_upper_bound" if cost else "documented_free",
                depth=1,
            )
            pages = tuple(
                Work(owner=owner, round_number=n, stage="page", index=i, bound=bound)
                for i in range(2 if provider == DiscoveryProvider.PUBMED else 1)
            )
            steps = (
                *pages,
                minimum.scout,
                minimum.capture,
                minimum.extraction,
                minimum.analysis,
            )
            for work in steps:
                replay.budget.validate(work)
            shortfall = replay.budget.check(tuple(estimates.quote(work) for work in steps))
            if shortfall is None:
                return None
            blocker = shortfall.resource
    return blocker


def bounded_model_template(work: Work, *, max_serialized_input_bytes: int) -> Work:
    """Reserve a caller-enforced upper bound for a complete serialized model input.

    The bound covers the entire adapter payload, including envelope, escaped
    prompt, and schema. It is a byte limit because the V3 estimator charges one
    token per UTF-8 byte. The caller must enforce it on every concrete request
    with ``check_model_template`` immediately before dispatch.
    """
    from researchassistant.providers.pricing import v3_price_cap
    from researchassistant.providers.v3_forecast import validate_request_bound

    bound = work.bound
    if not isinstance(bound, RequestBound) or work.stage not in {"scout", "extractor"}:
        raise ValueError("expected Scout or extractor model work")
    if max_serialized_input_bytes < bound.input_tokens:
        raise ValueError("input allowance below the rendered request")
    if max_serialized_input_bytes + bound.output_tokens > bound.context:
        raise ValueError("input allowance exceeds model context")
    updated = bound.model_copy(
        update={
            "input_tokens": max_serialized_input_bytes,
            "max_cost_usd": v3_price_cap(
                bound.route.model, price_version=bound.price_version
            ).upper_bound(max_serialized_input_bytes, bound.output_tokens),
        }
    )
    validate_request_bound(updated, updated.route)
    return work.model_copy(update={"bound": updated})


def check_model_template(template: Work, concrete: Work) -> None:
    """Reject a concrete model request that exceeds its owned reservation."""
    prior, current = template.bound, concrete.bound
    if (
        not isinstance(prior, RequestBound)
        or not isinstance(current, RequestBound)
        or template.stage != concrete.stage
        or template.round_number != concrete.round_number
        or template.prompt_sha256 != concrete.prompt_sha256
        or prior.route != current.route
        or prior.endpoint != current.endpoint
        or prior.context != current.context
        or prior.price_version != current.price_version
        or prior.cache_retention != current.cache_retention
        or prior.service_tier != current.service_tier
        or current.input_tokens > prior.input_tokens
        or current.output_tokens > prior.output_tokens
        or current.max_cost_usd > prior.max_cost_usd
        or concrete.size > template.size
        or concrete.source_tokens > template.source_tokens
        or concrete.source_calls > template.source_calls
    ):
        raise ValueError("concrete request exceeds model template")


def capture_work(
    budget: RunBudget, adapter: object, action: object, index: int, request: object
) -> Work:
    """Bind one direct/local Wigolo capture to its exact acquisition input."""
    from decimal import Decimal

    from researchassistant.contracts.v3_actions import Action
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import WigoloConfig

    if type(adapter) is not WigoloAcquisitionAdapter or not isinstance(
        adapter._config, WigoloConfig
    ):
        raise ValueError("capture requires the local Wigolo acquisition adapter")
    if (
        not isinstance(action, Action)
        or action.run != budget.run.ref
        or not isinstance(request, ScrapeRequest)
    ):
        raise ValueError("foreign capture action or request")
    inputs = adapter.capture_input(request, budget.run.raw_claim)
    return Work(
        owner=action.action_id,
        round_number=action.round_number,
        index=index,
        stage="capture",
        bound=ServiceBound(
            provider=inputs.provider,
            request_sha256=fingerprint(inputs),
            max_cost_usd=Decimal(0),
            basis="documented_free",
        ),
    )
