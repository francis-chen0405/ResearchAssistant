"""Checkpoint-derived coordinator inputs; snapshots never authorize dispatch.

Work bounds must come from the owners of the actual downstream transports. In
particular, an empty Scout request is not an upper bound on a future request.
"""

from collections.abc import Callable
from uuid import uuid5

from researchassistant.agents.v3_analysis import analyst_template
from researchassistant.agents.v3_passages import extraction_request
from researchassistant.agents.v3_search import Capacity, providers
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_director import Opportunities
from researchassistant.contracts.v3_transition import (
    ActionDone,
    OpenRound,
    RoundSettled,
)
from researchassistant.providers.v3_admission import Estimates, RunBudget
from researchassistant.providers.v3_budget import ServiceBound, Work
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
    from researchassistant.contracts.research_discovery import ScoutCandidate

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
    try:
        return budget.model_work(
            scout_request(budget, data),
            owner=uuid5(budget.run.run_id, f"capacity/{round_number}/scout"),
            round_number=round_number,
            size=1,
        )
    except ValueError as exc:
        raise MissingCapacityBound("one bounded Scout candidate exceeds the model route") from exc


def production_capacity(budget: RunBudget, checkpoint: Checkpoint, adapter: object) -> Capacity:
    """Construct an actual one-candidate path for the configured local adapter."""
    from researchassistant.contracts.scraping import ScrapeRequest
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
            ScrapeRequest(url="https://example.org/", timeout_seconds=10),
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
    pending.extend(f"request/{p}" for p in checkpoint.budget.unresolved)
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
        estimates = Estimates(conn)
        for provider in providers(replay.checkpoint()):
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
            steps = (*pages, minimum.scout, minimum.capture, minimum.extraction, minimum.analysis)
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

    from researchassistant.contracts.scraping import ScrapeRequest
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
