"""Pure V3 budget journal. Estimates size plans, only full bounds authorize calls."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, Decimal, localcontext
from typing import Literal, Self
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from researchassistant.common.money import ExactUSD, add_usd, nonnegative_difference_usd
from researchassistant.contracts.model_contracts import (
    DiscoveryProvider,
    ModelUsageCostBasis,
    ModelUsageMetadata,
)
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_capture import CaptureFailure, CaptureReceipt
from researchassistant.contracts.v3_common import (
    Digest,
    Round,
    Text,
    V3Model,
    V3RunRef,
    fingerprint,
)
from researchassistant.contracts.v3_evidence import Attempt, Extraction, Outcome
from researchassistant.contracts.v3_run import V3Run
from researchassistant.contracts.v3_settings import V3ProviderBudget
from researchassistant.providers.pricing import v3_cache_prices_for_route, v3_price_cap
from researchassistant.providers.query_prices import COSTS, PROVIDER_CAPS, request_cost
from researchassistant.providers.v3_forecast import (
    ForecastIdentity,
    RequestBound,
    StageForecast,
    forecast_identity,
    validate_request_bound,
)

POLICY = "researchassistant-v3-progressive-v1"
Stage = Literal[
    "planner",
    "research_director",
    "search_agent",
    "page",
    "scout",
    "capture",
    "resolve",
    "source_selection",
    "extractor",
    "analyst",
    "synthesizer",
    "reviewer",
    "citation",
]
Priority = Literal["analysis", "extraction", "capture", "screen", "citation", "targeted", "broad"]
PRIORITIES = (
    "analysis",
    "extraction",
    "capture",
    "screen",
    "citation",
    "targeted",
    "broad",
)
ZERO = Decimal(0)


def firecrawl_request_bound(budget: V3ProviderBudget) -> Decimal:
    """Split the run estimate across its frozen allowance, including legacy single calls."""
    if not budget.max_requests:
        return ZERO
    with localcontext() as context:
        context.prec = max(50, len(budget.max_cost_usd.as_tuple().digits))
        context.rounding = ROUND_CEILING
        return budget.max_cost_usd / budget.max_requests


class ServiceBound(V3Model):
    """A single physical page, subrequest, citation lookup or capture."""

    provider: Text
    request_sha256: Digest
    max_cost_usd: ExactUSD
    basis: Literal["documented_free", "configured_upper_bound"]
    depth: int = Field(default=50, ge=1, le=50)
    route: Text | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def priced(self) -> Self:
        if (self.max_cost_usd == 0) != (self.basis == "documented_free"):
            raise ValueError("unpriced service request")
        return self


class Work(V3Model):
    # Stable source UUID for extraction/group slots, action UUID for other steps.
    owner: UUID
    stage: Stage
    round_number: Round
    index: int = Field(default=0, ge=0)
    number: int = Field(default=1, ge=1, le=2)
    bound: RequestBound | ServiceBound
    prompt_sha256: Digest | None = None
    size: int = Field(default=1, ge=1)
    source_calls: int = Field(default=3, ge=1, le=3)
    source_tokens: int = Field(default=60000, ge=1, le=60000)

    @property
    def key(self) -> str:
        return f"{self.owner}/{self.stage}/{self.index}/{self.number}"

    @property
    def identity(self) -> ForecastIdentity | None:
        if isinstance(self.bound, RequestBound) and self.prompt_sha256:
            return forecast_identity(self.bound, self.prompt_sha256, self.size)
        return None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if isinstance(self.bound, RequestBound):
            if self.stage != self.bound.route.stage or not self.prompt_sha256:
                raise ValueError("model stage or prompt mismatch")
        elif self.stage not in {"page", "citation", "capture", "resolve"} or self.prompt_sha256:
            raise ValueError("wrong service stage")
        if self.stage == "resolve" and self.number != 1:
            raise ValueError("academic requests cannot be retried")
        if self.stage == "analyst" and (self.index > 1 or self.size > 4):
            raise ValueError("invalid Analyst group")
        if self.stage == "extractor" and self.index:
            raise ValueError("only one extraction per source")
        if self.stage == "scout" and self.size > 10:
            raise ValueError("Scout batch exceeds ten")
        return self

    def resources(self, estimate: StageForecast | None = None) -> dict[str, Decimal]:
        cost = estimate.cost_usd if estimate else self.bound.max_cost_usd
        if isinstance(self.bound, ServiceBound):
            pool = "acquisition" if self.stage in {"capture", "resolve"} else "provider"
            name = f"{pool}/{self.bound.provider}"
            return {f"{name}/calls": Decimal(1), f"{name}/usd": cost}
        tokens = Decimal(
            estimate.total_tokens
            if estimate
            else self.bound.input_tokens + self.bound.output_tokens
        )
        charges = {"model/calls": Decimal(1), "model/tokens": tokens, "model/usd": cost}
        if self.stage in {"extractor", "analyst"}:
            charges[f"source/{self.owner}/calls"] = Decimal(1)
            charges[f"source/{self.owner}/tokens"] = tokens
        if self.stage == "scout" and self.number == 1:
            charges[f"scout/{self.round_number}"] = Decimal(self.size)
        return charges


class Quote(V3Model):
    work: Work
    forecast: StageForecast | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        bound = self.work.bound
        f = self.forecast
        if isinstance(bound, RequestBound):
            if (
                not f
                or f.cost_usd > bound.max_cost_usd
                or f.total_tokens != bound.input_tokens + f.output_tokens
                or f.output_tokens > bound.output_tokens
            ):
                raise ValueError("invalid model estimate")
        elif f:
            raise ValueError("service cannot draw model funds")
        return self


class Plan(V3Model):
    priority: Priority
    steps: tuple[Work, ...] = Field(min_length=1)
    # Expected additional batches inform sizing but earn no lease or permission to send.
    additional: tuple[Work, ...] = ()
    scout_capacity: int = Field(default=60, ge=0, le=60)

    @model_validator(mode="after")
    def complete(self) -> Self:
        if len({s.key for s in self.steps}) != len(self.steps):
            raise ValueError("duplicate work")
        stages = {s.stage for s in self.steps}
        if self.priority in {"targeted", "broad"}:
            if not {"page", "scout", "capture", "extractor", "analyst"} <= stages:
                raise ValueError("incomplete follow-up path")
            if len({s.round_number for s in self.steps}) != 1:
                raise ValueError("mixed follow-up rounds")
            if any(s.number != 1 for s in self.steps):
                raise ValueError("do not prepay retries")
            pages = [s for s in self.steps if s.stage == "page"]
            for owner in {p.owner for p in pages}:
                requests = [p for p in pages if p.owner == owner]
                provider = requests[0].bound.provider
                if (
                    len(requests) > 3
                    or any(p.bound.provider != provider for p in requests)
                    or (provider == "pubmed" and len(requests) < 2)
                ):
                    raise ValueError("incomplete or inconsistent provider page")
        if "page" in stages and self.priority not in {"targeted", "broad"}:
            raise ValueError("web search requires a viable path")
        if self.priority == "citation" and "citation" not in stages:
            raise ValueError("missing citation")
        if self.priority == "analysis" and stages != {"analyst"}:
            raise ValueError("analysis requires extracted material")
        if self.priority == "extraction" and not stages <= {
            "extractor",
            "analyst",
            "source_selection",
        }:
            raise ValueError("invalid source queue")
        if self.priority == "capture" and not stages <= {
            "capture",
            "resolve",
            "extractor",
            "analyst",
        }:
            raise ValueError("invalid capture queue")
        if "resolve" in stages and (self.priority != "capture" or len(self.steps) != 1):
            raise ValueError("academic request requires an individual capture plan")
        if self.priority == "screen":
            if (
                len(self.steps) != 4
                or stages != {"scout", "capture", "extractor", "analyst"}
                or len({s.round_number for s in self.steps}) != 1
                or any(s.number != 1 for s in self.steps)
                or next(s for s in self.steps if s.stage == "scout").size != 1
                or next(s for s in self.steps if s.stage == "scout").owner
                != next(s for s in self.steps if s.stage == "capture").owner
                or self.additional
            ):
                raise ValueError("invalid rolling Scout path")
        first_groups = {
            (a.owner, a.round_number) for a in self.steps if a.stage == "analyst" and a.index == 0
        }
        for s in self.steps:
            if s.stage == "extractor" and (s.owner, s.round_number) not in first_groups:
                raise ValueError("extraction needs an owned Analyst group")
        return self


class BudgetEvent(V3Model):
    run: V3RunRef
    policy: Literal["researchassistant-v3-progressive-v1"] = POLICY


class BudgetHold(BudgetEvent):
    plan_id: UUID
    priority: Priority
    quotes: tuple[Quote, ...] = Field(min_length=1)


class BudgetRebind(BudgetEvent):
    """Convert a round's provisional minimum into one captured source pair."""

    from_plan_id: UUID
    source: SourceRef
    origin_id: UUID
    keys: tuple[Text, Text]
    hold: BudgetHold


class BudgetStart(BudgetEvent):
    physical_id: UUID
    quote: Quote
    attempt: Attempt | None = None


class BudgetFinish(BudgetEvent):
    physical_id: UUID
    state: Literal["completed", "invalid_output", "pre_dispatch_failure", "unknown", "failed"]
    # Omit absent diagnostics so historic receipt hashes remain stable.
    validation_code: (
        Literal[
            "malformed_json",
            "schema_validation_failure",
            "truncated_output",
            "semantic_validation",
        ]
        | None
    ) = Field(default=None, exclude_if=lambda value: value is None)
    validation_field: str | None = Field(
        default=None,
        pattern=r"^[a-zA-Z_][a-zA-Z_0-9]{0,63}$",
        exclude_if=lambda v: v is None,
    )
    # Older receipts retained the full exposure for pre-dispatch failures.
    # An explicit marker preserves their replay semantics.
    no_dispatch_charge: Literal[True] | None = Field(default=None, exclude_if=lambda v: v is None)
    usage: ModelUsageMetadata | None = None
    service_cost_usd: ExactUSD | None = None
    outcome: Outcome | None = None
    result_json: str | None = None
    capture: CaptureReceipt | None = Field(default=None, exclude_if=lambda v: v is None)
    unusable_results: int = Field(default=0, ge=0)
    usable_results: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def no_dispatch_is_unbilled(self) -> Self:
        if self.no_dispatch_charge and (
            self.state != "pre_dispatch_failure"
            or self.usage is not None
            or self.service_cost_usd not in (None, ZERO)
            or self.result_json is not None
            or self.capture is not None
            or self.unusable_results
            or self.usable_results is not None
            or self.outcome is not None
            and self.outcome.state != "pre_dispatch_failure"
        ):
            raise ValueError("invalid no-dispatch receipt")
        return self


class BudgetRelease(BudgetEvent):
    plan_id: UUID
    reason: Literal[
        "empty_page",
        "no_candidate",
        "no_passage",
        "capture_failed",
        "capture_replaced",
        "capture_unavailable",
        "duplicate_capture",
        "capture_conflict",
        "cancelled",
        "planning_failed",
        "planned",
        "round_drained",
        "unused_at_stop",
    ]
    keys: tuple[Text, ...] = Field(min_length=1)
    evidence_sha256: Digest
    detail: Literal["no_useful_passage", "no_complete_passage_fits", "budget_blocked"] | None = (
        Field(default=None, exclude_if=lambda v: v is None)
    )

    @model_validator(mode="after")
    def valid_detail(self) -> Self:
        if self.detail is not None and self.reason != "no_passage":
            raise ValueError("release detail requires no-passage reason")
        return self


BudgetRecord = BudgetHold | BudgetRebind | BudgetStart | BudgetFinish | BudgetRelease


class Balance(V3Model):
    resource: Text
    limit: ExactUSD
    spent: ExactUSD
    committed: ExactUSD
    held: ExactUSD
    forecast: ExactUSD
    remaining: ExactUSD


class Shortfall(V3Model):
    resource: Text
    required: ExactUSD
    available: ExactUSD
    held: ExactUSD
    committed: ExactUSD
    reason: Literal["limit", "wait_for_settlement", "forecast", "unknown_outcome", "scout_capacity"]


class BudgetProgress(V3Model):
    """Read-only numbers for progress consumers. Excludes all request and result data."""

    balances: tuple[Balance, ...]
    unresolved: tuple[UUID, ...]
    unmeasured: tuple[UUID, ...]
    unusable_results: int
    forecast_errors: tuple[tuple[UUID, Decimal, int], ...]


def optional_followup(work: Work) -> bool:
    """A lost later search decision cannot authorize further discovery."""
    return work.stage == "search_agent" and work.round_number > 1


def lost_planning(work: Work) -> bool:
    return work.stage == "research_director" or optional_followup(work)


def isolated_unknown(work: Work, finish: BudgetFinish) -> bool:
    """Keep the entire reservation. Never infer a decision or retry a lost call."""
    return finish.state == "unknown" and (
        work.stage in {"capture", "resolve"}
        or lost_planning(work)
        # A reported price outside the bound still requires reconciliation.
        or (work.stage == "page" and finish.result_json is None)
    )


class BudgetSnapshot(BudgetProgress):
    holds: tuple[BudgetHold, ...]
    starts: tuple[BudgetStart, ...]
    finishes: tuple[BudgetFinish, ...]
    no_passage_releases: tuple[BudgetRelease, ...] = Field(default=(), exclude_if=lambda v: not v)

    @property
    def blocking_unresolved(self) -> tuple[UUID, ...]:
        """Unsettled work blocks progress; isolated terminal losses do not."""
        starts = {s.physical_id: s for s in self.starts}
        finishes = {f.physical_id: f for f in self.finishes}
        return tuple(
            pid
            for pid in self.unresolved
            if not (
                pid in starts
                and pid in finishes
                and isolated_unknown(starts[pid].quote.work, finishes[pid])
            )
        )

    def progress(self) -> BudgetProgress:
        return BudgetProgress.model_validate(
            self.model_dump(include=set(BudgetProgress.model_fields))
        )

    def balance(self, name: str) -> Balance:
        return next(b for b in self.balances if b.resource == name)


def measured(start: BudgetStart, finish: BudgetFinish) -> bool:
    """A complete audited charge or no refund. Never use an unverified discount."""
    bound = start.quote.work.bound
    if finish.state in {"unknown", "pre_dispatch_failure"}:
        return False
    if isinstance(bound, ServiceBound):
        if finish.usage is not None:
            raise ValueError("provider fee cannot settle model usage")
        if finish.service_cost_usd is not None and finish.service_cost_usd > bound.max_cost_usd:
            raise ValueError("provider fee exceeds request bound")
        return finish.service_cost_usd is not None
    if finish.service_cost_usd is not None:
        raise ValueError("model cannot settle provider fee")
    u = finish.usage
    if (
        u is None
        or u.input_tokens is None
        or u.input_tokens <= 0
        or u.output_tokens is None
        or u.cost_usd is None
        or u.usage_cost_basis is None
    ):
        return False
    if u.input_tokens > bound.input_tokens or u.output_tokens > bound.output_tokens:
        raise ValueError("usage exceeds request bound")
    if u.usage_cost_basis == ModelUsageCostBasis.CONFIGURED_PRICE_CAP:
        expected = v3_price_cap(bound.route.model).upper_bound(u.input_tokens, u.output_tokens)
    else:
        prices = v3_cache_prices_for_route(
            bound.endpoint.removesuffix("/chat/completions"), bound.route.model
        )
        if not prices or u.cached_input_tokens is None:
            return False
        expected = prices.estimate(
            prompt=u.input_tokens,
            cached=u.cached_input_tokens,
            output=u.output_tokens,
            cache_writes=u.cache_write_tokens,
        )
    return expected == u.cost_usd <= bound.max_cost_usd


def add(target: dict[str, Decimal], values: dict[str, Decimal]) -> None:
    for key, value in values.items():
        target[key] = add_usd(target.get(key, ZERO), value)


def subtract(target: dict[str, Decimal], values: dict[str, Decimal]) -> None:
    for key, amount in values.items():
        if amount > target[key]:
            raise ValueError("unowned capacity")
        target[key] = nonnegative_difference_usd(target[key], amount)


class BudgetLedger:
    """Rebuilt inside the current journal snapshot, never shared across workers."""

    def __init__(self, run: V3Run) -> None:
        settings = run.settings
        self.run = run
        self.ref = run.ref
        self.limits = {
            "model/calls": Decimal(settings.round_limits.physical_calls_per_run),
            "model/tokens": Decimal(settings.round_limits.model_tokens_per_run),
            "model/usd": settings.budgets.max_model_cost_usd,
        }
        for pool, budgets in (
            ("provider", settings.budgets.provider_budgets),
            ("acquisition", settings.budgets.acquisition_budgets),
        ):
            for b in budgets:
                count, cost = b.max_requests, b.max_cost_usd
                if pool == "provider" and b.provider in DiscoveryProvider._value2member_map_:
                    p = DiscoveryProvider(b.provider)
                    count = min(count, PROVIDER_CAPS[p])
                    cost = min(cost, COSTS[p] * PROVIDER_CAPS[p])
                self.limits[f"{pool}/{b.provider}/calls"] = Decimal(count)
                self.limits[f"{pool}/{b.provider}/usd"] = cost
        self.holds: dict[str, tuple[UUID, Quote]] = {}
        self.plans: dict[UUID, BudgetHold] = {}
        self.starts: dict[UUID, BudgetStart] = {}
        self.by_work: dict[str, BudgetStart] = {}
        self.finishes: dict[UUID, BudgetFinish] = {}
        self.closed: set[str] = set()
        self.spent: dict[str, Decimal] = {}
        self.held: dict[str, Decimal] = {}
        self.committed: dict[str, Decimal] = {}
        self.errors: list[tuple[UUID, Decimal, int]] = []
        self.inflight: set[UUID] = set()
        self.unknown: set[UUID] = set()
        self.unmeasured: set[UUID] = set()
        self.no_passage_releases: list[BudgetRelease] = []

    def validate(self, w: Work) -> None:
        settings = self.run.settings
        b = w.bound
        if isinstance(b, RequestBound):
            route = next(r for r in settings.routes if r.stage == w.stage)
            validate_request_bound(b, route)
            if (
                w.stage == "source_selection"
                and b.input_tokens > settings.round_limits.selection_input_tokens
            ):
                raise ValueError("selection input exceeds configured limit")
        elif w.stage == "page":
            if not any(p.enabled and p.provider == b.provider for p in settings.providers):
                raise ValueError("disabled search provider")
            if b.max_cost_usd < request_cost(DiscoveryProvider(b.provider), b.depth):
                raise ValueError("underpriced provider page")
        elif w.stage == "citation":
            if b.provider not in settings.expansion_permissions.citation_providers:
                raise ValueError("disabled citation provider")
            if b.provider in DiscoveryProvider._value2member_map_ and b.max_cost_usd < request_cost(
                DiscoveryProvider(b.provider), b.depth
            ):
                raise ValueError("underpriced citation")
        else:
            if w.stage == "resolve":
                allowed = {
                    "ncbi",
                    "openalex",
                    "unpaywall",
                    "openalex_content",
                    "wigolo",
                    "firecrawl",
                }
                primary = self.holds.get(f"{w.owner}/capture/{w.index // 16}/1")
                if primary and isinstance(primary[1].work.bound, ServiceBound):
                    allowed.add(primary[1].work.bound.provider)
                expected_cost = Decimal("0.01") if b.provider == "openalex_content" else ZERO
                if b.provider == "firecrawl":
                    configured = next(
                        (
                            x
                            for x in settings.budgets.acquisition_budgets
                            if x.provider == "firecrawl"
                        ),
                        None,
                    )
                    expected_cost = (
                        firecrawl_request_bound(configured)
                        if configured and configured.max_cost_usd
                        else ZERO
                    )
                    if not expected_cost or not configured.max_requests:
                        raise ValueError("disabled academic Firecrawl fallback")
                if b.provider not in allowed or b.max_cost_usd != expected_cost:
                    raise ValueError("invalid academic request price or provider")
            if b.provider == "firecrawl" and w.number != 2 and w.stage != "resolve":
                raise ValueError("Firecrawl requires an eligible primary capture failure")
            budget = next(
                (x for x in settings.budgets.acquisition_budgets if x.provider == b.provider),
                None,
            )
            if not budget:
                raise ValueError("missing acquisition budget")
            if not b.max_cost_usd and budget.max_cost_usd:
                raise ValueError("paid acquisition requires a nonzero upper bound")

    def _limits(self, quotes: Iterable[Quote]) -> dict[str, Decimal]:
        limits = {}
        for q in quotes:
            w = q.work
            if w.stage in {"extractor", "analyst"}:
                for suffix, cap in (
                    ("calls", w.source_calls),
                    ("tokens", w.source_tokens),
                ):
                    name = f"source/{w.owner}/{suffix}"
                    limits[name] = min(
                        limits.get(name, self.limits.get(name, Decimal(cap))),
                        Decimal(cap),
                    )
            if w.stage == "scout":
                limits[f"scout/{w.round_number}"] = Decimal(60)
        return limits

    def balances(self) -> tuple[Balance, ...]:
        estimated: dict[str, Decimal] = {}
        for _, q in self.holds.values():
            add(estimated, q.work.resources(q.forecast))
        rows = []
        for key, cap in self.limits.items():
            h, c, s = (
                self.held.get(key, ZERO),
                self.committed.get(key, ZERO),
                self.spent.get(key, ZERO),
            )
            rows.append(
                Balance(
                    resource=key,
                    limit=cap,
                    held=h,
                    committed=c,
                    spent=s,
                    forecast=estimated.get(key, ZERO),
                    remaining=nonnegative_difference_usd(cap, add_usd(h, c, s)),
                )
            )
        return tuple(rows)

    def check(
        self,
        quotes: tuple[Quote, ...],
        *,
        converting: str | tuple[str, ...] | None = None,
        additional: tuple[Quote, ...] = (),
    ) -> Shortfall | None:
        needed: dict[str, Decimal] = {}
        predicted: dict[str, Decimal] = {}
        for q in quotes:
            add(needed, q.work.resources())
        for q in (*quotes, *additional):
            add(predicted, q.work.resources(q.forecast))
        limits = self._limits((*quotes, *additional))
        credit: dict[str, Decimal] = {}
        keys = (converting,) if isinstance(converting, str) else converting or ()
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate converting hold")
        for key in keys:
            if key in self.holds:
                add(credit, self.holds[key][1].work.resources())
        for totals in (needed, predicted):
            for key, amount in totals.items():
                limit = limits.get(key, self.limits.get(key))
                if limit is None:
                    raise ValueError("unpriced resource")
                h = nonnegative_difference_usd(self.held.get(key, ZERO), credit.get(key, ZERO))
                c = self.committed.get(key, ZERO)
                spent = self.spent.get(key, ZERO)
                if add_usd(h, c, spent, amount) <= limit:
                    continue
                pending = add_usd(
                    *(self.starts[i].quote.work.resources().get(key, ZERO) for i in self.inflight)
                )
                wait = (
                    not key.endswith("/calls")
                    and not key.startswith("scout/")
                    and add_usd(h, spent, amount, nonnegative_difference_usd(c, pending)) <= limit
                )
                return Shortfall(
                    resource=key,
                    required=amount,
                    available=nonnegative_difference_usd(limit, add_usd(h, c, spent)),
                    held=h,
                    committed=c,
                    reason="wait_for_settlement"
                    if wait
                    else "forecast"
                    if totals is predicted
                    else "limit",
                )
        return None

    def _retire(self, key: str) -> None:
        _, held = self.holds.pop(key)
        subtract(self.held, held.work.resources())

    @property
    def blocking_unknown(self) -> set[UUID]:
        return {
            pid
            for pid in self.unknown
            if not isolated_unknown(self.starts[pid].quote.work, self.finishes[pid])
        }

    def apply(self, event: BudgetRecord) -> None:
        if event.run != self.ref:
            raise ValueError("foreign budget owner")
        if isinstance(event, BudgetFinish):
            self.finish(event)
            return
        if isinstance(event, BudgetRelease):
            self.release(event)
            return
        if self.blocking_unknown:
            raise ValueError("unresolved transport")
        if isinstance(event, BudgetRebind):
            self.rebind(event)
            return
        start = isinstance(event, BudgetStart)
        quotes = (event.quote,) if start else event.quotes
        if not start and event.priority == "screen":
            Plan(priority="screen", steps=tuple(q.work for q in quotes))
        if len({q.work.key for q in quotes}) != len(quotes):
            raise ValueError("duplicate budget owner")
        for q in quotes:
            w = q.work
            self.validate(w)
            if w.key in self.by_work or w.key in self.closed:
                raise ValueError("work already started or closed")
            if w.key in self.holds:
                plan_id, prior_quote = self.holds[w.key]
                prior = prior_quote.work
                if start:
                    self._require_ready(w, self.plans[plan_id])
                if (
                    not start
                    or prior.round_number != w.round_number
                    or prior.prompt_sha256 != w.prompt_sha256
                    or (w.stage == "scout" and w.size > prior.size)
                    or (
                        isinstance(prior.bound, ServiceBound)
                        and prior.bound.provider != w.bound.provider
                    )
                ):
                    raise ValueError("conflicting hold owner")
            elif (
                w.stage in {"page", "search_agent", "citation", "capture", "extractor"}
                and w.number == 1
            ):
                if start:
                    raise ValueError("missing downstream protection")
            if w.stage == "resolve":
                # Every academic request belongs to a protected capture.
                capture_index, step = divmod(w.index, 16)
                primary_key = f"{w.owner}/capture/{capture_index}/1"
                primary = self.holds.get(primary_key)
                if not primary or primary[1].work.round_number != w.round_number:
                    raise ValueError("academic request lacks its owned capture hold")
                if step:
                    previous = self.by_work.get(f"{w.owner}/resolve/{w.index - 1}/1")
                    finish = self.finishes.get(previous.physical_id) if previous else None
                    if (
                        not finish
                        or finish.state == "unknown"
                        or (
                            finish.capture
                            and (
                                not finish.capture.snapshot.mapping.document
                                or finish.capture.snapshot.mapping.document.access == "full_text"
                            )
                        )
                    ):
                        raise ValueError("academic step requires a settled prior step")
                if w.bound.provider == "firecrawl":
                    previous = (
                        self.by_work.get(f"{w.owner}/resolve/{w.index - 1}/1") if step else None
                    )
                    finish = self.finishes.get(previous.physical_id) if previous else None
                    if not finish or finish.state != "failed" or not finish.result_json:
                        raise ValueError("academic Firecrawl requires an eligible failure")
                    failure = CaptureFailure.model_validate_json(finish.result_json)
                    if (
                        failure.code
                        in {
                            "authentication_failure",
                            "paywalled",
                            "challenge_blocked",
                            "unusable_browser_check",
                            "unusable_login",
                        }
                        or previous.quote.work.bound.provider != primary[1].work.bound.provider
                        or previous.quote.work.bound.request_sha256 != fingerprint(failure.request)
                        or w.bound.request_sha256 != fingerprint(failure.firecrawl_input())
                    ):
                        raise ValueError("changed academic Firecrawl fallback")
                if any(
                    s.quote.work.owner == w.owner
                    and s.quote.work.stage == "resolve"
                    and s.quote.work.index // 16 == capture_index
                    and (f := self.finishes.get(s.physical_id))
                    and f.capture
                    and (
                        not f.capture.snapshot.mapping.document
                        or f.capture.snapshot.mapping.document.access == "full_text"
                    )
                    for s in self.starts.values()
                ):
                    raise ValueError("academic capture already settled")
            if w.number == 2 and w.stage == "capture":
                previous = self.by_work.get(w.key.removesuffix("/2") + "/1")
                finish = self.finishes.get(previous.physical_id) if previous else None
                if (
                    not previous
                    or not finish
                    or finish.state != "failed"
                    or not finish.result_json
                    or not isinstance(w.bound, ServiceBound)
                    or w.bound.provider != "firecrawl"
                ):
                    raise ValueError("fallback requires a settled eligible capture failure")
                failure = CaptureFailure.model_validate_json(finish.result_json)
                configured = next(
                    (
                        b
                        for b in self.run.settings.budgets.acquisition_budgets
                        if b.provider == "firecrawl"
                    ),
                    None,
                )
                if (
                    previous.quote.work.bound.request_sha256 != fingerprint(failure.request)
                    or previous.quote.work.bound.provider != failure.request.provider
                    or w.bound.request_sha256 != fingerprint(failure.firecrawl_input())
                    or not configured
                    or not configured.max_requests
                    or configured.max_cost_usd <= 0
                    or w.bound.max_cost_usd != firecrawl_request_bound(configured)
                    or (start and w.key not in self.holds)
                ):
                    raise ValueError("changed or exhausted Firecrawl fallback")
            elif w.number == 2:
                previous = self.by_work.get(w.key.removesuffix("/2") + "/1")
                if (
                    not start
                    or not previous
                    or previous.physical_id not in self.finishes
                    or self.finishes[previous.physical_id].state != "invalid_output"
                    or previous.physical_id in self.unmeasured
                    or previous.quote.work.bound.request_sha256 != w.bound.request_sha256
                    or previous.quote.work.size != w.size
                    or previous.quote.work.round_number != w.round_number
                    or previous.quote.work.prompt_sha256 != w.prompt_sha256
                    or (w.stage == "extractor" and f"{w.owner}/analyst/0/1" not in self.holds)
                ):
                    raise ValueError(
                        "retry requires a measured invalid response on identical input"
                    )
        if self.check(quotes, converting=event.quote.work.key if start else None):
            raise ValueError("budget exhausted")
        self.limits.update(self._limits(quotes))
        if start:
            if event.physical_id in self.starts:
                raise ValueError("physical ID reused")
            if event.quote.work.key in self.holds:
                self._retire(event.quote.work.key)
            add(self.committed, event.quote.work.resources())
            self.by_work[event.quote.work.key] = event
            self.starts[event.physical_id] = event
            self.inflight.add(event.physical_id)
        else:
            if event.plan_id in self.plans:
                raise ValueError("duplicate plan")
            self.plans[event.plan_id] = event
            for q in quotes:
                self.holds[q.work.key] = (event.plan_id, q)
                add(self.held, q.work.resources())

    def rebind(self, event: BudgetRebind) -> None:
        """No funds become unowned between the provisional and concrete pair."""
        original = self.plans.get(event.from_plan_id)
        source, new = event.source, event.hold
        old_owner = uuid5(event.from_plan_id, "source")
        expected = (
            f"{old_owner}/extractor/0/1",
            f"{old_owner}/analyst/0/1",
        )
        if (
            not original
            or original.priority not in {"targeted", "broad"}
            or source.run != self.ref
            or source.source_id == old_owner
            or event.keys != expected
            or any(k not in self.holds or self.holds[k][0] != event.from_plan_id for k in expected)
            or new.run != self.ref
            or new.plan_id != uuid5(source.source_id, "passages-v1")
            or new.priority != "extraction"
            or len(new.quotes) != 2
            or new.plan_id in self.plans
        ):
            raise ValueError("invalid provisional source rebind")
        for key, quote in zip(expected, new.quotes, strict=True):
            prior = self.holds[key][1].work
            actual = quote.work
            self.validate(actual)
            if (
                actual.owner != source.source_id
                or actual.stage != prior.stage
                or actual.round_number != prior.round_number
                or actual.index != 0
                or actual.number != 1
                or actual.prompt_sha256 != prior.prompt_sha256
                or not isinstance(prior.bound, RequestBound)
                or not isinstance(actual.bound, RequestBound)
                or prior.bound.route != actual.bound.route
                or actual.key in self.holds
                or actual.key in self.closed
                or actual.key in self.by_work
            ):
                raise ValueError("source rebind changed stage or route")
        if self.check(new.quotes, converting=expected):
            raise ValueError("source rebind exceeds budget")
        for key in expected:
            self._retire(key)
            self.closed.add(key)
        self.apply(new)

    def _require_ready(self, work: Work, plan: BudgetHold) -> None:
        # Independent queries and groups can run in parallel. Planning decisions
        # must be known before consuming any provider or dependent source slots.
        dependencies = {
            "search_agent": {"research_director"},
            "page": {"research_director", "search_agent"},
            "extractor": {"source_selection"},
        }
        for item in plan.quotes:
            w = item.work
            if w.stage not in dependencies.get(work.stage, ()):
                continue
            start = self.by_work.get(w.key.removesuffix("/1") + "/2") or self.by_work.get(w.key)
            finish = self.finishes.get(start.physical_id) if start else None
            if not finish or finish.state != "completed":
                raise ValueError("missing completed decision")

    def close_source_slots(self, owner: UUID, stages: tuple[str, ...], index: int = 0) -> None:
        """Only retire the blocked source slot, never other sources in its queue."""
        for stage in stages:
            key = f"{owner}/{stage}/{index}/1"
            if key in self.holds:
                self._retire(key)
                self.closed.add(key)

    def finish(self, event: BudgetFinish) -> None:
        pid = event.physical_id
        if pid not in self.inflight:
            raise ValueError("unknown or settled reservation")
        start = self.starts[pid]
        w = start.quote.work
        if event.validation_field and not event.validation_code:
            raise ValueError("validation field requires a diagnostic code")
        if event.validation_code and event.state != "invalid_output":
            raise ValueError("validation diagnostics require an invalid response")
        if event.unusable_results and w.stage != "page":
            raise ValueError("only pages have unusable search results")
        if event.state == "unknown":
            self.unknown.add(pid)
        if event.no_dispatch_charge:
            subtract(self.committed, w.resources())
        elif not measured(start, event):
            self.unmeasured.add(pid)
        else:
            actual = w.resources()
            subtract(self.committed, actual)
            if event.usage:
                u = event.usage
                tokens = u.input_tokens + u.output_tokens
                for key in actual:
                    if key.endswith("/tokens"):
                        actual[key] = Decimal(tokens)
                actual["model/usd"] = u.cost_usd
                f = start.quote.forecast
                self.errors.append((pid, u.cost_usd - f.cost_usd, tokens - f.total_tokens))
            else:
                for key in actual:
                    if key.endswith("/usd"):
                        actual[key] = event.service_cost_usd
            add(self.spent, actual)
        self.inflight.remove(pid)
        self.finishes[pid] = event
        if event.outcome and isinstance(event.outcome.result, Extraction):
            result = event.outcome.result
            for key, (_, q) in tuple(self.holds.items()):
                a = q.work
                if a.owner == w.owner and a.stage == "analyst" and a.index >= len(result.groups):
                    self._retire(key)
                    self.closed.add(key)

    def release(self, event: BudgetRelease) -> None:
        remaining = {key for key, (pid, _) in self.holds.items() if pid == event.plan_id}
        if event.reason != "capture_replaced" and (
            remaining != set(event.keys) or len(remaining) != len(event.keys)
        ):
            raise ValueError("release requires exactly the unused owned holds")
        plan = self.plans[event.plan_id]
        # Never strip the downstream protection of a live request. A cancellation
        # closes all unused work. Otherwise require the actual terminal receipt.
        receipts = []
        for q in plan.quotes:
            started = self.by_work.get(q.work.key)
            if q.work.stage == "search_agent" and q.work.number == 1:
                # A measured retry supersedes the first receipt for this plan.
                started = self.by_work.get(q.work.key.removesuffix("/1") + "/2", started)
            if started:
                finish = self.finishes.get(started.physical_id)
                if not finish or (
                    finish.state == "unknown"
                    and q.work.stage not in {"capture", "resolve"}
                    and not (
                        (q.work.stage == "page" or event.reason in {"unused_at_stop", "cancelled"})
                        and isolated_unknown(q.work, finish)
                    )
                ):
                    raise ValueError("cannot retire unresolved work")
                receipts.append((q.work.stage, finish))
        if event.reason == "capture_replaced":
            captures = [q.work for q in plan.quotes if q.work.stage == "capture"]
            capture_owned = (
                plan.priority == "capture"
                and len(captures) == 1
                and event.plan_id == uuid5(captures[0].owner, f"capture/{captures[0].index}")
            )
            round_owned = plan.priority in {"targeted", "broad"} and any(
                q.work.stage == "page" for q in plan.quotes
            )
            if (
                len(captures) != 1
                or event.keys != (captures[0].key,)
                or captures[0].key not in remaining
                or not (capture_owned or round_owned)
                or (capture_owned and len(remaining) < 2)
                or not any(
                    s.quote.work.stage == "resolve"
                    and s.quote.work.owner == captures[0].owner
                    and s.quote.work.index // 16 == captures[0].index
                    and (f := self.finishes.get(s.physical_id))
                    and f.state == "completed"
                    and f.capture
                    and fingerprint(f) == event.evidence_sha256
                    for s in self.starts.values()
                )
            ):
                raise ValueError("replacement requires an owned completed academic capture")
            self._retire(captures[0].key)
            return
        if event.reason == "capture_unavailable":
            captures = [q.work for q in plan.quotes if q.work.stage == "capture"]
            if (
                plan.priority != "capture"
                or len(captures) != 1
                or captures[0].key in self.by_work
                or fingerprint(plan) != event.evidence_sha256
                or any(
                    s.quote.work.stage == "resolve"
                    and s.quote.work.owner == captures[0].owner
                    and s.quote.work.index // 16 == captures[0].index
                    and (not (f := self.finishes.get(s.physical_id)) or f.capture)
                    for s in self.starts.values()
                )
            ):
                raise ValueError("unavailable capture has unsettled or usable work")
            for key in event.keys:
                self._retire(key)
            return
        if event.reason in {"no_passage", "duplicate_capture", "capture_conflict"}:
            pages = tuple(q.work for q in plan.quotes if q.work.stage == "page")
            captures = tuple(q.work for q in plan.quotes if q.work.stage == "capture")
            downstream = tuple(
                q.work for q in plan.quotes if q.work.stage in {"extractor", "analyst"}
            )
            source = downstream[0].owner if downstream else None
            expected = {f"{source}/extractor/0/1", f"{source}/analyst/0/1"}
            round_owned = (
                plan.priority in {"targeted", "broad"}
                and source == uuid5(event.plan_id, "source")
                and bool(pages)
                and len(captures) == 1
                and captures[0].owner == pages[0].owner
            )
            capture_owned = (
                plan.priority == "capture"
                and len(captures) == 1
                and event.plan_id == uuid5(captures[0].owner, f"capture/{captures[0].index}")
                and source != captures[0].owner
                and len(downstream) == 2
                and all(
                    w.owner == source and w.round_number == captures[0].round_number
                    for w in downstream
                )
            )
            capture_keys = {w.key for w in captures}
            capture_keys.update(w.key.removesuffix("/1") + "/2" for w in captures if w.number == 1)
            capture_keys.update(
                s.quote.work.key
                for s in self.starts.values()
                if s.quote.work.stage == "resolve"
                and any(
                    s.quote.work.owner == w.owner and s.quote.work.index // 16 == w.index
                    for w in captures
                )
            )
            if (
                not (round_owned or capture_owned)
                or remaining != expected
                or not any(
                    f.state == "completed"
                    and f.capture is not None
                    and f.capture.work_key in capture_keys
                    and fingerprint(f) == event.evidence_sha256
                    for key in capture_keys
                    if (start := self.by_work.get(key))
                    and (f := self.finishes.get(start.physical_id))
                )
            ):
                raise ValueError("no-passage release requires its owned completed capture")
        elif event.reason == "round_drained":
            if event.evidence_sha256 != fingerprint(plan) or not any(
                q.work.stage == "page" for q in plan.quotes
            ):
                raise ValueError("incorrect round hold")
        elif event.reason in {"cancelled", "unused_at_stop"}:
            if event.evidence_sha256 != fingerprint(plan):
                raise ValueError("wrong cancelled plan")
        else:
            if not any(
                fingerprint(f) == event.evidence_sha256
                and (
                    (
                        event.reason == "planned"
                        and stage == "search_agent"
                        and f.state == "completed"
                    )
                    or (event.reason == "empty_page" and stage == "page" and f.usable_results == 0)
                    or (
                        event.reason == "capture_failed"
                        and stage == "capture"
                        and f.state in {"failed", "unknown", "pre_dispatch_failure"}
                    )
                    or (
                        event.reason == "no_candidate"
                        and stage == "scout"
                        and f.usable_results == 0
                        and f.state == "completed"
                    )
                    or (
                        event.reason == "planning_failed"
                        and stage
                        in {
                            "research_director",
                            "search_agent",
                            "page",
                            "extractor",
                            "source_selection",
                        }
                        and f.state in {"failed", "invalid_output", "pre_dispatch_failure"}
                    )
                )
                for stage, f in receipts
            ):
                raise ValueError("release requires a verified terminal receipt")
        for key in remaining:
            self._retire(key)
            self.closed.add(key)
        if event.reason in {"no_passage", "capture_conflict"}:
            self.no_passage_releases.append(event)

    def snapshot(self) -> BudgetSnapshot:
        return BudgetSnapshot(
            balances=self.balances(),
            holds=tuple(
                p.model_copy(
                    update={"quotes": tuple(q for q in p.quotes if q.work.key in self.holds)}
                )
                for p in self.plans.values()
                if any(q.work.key in self.holds for q in p.quotes)
            ),
            starts=tuple(self.starts.values()),
            finishes=tuple(self.finishes.values()),
            no_passage_releases=tuple(self.no_passage_releases),
            unresolved=tuple(sorted(self.inflight | self.unknown)),
            unmeasured=tuple(sorted(self.unmeasured)),
            unusable_results=sum(x.unusable_results for x in self.finishes.values()),
            forecast_errors=tuple(self.errors),
        )
