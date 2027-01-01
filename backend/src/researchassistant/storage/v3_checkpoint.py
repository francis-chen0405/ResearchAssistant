"""Pure journal replay shared by read snapshots and the serialized V3 writer."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Self, TypeAlias
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from researchassistant.contracts.v3_actions import (
    Action,
    ActionHistory,
    Assignment,
    Gap,
    MaterialChange,
)
from researchassistant.contracts.v3_capture import MappedSnapshot, UnusableCapture
from researchassistant.contracts.v3_common import V3Model, digest, fingerprint
from researchassistant.contracts.v3_director import (
    Invalidation,
    Invocation,
    ReviewIntent,
    ReviewResult,
)
from researchassistant.contracts.v3_discovery import (
    DiscoveryPlan,
    DiscoveryWindow,
    LinkedDiscoveryPlan,
    NormalizedPage,
    read_scout_batch,
)
from researchassistant.contracts.v3_evidence import (
    Admission,
    AnalysisGroup,
    Attempt,
    Extraction,
    FinalOrder,
    LiveRevision,
    Outcome,
    Settlement,
)
from researchassistant.contracts.v3_lookup import (
    CitationReceipt,
    CitationTransportFailure,
    LookupIntent,
    LookupSkip,
    ParsedLookup,
    Response,
)
from researchassistant.contracts.v3_pursuit import Pursuit, Target
from researchassistant.contracts.v3_recovery import RecoveryBinding, RecoveryPlan
from researchassistant.contracts.v3_run import V3Run
from researchassistant.contracts.v3_transition import (
    ActionDone,
    ExpansionGrant,
    FinalSettlement,
    OpenRound,
    RoundEvent,
    RoundSettled,
    SearchIntentRecord,
    Stopping,
)
from researchassistant.evidence.report_identity import same_captured_body
from researchassistant.evidence.v3_admission import FindingPolicy
from researchassistant.providers.v3_budget import (
    BudgetFinish,
    BudgetHold,
    BudgetLedger,
    BudgetRebind,
    BudgetRecord,
    BudgetRelease,
    BudgetSnapshot,
    BudgetStart,
    Plan,
    Work,
)
from researchassistant.providers.v3_citations import lookup_work, receipt
from researchassistant.storage.v3_lookups import validate_lookup
from researchassistant.storage.v3_pursuits import Visits


class GroupSchedule(V3Model):
    groups: tuple[AnalysisGroup, ...] = Field(min_length=1, max_length=2)
    work: tuple[Work, ...]
    attempts: tuple[Attempt, ...]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({a.physical_id for a in self.attempts}) != len(self.groups):
            raise ValueError("invalid scheduled attempt IDs")
        return self


ReviewEvent: TypeAlias = ReviewIntent | Invocation | ReviewResult | Invalidation
Event: TypeAlias = (
    RoundEvent
    | RecoveryPlan
    | RecoveryBinding
    | ReviewEvent
    | GroupSchedule
    | BudgetRecord
    | LookupIntent
    | LookupSkip
    | ParsedLookup
    | LinkedDiscoveryPlan
    | Pursuit
    | DiscoveryPlan
    | DiscoveryWindow
    | NormalizedPage
    | Gap
    | Action
    | MaterialChange
    | Assignment
    | Attempt
    | Outcome
    | Extraction
    | Settlement
    | FinalOrder
)
EVENT_TYPES = {
    t.__name__: t
    for t in (
        RecoveryPlan,
        RecoveryBinding,
        SearchIntentRecord,
        OpenRound,
        ActionDone,
        RoundSettled,
        Stopping,
        FinalSettlement,
        ExpansionGrant,
        ReviewIntent,
        Invocation,
        ReviewResult,
        Invalidation,
        GroupSchedule,
        BudgetHold,
        BudgetRebind,
        BudgetStart,
        BudgetFinish,
        BudgetRelease,
        LookupIntent,
        LookupSkip,
        ParsedLookup,
        LinkedDiscoveryPlan,
        Pursuit,
        DiscoveryPlan,
        DiscoveryWindow,
        NormalizedPage,
        Gap,
        Action,
        MaterialChange,
        Assignment,
        Attempt,
        Outcome,
        Extraction,
        Settlement,
        FinalOrder,
    )
}
Row: TypeAlias = tuple[str | int | None, ...]


def event_key(event: Event) -> str:
    match event:
        case RecoveryPlan():
            return f"recovery/{digest(event.work_id)}"
        case RecoveryBinding():
            return f"replacement/{event.replacement_snapshot_id}"
        case OpenRound():
            return f"round/{event.number}"
        case SearchIntentRecord():
            return f"search-intent/{event.review_id}"
        case ActionDone():
            return f"done/{event.action_id}"
        case RoundSettled():
            return f"settled/{event.progress.round_number}"
        case Stopping() | FinalSettlement() | ExpansionGrant():
            return type(event).__name__
        case ReviewIntent() | Invocation() | ReviewResult() | Invalidation():
            return f"director/{event.review_id}/{type(event).__name__}"
        case GroupSchedule():
            return f"analysis/{event.groups[0].source.source_id}"
        case BudgetHold():
            return f"budget/hold/{event.plan_id}"
        case BudgetRebind():
            return f"budget/rebind/{event.hold.plan_id}"
        case BudgetStart():
            return f"budget/start/{event.physical_id}"
        case BudgetFinish():
            return f"budget/finish/{event.physical_id}"
        case BudgetRelease():
            return f"budget/release/{fingerprint(event)}"
        case LookupIntent():
            return "lookup/" + str(event.owner)
        case LookupSkip():
            return "skip/" + fingerprint(event)
        case ParsedLookup():
            return "parsed/" + fingerprint(event.intent)
        case Pursuit():
            return "pursuit/" + event.lead.key + ("/grant" if event.grant else "")
        case LinkedDiscoveryPlan():
            return f"linked-discovery/{event.owner}"
        case NormalizedPage():
            return f"page/{event.owner}/{event.number}"
        case DiscoveryPlan():
            return f"discovery/{event.owner}"
        case DiscoveryWindow():
            return f"discovery-window/{event.round_number}/{event.direction.value}"
        case Gap():
            return f"gap/{event.gap_id}"
        case MaterialChange():
            return f"change/{fingerprint(event)}"
        case Action():
            return f"action/{event.action_id}"
        case Assignment():
            return f"assignment/{event.source.source_id}"
        case Attempt():
            return f"intent/{event.source.source_id}/{event.key}"
        case Outcome():
            return f"outcome/{event.attempt.physical_id}"
        case Extraction():
            return f"extract/{event.source.source_id}"
        case Settlement():
            return f"group/{event.group.group_id}"
        case FinalOrder():
            return "release"


class Checkpoint(V3Model):
    """An inspection value only. No connection or authority to dispatch is retained."""

    identity: V3Run
    budget: BudgetSnapshot
    live: LiveRevision
    recoveries: tuple[RecoveryPlan | RecoveryBinding, ...] = ()
    rounds: tuple[RoundEvent, ...] = ()
    reviews: tuple[ReviewEvent, ...] = ()
    history: ActionHistory
    changes: tuple[MaterialChange, ...]
    lookups: tuple[LookupIntent | LookupSkip | ParsedLookup, ...] = ()
    pursuits: tuple[Pursuit, ...] = ()
    linked: tuple[LinkedDiscoveryPlan, ...] = ()
    pages: tuple[NormalizedPage, ...] = Field(default=(), exclude_if=lambda v: not v)
    windows: tuple[DiscoveryWindow, ...] = Field(default=(), exclude_if=lambda v: not v)
    discovery: tuple[DiscoveryPlan, ...]
    assignments: tuple[Assignment, ...]
    extractions: tuple[Extraction, ...]
    schedules: tuple[GroupSchedule, ...] = ()
    settlements: tuple[Settlement, ...]
    attempts: tuple[Attempt, ...]
    outcomes: tuple[Outcome, ...]
    completed_sources: tuple[UUID, ...]
    release: FinalOrder | None

    @property
    def uncertain(self) -> tuple[Attempt, ...]:
        known = {o.attempt for o in self.outcomes if o.state != "unknown"}
        return tuple(a for a in self.attempts if a not in known)

    @property
    def unstarted_groups(self) -> tuple[AnalysisGroup, ...]:
        started = {a.group_id for a in self.attempts}
        return tuple(
            g
            for e in self.extractions
            for g in e.groups
            if g.group_id in self.live.analysis_pending and g.group_id not in started
        )


class Replay:
    """Mutable reconstruction owned exclusively by one worker gate or offline reader."""

    def __init__(self, identity: V3Run) -> None:
        self.identity = identity
        self.visits = Visits()
        self.ref = identity.ref
        self.budget = BudgetLedger(identity)
        self.owner = str(identity.run_id)
        self.history = ActionHistory(run=self.ref)
        self.revision = 0
        self.events: dict[str, Event] = {}
        self.captures: dict[UUID, tuple[UUID, MappedSnapshot]] = {}
        self.assigned: dict[UUID, Assignment] = {}
        self.extracted: dict[UUID, Extraction] = {}
        self.groups: dict[str, AnalysisGroup] = {}
        self.settled: dict[str, Settlement] = {}
        self.completed: list[UUID] = []
        self.intents: dict[UUID, Attempt] = {}
        self.outcomes: dict[UUID, Outcome] = {}
        self.release: FinalOrder | None = None
        self.rows: dict[str, list[Row]] = defaultdict(list)

    def checkpoint(self) -> Checkpoint:
        live = LiveRevision(
            run=self.ref,
            revision=self.revision,
            analysis_pending=tuple(k for k in self.groups if k not in self.settled),
            settled=tuple(self.settled),
        )
        return Checkpoint(
            identity=self.identity,
            live=live,
            budget=self.budget.snapshot(),
            history=self.history,
            recoveries=tuple(
                e for e in self.events.values() if isinstance(e, RecoveryPlan | RecoveryBinding)
            ),
            rounds=tuple(e for e in self.events.values() if isinstance(e, RoundEvent)),
            reviews=tuple(e for e in self.events.values() if isinstance(e, ReviewEvent)),
            changes=tuple(e for e in self.events.values() if isinstance(e, MaterialChange)),
            lookups=tuple(
                e
                for e in self.events.values()
                if isinstance(e, (LookupIntent, LookupSkip, ParsedLookup))
            ),
            pursuits=tuple(e for e in self.events.values() if isinstance(e, Pursuit)),
            linked=tuple(e for e in self.events.values() if isinstance(e, LinkedDiscoveryPlan)),
            pages=tuple(e for e in self.events.values() if isinstance(e, NormalizedPage)),
            windows=tuple(e for e in self.events.values() if isinstance(e, DiscoveryWindow)),
            discovery=tuple(e for e in self.events.values() if isinstance(e, DiscoveryPlan)),
            assignments=tuple(self.assigned.values()),
            extractions=tuple(self.extracted.values()),
            schedules=tuple(e for e in self.events.values() if isinstance(e, GroupSchedule)),
            settlements=tuple(self.settled.values()),
            attempts=tuple(self.intents.values()),
            outcomes=tuple(self.outcomes.values()),
            completed_sources=tuple(self.completed),
            release=self.release,
        )

    def apply(self, event: Event) -> None:
        key = event_key(event)
        if key in self.events or self.release:
            raise ValueError("duplicate key or journal closed by release")
        from researchassistant.storage.v3_transitions import validate_transition

        validate_transition(self, event)
        self.revision += 1
        self.events[key] = event
        if isinstance(
            event,
            (
                RecoveryPlan,
                RecoveryBinding,
                Action,
                BudgetStart,
                BudgetFinish,
                Assignment,
            ),
        ) and any(isinstance(e, RecoveryPlan) for e in self.events.values()):
            from researchassistant.storage.v3_recovery import validate_recovery

            validate_recovery(self, event)
        match event:
            case BudgetHold() | BudgetRebind() | BudgetStart() | BudgetFinish() | BudgetRelease():
                self._budget(event)
            case ReviewIntent():
                view = event.briefing.view
                previous = [e for e in self.events.values() if isinstance(e, ReviewIntent)]
                if (
                    view.run != self.ref
                    or view.exact_claim != self.identity.raw_claim
                    or view.enabled_lanes != self.identity.settings.directions.enabled_directions
                    or any(g not in self.history.gaps for g in view.gaps)
                    or event.briefing.gap_ids != tuple(g.gap_id for g in view.gaps)
                    or event.sequence != len(previous)
                    or any(
                        f"director/{e.review_id}/ReviewResult" not in self.events
                        for e in previous[:-1]
                    )
                ):
                    raise ValueError("invalid or concurrent Director intent")
            case Invocation() | ReviewResult() | Invalidation():
                prefix = f"director/{event.review_id}/"
                intent = self.events.get(prefix + "ReviewIntent")
                outcome = self.events.get(prefix + "ReviewResult")
                if (
                    not isinstance(intent, ReviewIntent)
                    or (isinstance(event, Invocation) and outcome)
                    or (
                        isinstance(event, Invalidation)
                        and (not isinstance(outcome, ReviewResult) or not outcome.authorization)
                    )
                ):
                    raise ValueError("unowned Director event")
                if isinstance(event, ReviewResult) and event.authorization:
                    auth = event.authorization
                    if (
                        auth.run != self.ref
                        or auth.origin_round != intent.briefing.round_number
                        or not self.events.get(prefix + "Invocation")
                        or any(
                            p.gap_id not in intent.briefing.gap_ids
                            for p in auth.decision.priorities
                        )
                        or not any(
                            start.quote.work.owner == event.review_id
                            and start.quote.work.stage == "research_director"
                            and (finish := self.budget.finishes.get(start.physical_id))
                            and finish.state == "completed"
                            and finish.result_json
                            and type(auth.decision).model_validate_json(finish.result_json)
                            == auth.decision
                            for start in self.budget.starts.values()
                        )
                    ):
                        raise ValueError("Director authorization differs from saved decision")
            case Gap() | Action():
                self.identity.settings.directions.require_permitted(event.direction)
                if event.run != self.ref:
                    raise ValueError("foreign action or gap")
                permissions = self.identity.settings.expansion_permissions
                if isinstance(event, Action) and (
                    (event.kind == "citation" and not permissions.citation_enabled)
                    or (event.kind == "trace" and not permissions.original_source_tracing_enabled)
                ):
                    raise ValueError("disabled expansion")
                self.history = ActionHistory(
                    run=self.ref,
                    gaps=self.history.gaps + ((event,) if isinstance(event, Gap) else ()),
                    actions=self.history.actions + ((event,) if isinstance(event, Action) else ()),
                )
            case LookupIntent() | LookupSkip() | ParsedLookup():
                validate_lookup(self, event)
            case Pursuit():
                validate_lookup(self, event)
                self.visits.apply(self, event)
            case LinkedDiscoveryPlan():
                if (
                    event.run != self.ref
                    or event.batches != ((event.owner,),)
                    or not any(
                        isinstance(e, Pursuit)
                        and e.action
                        and e.action.action_id == event.owner
                        and e.action.round_number == event.round_number
                        and e.action in self.history.actions
                        for e in self.events.values()
                    )
                ):
                    raise ValueError("unowned linked discovery")
                self._capacity(event.round_number)
            case NormalizedPage():
                self._normalized_page(event)
            case DiscoveryWindow():
                opened = next(
                    (
                        e
                        for e in self.events.values()
                        if isinstance(e, OpenRound) and e.number == event.round_number
                    ),
                    None,
                )
                planned = (
                    tuple(
                        s.action.action_id
                        for s in opened.searches
                        if s.action.direction == event.direction
                    )
                    if opened
                    else ()
                )
                included, late = set(event.included), set(event.late)
                pages = {
                    e.owner
                    for e in self.events.values()
                    if isinstance(e, NormalizedPage) and e.number == 1
                }
                if (
                    event.run != self.ref
                    or not planned
                    or included & late
                    or not included | late <= set(planned)
                    or not included <= pages
                    or event.included != tuple(k for k in planned if k in included)
                    or event.late != tuple(k for k in planned if k in late)
                    or any(f"done/{k}" in self.events for k in planned)
                ):
                    raise ValueError("invalid discovery collection window")
            case DiscoveryPlan():
                if (
                    event.run != self.ref
                    or not any(
                        a.action_id == event.owner and a.round_number == event.round_number
                        for a in self.history.actions
                    )
                    or not set(event.gap_ids) <= {g.gap_id for g in self.history.gaps}
                    or (
                        event.status
                        and event.status.resources
                        != fingerprint(self.identity.settings.local_retrieval)
                    )
                ):
                    raise ValueError("unowned discovery plan")
                enabled = {p.provider for p in self.identity.settings.providers if p.enabled}
                for rank in event.ranks:
                    self.identity.settings.directions.require_permitted(rank.lane_direction)
                    if rank.lane_provider.value not in enabled:
                        raise ValueError("disabled discovery provider")
                self._capacity(event.round_number)
                for item, target in event.targets:
                    if any(item in b for b in event.batches):
                        if self.visits.resolve(target):
                            raise ValueError("duplicate search and linked work")
                        self.visits.remember(target, target.aliases[0], 0)
            case MaterialChange():
                if (
                    event.run != self.ref
                    or event.revision != self.revision - 1
                    or not any(
                        item.finding_id == event.evidence_id
                        for settlement in self.settled.values()
                        for item in settlement.items
                        if isinstance(item, Admission)
                    )
                    or (event.gap_id and event.gap_id not in {g.gap_id for g in self.history.gaps})
                ):
                    raise ValueError("unowned or stale material change")
            case Assignment():
                event.check_origins(self.history)
                configured = self.identity.settings.admission_policy
                if event.admission_policy != configured and (
                    event.admission_policy or (configured == "context_v2" and event.retrieval)
                ):
                    raise ValueError("assignment uses an unconfigured admission policy")
                rebind = self.events.get(
                    f"budget/rebind/{uuid5(event.source.source_id, 'passages-v1')}"
                )
                if isinstance(rebind, BudgetRebind) and (
                    rebind.source != event.source or rebind.origin_id != event.origin_ids[0]
                ):
                    raise ValueError("assignment differs from rebound capture")
                # Prior contract-only runs had no local model identity or retrieval step.
                local = self.identity.settings.local_retrieval
                if (
                    local.embedding_model
                    and local.embedding_model.name == "BAAI/bge-small-en-v1.5"
                    and not event.retrieval
                ):
                    raise ValueError("retrieval requires an owned capture and frozen selection")
                if event.retrieval and event.retrieval.status.resources != fingerprint(
                    self.identity.settings.local_retrieval
                ):
                    raise ValueError("retrieval checkpoint uses different resources")
                saved = self.captures.get(event.snapshot.snapshot_id)
                if saved or isinstance(event.snapshot, MappedSnapshot):
                    if not saved or saved[0] not in event.origin_ids or saved[1] != event.snapshot:
                        raise ValueError("assignment differs from completed capture")
                if len(self.assigned) >= self.identity.settings.round_limits.survivors_per_run:
                    raise ValueError("survivor limit")
                source = event.source
                target = Target(url=str(event.snapshot.source_url))
                linked = next(
                    (
                        p
                        for p in self.events.values()
                        if isinstance(p, Pursuit)
                        and p.action
                        and p.action.action_id == event.origin_ids[0]
                    ),
                    None,
                )
                work = (
                    linked.work_id
                    if linked
                    else self.visits.resolve(target)
                    or self.visits.aliases.get(source.work_id, source.work_id)
                )
                previous = self.visits.aliases.get(source.work_id)
                if previous and previous != work:
                    # Search discoveries are provisional. A successful redirect can
                    # join two URL-only discoveries when neither has been assigned.
                    aliases = self.visits.aliases
                    assigned_works = {
                        aliases.get("source:" + str(a.source.source_id))
                        for a in self.assigned.values()
                    }
                    groups = {
                        alias for alias, owner in aliases.items() if owner in {previous, work}
                    }
                    if (
                        linked
                        or previous in assigned_works
                        or work in assigned_works
                        or any(not alias.startswith("url:") for alias in groups)
                        or any(previous in debit for debit in self.visits.debits)
                        or previous in self.visits.seeds
                        or previous in self.visits.extended
                    ):
                        raise ValueError("changed assigned work alias")
                    for alias in groups:
                        if aliases[alias] == previous:
                            aliases[alias] = work
                self.visits.remember(target, work, 0)
                if isinstance(event.snapshot, MappedSnapshot) and (
                    doc := event.snapshot.mapping.document
                ):
                    identifiers = Target(
                        doi=doc.doi,
                        pmid=doc.pmid,
                        pmcid=doc.pmcid,
                        openalex=doc.openalex,
                    )
                    if identifiers.aliases:
                        self.visits.remember(identifiers, work, 0)
                self.visits.aliases["source:" + str(source.source_id)] = work
                self.visits.aliases[source.work_id] = work
                self.assigned[source.source_id] = event
                self.rows["v3_assignments"].append(
                    (
                        self.owner,
                        str(source.source_id),
                        str(source.snapshot_id),
                        source.work_id,
                        source.snapshot_sha256,
                        fingerprint(event),
                        event.round_number,
                        self.revision,
                    )
                )
            case GroupSchedule():
                sid = event.groups[0].source.source_id
                extracted = self.extracted.get(sid)
                if not extracted or extracted.groups != event.groups:
                    raise ValueError("schedule does not match extraction")
                for i, (group, work, attempt) in enumerate(
                    zip(event.groups, event.work, event.attempts, strict=True)
                ):
                    self.budget.validate(work)
                    if (
                        work.owner != sid
                        or work.stage != "analyst"
                        or work.index != i
                        or work.size != len(group.members)
                        or attempt.source != group.source
                        or attempt.group_id != group.group_id
                        or attempt.number != 1
                        or attempt.input_sha256 != fingerprint(group)
                        or work.round_number != self.assigned[sid].round_number
                    ):
                        raise ValueError("foreign group schedule")
            case Attempt():
                if self.budget.starts or self.budget.plans:
                    raise ValueError("source intent requires budget admission")
                self._intent(event)
            case Outcome():
                attempt = event.attempt
                if attempt.physical_id in self.budget.starts:
                    raise ValueError("source outcome requires atomic budget settlement")
                if self.intents.get(attempt.physical_id) != attempt:
                    raise ValueError("outcome has no matching intent")
                self.outcomes[attempt.physical_id] = event
                if event.result:
                    self._publish(event.result)
            case Extraction() | Settlement():
                # No transport is needed to explain an unserved or failed item.
                if isinstance(event, Extraction):
                    if not event.failure and not any(
                        o.partial == event for o in self.outcomes.values() if o.partial is not None
                    ):
                        raise ValueError("extraction requires a completed attempt")
                elif any(isinstance(item, Admission) for item in event.items) and not any(
                    o.partial_settlement == event
                    for o in self.outcomes.values()
                    if o.partial_settlement is not None
                ):
                    raise ValueError("admission requires a completed attempt")
                source = event.source if isinstance(event, Extraction) else event.group.source
                group_id = None if isinstance(event, Extraction) else event.group.group_id
                for attempt in self.intents.values():
                    if attempt.source == source and attempt.group_id == group_id:
                        outcome = self.outcomes.get(attempt.physical_id)
                        if not outcome or outcome.state == "unknown":
                            raise ValueError(
                                "unresolved transport requires explicit reconciliation"
                            )
                self._publish(event)
            case FinalOrder():
                self._release(event)

    def _normalized_page(self, page: NormalizedPage) -> None:
        import json

        action = next((a for a in self.history.actions if a.action_id == page.owner), None)
        starts = sorted(
            (
                s
                for s in self.budget.starts.values()
                if s.quote.work.stage == "page"
                and s.quote.work.owner == page.owner
                and s.quote.work.index // 2 == page.number - 1
            ),
            key=lambda s: s.quote.work.index,
        )
        if not action or action.kind != "search" or page.run != self.ref or not starts:
            raise ValueError("unowned normalized page")
        bound = starts[0].quote.work.bound
        provider = bound.provider
        finishes = tuple(self.budget.finishes.get(s.physical_id) for s in starts)
        if (
            not any(
                s.name == f"discovery.{provider}.normalized_v1" and s.value is True
                for s in self.identity.settings.ranking
            )
            or len(starts) != (2 if provider == "pubmed" else 1)
            or any(f is None or f.state != "completed" for f in finishes)
            or tuple(fingerprint(f) for f in finishes) != page.finishes
            or len(page.results) > bound.depth
            or len(page.receipts) != int(provider != "arxiv")
        ):
            raise ValueError("normalized page differs from physical receipts")
        record = json.loads(finishes[-1].result_json)
        if record.get("version") == "v3-page-physical-v2":
            from researchassistant.providers.v3_page_bindings import (
                provider_descriptor,
                results_digest,
            )

            if record.get("results_sha256_v1") != results_digest(page.results, page.next_cursor):
                raise ValueError("normalized results differ from physical response")
            expected_excerpt = fingerprint(page.receipts[0]) if page.receipts else None
            if (
                "excerpts_sha256_v1" not in record
                or record["excerpts_sha256_v1"] != expected_excerpt
                or (page.provider_name, page.provider_version, page.adapter_version)
                != provider_descriptor(provider)
            ):
                raise ValueError("normalized metadata differs from physical response")
        for parsed in page.receipts:
            if (
                parsed.sha256,
                parsed.provider,
                parsed.lane,
                parsed.query,
                parsed.depth,
                parsed.status,
                parsed.parser_version,
            ) != (
                record["sha256"],
                provider,
                action.direction.value,
                record["query"],
                bound.depth,
                record["parser_status"],
                record["parser_version"],
            ):
                raise ValueError("normalized page parser receipt changed")

    def _capacity(self, number: int) -> None:
        limits = self.identity.settings.round_limits
        plans = [
            p for p in self.events.values() if isinstance(p, (DiscoveryPlan, LinkedDiscoveryPlan))
        ]
        current = [p for p in plans if p.round_number == number]

        def raw(p: DiscoveryPlan | LinkedDiscoveryPlan) -> int:
            return len(p.ranks) if isinstance(p, DiscoveryPlan) else 1

        if (
            sum(map(raw, plans)) > limits.raw_per_run
            or sum(map(raw, current)) > limits.raw_per_round
            or sum(len(b) for p in current for b in p.batches) > 60
        ):
            raise ValueError("discovery run or round limit")

    def _scout_capture_eligible(self, owner: UUID, index: int, item: UUID) -> bool:
        """Provisional source funding requires the matching completed Scout approval."""
        for start in self.budget.starts.values():
            work = start.quote.work
            if (work.owner, work.stage, work.index) != (owner, "scout", index):
                continue
            finish = self.budget.finishes.get(start.physical_id)
            if finish and finish.state == "completed" and finish.result_json:
                batch = read_scout_batch(finish.result_json)
                return any(d.item_id == item and d.decision.permits_capture for d in batch.items)
        return False

    def _budget(self, event: BudgetRecord) -> None:
        if self.intents.keys() - self.budget.starts.keys():
            raise ValueError("cannot mix unpriced source attempts and budgeted work")
        if isinstance(event, BudgetHold):
            Plan(priority=event.priority, steps=tuple(q.work for q in event.quotes))
        if isinstance(event, BudgetRelease) and event.reason in {
            "no_passage",
            "duplicate_capture",
            "capture_conflict",
        }:
            plan = self.budget.plans.get(event.plan_id)
            capture = next(
                (
                    f.capture
                    for f in self.budget.finishes.values()
                    if f.state == "completed"
                    and f.capture
                    and fingerprint(f) == event.evidence_sha256
                ),
                None,
            )
            if not plan or not capture or capture.snapshot.snapshot_id not in self.captures:
                raise ValueError("no-passage release lacks a registered capture")
            capture_work = next(
                (
                    q.work
                    for q in plan.quotes
                    if q.work.stage == "capture"
                    and (
                        capture.work_key
                        in {
                            q.work.key,
                            q.work.key.removesuffix("/1") + "/2",
                        }
                        or any(
                            s.quote.work.key == capture.work_key
                            and s.quote.work.stage == "resolve"
                            and s.quote.work.owner == q.work.owner
                            and s.quote.work.index // 16 == q.work.index
                            for s in self.budget.starts.values()
                        )
                    )
                ),
                None,
            )
            if not capture_work:
                raise ValueError("no-passage capture belongs to another plan")
            # A joint discovery plan belongs to its first search, while a
            # capture may belong to the search that actually found this item.
            # Retain the owner lookup for plans saved before query attribution.
            work_ids = {
                target.aliases[0]
                for discovery in self.events.values()
                if isinstance(discovery, DiscoveryPlan)
                for item, target in discovery.targets
                if target.aliases
                and any(item in batch for batch in discovery.batches)
                and (
                    discovery.owner == capture_work.owner
                    or any(
                        key == item and context.query_id == capture_work.owner
                        for key, context in discovery.query_context
                    )
                )
                and (
                    target.url == capture.request.url
                    or capture.snapshot.mapping.document
                    and target.url in capture.snapshot.mapping.document.urls
                )
            }
            work_ids.update(
                pursuit.work_id
                for pursuit in self.events.values()
                if isinstance(pursuit, Pursuit)
                and pursuit.action
                and pursuit.action.action_id == capture_work.owner
                and (
                    pursuit.target.location == capture.request.url
                    or capture.snapshot.mapping.document
                    and pursuit.target.location in capture.snapshot.mapping.document.urls
                )
            )
            sources = {
                q.work.owner for q in plan.quotes if q.work.stage in {"extractor", "analyst"}
            }
            expected = (
                {uuid5(self.identity.run_id, f"source/{work_id}") for work_id in work_ids}
                if plan.priority == "capture"
                else {uuid5(event.plan_id, "source")}
                if work_ids
                else set()
            )
            if len(work_ids) != 1 or len(sources) != 1 or sources != expected:
                raise ValueError("no-passage downstream source differs from captured target")
            if event.reason == "duplicate_capture":
                if not self.visits.capture_matches(capture.snapshot, self.assigned.values()):
                    raise ValueError("duplicate capture requires an assigned matching work")
            if event.reason == "capture_conflict":
                from researchassistant.evidence.v3_document import captured_target
                from researchassistant.storage.v3_pursuits import AliasConflict

                try:
                    self.visits.resolve(captured_target(capture.snapshot))
                    matches = self.visits.capture_matches(capture.snapshot, self.assigned.values())
                    if len(matches) > 1:
                        raise AliasConflict("multiple assigned sources")
                except AliasConflict:
                    pass
                else:
                    raise ValueError("capture conflict requires conflicting assigned identities")
        if isinstance(event, BudgetRebind):
            Plan(
                priority=event.hold.priority,
                steps=tuple(q.work for q in event.hold.quotes),
            )
            source = event.source
            opened = next(
                (
                    e
                    for e in self.events.values()
                    if isinstance(e, OpenRound) and e.plan_id == event.from_plan_id
                ),
                None,
            )
            original = self.budget.plans.get(event.from_plan_id)
            capture = next(
                (
                    f.capture
                    for f in self.budget.finishes.values()
                    if f.capture and f.capture.snapshot.snapshot_id == source.snapshot_id
                ),
                None,
            )
            discovery = self.events.get(f"discovery/{event.origin_id}")
            if (
                not opened
                or not original
                or not capture
                or self.captures.get(source.snapshot_id) != (event.origin_id, capture.snapshot)
                or source.snapshot_sha256 != capture.snapshot.snapshot_sha256
                or source.source_id in self.assigned
                or source.source_id != uuid5(self.identity.run_id, f"source/{source.work_id}")
                or not any(s.action.action_id == event.origin_id for s in opened.searches)
                or not any(
                    q.work.key == capture.work_key
                    and q.work.stage == "capture"
                    and q.work.owner == event.origin_id
                    for q in original.quotes
                )
                or not isinstance(discovery, DiscoveryPlan)
                or not any(
                    t.aliases
                    and t.aliases[0] == source.work_id
                    and t.url == capture.request.url
                    and any(
                        item in batch and self._scout_capture_eligible(event.origin_id, index, item)
                        for index, batch in enumerate(discovery.batches)
                    )
                    for item, t in discovery.targets
                )
            ):
                raise ValueError("provisional source rebind requires its owned captured target")
        if isinstance(event, BudgetStart):
            w = event.quote.work
            attempt = event.attempt
            if w.stage == "citation":
                intent = self.events.get("lookup/" + str(w.owner))
                if (
                    not isinstance(intent, LookupIntent)
                    or lookup_work(intent) != w
                    or "Stopping" in self.events
                ):
                    raise ValueError("citation transport lacks matching intent")
            if w.stage == "scout":
                plan = self.events.get(f"discovery/{w.owner}") or self.events.get(
                    f"linked-discovery/{w.owner}"
                )
                model = self.identity.settings.local_retrieval.embedding_model
                if model and model.name == "BAAI/bge-small-en-v1.5" and not plan:
                    raise ValueError("Scout must own a frozen discovery batch")
                if isinstance(plan, (DiscoveryPlan, LinkedDiscoveryPlan)) and (
                    w.round_number != plan.round_number
                    or w.index >= len(plan.batches)
                    or w.size != len(plan.batches[w.index])
                    or w.bound.request_sha256 != plan.request_hashes[w.index]
                ):
                    raise ValueError("Scout request changed after ranking")
            if (w.stage in {"extractor", "analyst"}) != (attempt is not None):
                raise ValueError("source dispatch needs its exact attempt")
            if attempt:
                assigned = self.assigned.get(w.owner)
                if (
                    not assigned
                    or assigned.round_number != w.round_number
                    or attempt.source.source_id != w.owner
                    or attempt.physical_id != event.physical_id
                    or attempt.number != w.number
                    or (attempt.group_id is not None) != (w.stage == "analyst")
                ):
                    raise ValueError("source reservation and attempt disagree")
                if (
                    not attempt.group_id
                    and assigned.retrieval
                    and w.bound.request_sha256 != assigned.retrieval.request_sha256
                ):
                    raise ValueError("dispatch differs from frozen retrieval request")
                if attempt.group_id:
                    schedule = self.events.get(f"analysis/{w.owner}")
                    if assigned.retrieval and (
                        not isinstance(schedule, GroupSchedule)
                        or w.index >= len(schedule.work)
                        or schedule.work[w.index] != w.model_copy(update={"number": 1})
                        or (
                            schedule.attempts[w.index] != attempt
                            if w.number == 1
                            else (
                                attempt.physical_id
                                != uuid5(attempt.source.source_id, f"{attempt.group_id}/2")
                                or schedule.attempts[w.index].model_copy(
                                    update={
                                        "number": 2,
                                        "physical_id": attempt.physical_id,
                                    }
                                )
                                != attempt
                            )
                        )
                    ):
                        raise ValueError("changed scheduled request")
                    extracted = self.extracted.get(w.owner)
                    if (
                        not extracted
                        or len(extracted.groups) <= w.index
                        or extracted.groups[w.index].group_id != attempt.group_id
                        or len(extracted.groups[w.index].members) != w.size
                    ):
                        raise ValueError("unowned analysis group")
                self._intent(attempt)
        if isinstance(event, BudgetFinish):
            start = self.budget.starts.get(event.physical_id)
            if not start or start.attempt != (event.outcome.attempt if event.outcome else None):
                raise ValueError("outcome does not own the reservation")
            if (
                start.quote.work.stage == "capture"
                and event.state == "failed"
                and event.result_json
            ):
                try:
                    unusable = UnusableCapture.model_validate_json(event.result_json)
                except ValueError:
                    unusable = None
                if unusable and (
                    start.quote.work.bound.request_sha256 != fingerprint(unusable.request)
                    or start.quote.work.bound.provider != unusable.request.provider
                ):
                    raise ValueError("foreign unusable capture diagnostic")
            if start.quote.work.stage == "citation" and event.state in (
                "completed",
                "failed",
            ):
                intent = self.events["lookup/" + str(start.quote.work.owner)]
                if not isinstance(intent, LookupIntent) or not event.result_json:
                    raise ValueError("citation response missing")
                transport_failure = '"v3-citation-transport-failure-1"' in event.result_json
                if transport_failure:
                    failure = CitationTransportFailure.model_validate_json(event.result_json)
                    bound = start.quote.work.bound
                    if (
                        bound.basis != "documented_free"
                        or bound.max_cost_usd != 0
                        or event.service_cost_usd != 0
                        or event.state != "failed"
                        or failure.request_sha256 != bound.request_sha256
                    ):
                        raise ValueError("invalid citation transport failure settlement")
                if (
                    not transport_failure
                    and any(
                        s.name == f"citation.{intent.lookup.provider}.normalized_v1"
                        and s.value is True
                        for s in self.identity.settings.ranking
                    )
                    and '"v3-citation-receipt-1"' not in event.result_json
                ):
                    raise ValueError("raw citation response is forbidden")
                if transport_failure:
                    response = None
                else:
                    response = (
                        CitationReceipt.model_validate_json(event.result_json)
                        if '"v3-citation-receipt-1"' in event.result_json
                        else Response.model_validate_json(event.result_json)
                    )
                if (
                    response is not None
                    and response.provider != "openalex"
                    and response.credits is not None
                ):
                    raise ValueError("foreign credit settlement")
                fee = (
                    Decimal("0.0001") * response.credits
                    if response is not None and response.credits is not None
                    else Decimal(0)
                    if response is None
                    else None
                    if response.provider == "openalex"
                    else Decimal(0)
                )
                if fee != event.service_cost_usd:
                    raise ValueError("citation price differs from receipt")
                record = receipt(intent, event.result_json)
                if (record.status in {"provider_failure", "rate_limited"}) != (
                    event.state == "failed"
                ):
                    raise ValueError("wrong citation settlement")
            if event.capture:
                w = start.quote.work
                saved = event.capture
                snapshot = saved.snapshot
                if (
                    w.stage not in {"capture", "resolve"}
                    or event.state != "completed"
                    or w.key != saved.work_key
                    or not any(
                        a.action_id == w.owner and a.round_number == w.round_number
                        for a in self.history.actions
                    )
                    or w.bound.request_sha256 != fingerprint(saved.request)
                    or w.bound.provider != saved.request.provider
                    or snapshot.run_id != self.identity.run_id
                    or snapshot.mapping.policy.claim_sha256 != self.ref.claim_sha256
                    or snapshot.mapping.policy.clue != self.identity.raw_claim[:512]
                ):
                    raise ValueError("foreign capture or changed capture inputs")
                self.captures[snapshot.snapshot_id] = (w.owner, snapshot)
            if event.outcome:
                if event.outcome.state != event.state:
                    raise ValueError("source outcome and budget settlement disagree")
                self.outcomes[event.physical_id] = event.outcome
                if event.outcome.result:
                    self._publish(event.outcome.result)
        self.budget.apply(event)

    def _intent(self, attempt: Attempt) -> None:
        key = attempt.source.source_id
        assignment = self.assigned.get(key)
        if not assignment or assignment.source != attempt.source or key in self.completed:
            raise ValueError("attempt lacks an open assignment")
        if attempt.physical_id in self.intents or any(
            o.state == "unknown" for o in self.outcomes.values()
        ):
            raise ValueError("repeated physical ID or unknown transport")
        prior = [a for a in self.intents.values() if a.source == attempt.source]
        if (
            len(prior) >= 3
            or len(self.intents) >= self.identity.settings.round_limits.physical_calls_per_run
        ):
            raise ValueError("attempt allowance exhausted")
        if attempt.group_id is None:
            if key in self.extracted or attempt.input_sha256 != fingerprint(assignment):
                raise ValueError("extraction assignment changed or completed")
            if prior:
                outcome = self.outcomes.get(prior[-1].physical_id)
                if not outcome or outcome.state != "invalid_output":
                    raise ValueError("cannot repeat unresolved or terminal extraction")
            if attempt.number != len(prior) + 1:
                raise ValueError("invalid extraction sequence")
        else:
            group = self.groups.get(attempt.group_id)
            group_prior = [a for a in prior if a.group_id == attempt.group_id]
            previous = self.outcomes.get(group_prior[-1].physical_id) if group_prior else None
            if (
                not group
                or group.source != attempt.source
                or (
                    attempt.number == 1
                    and bool(group_prior)
                    or attempt.number == 2
                    and (
                        len(group_prior) != 1
                        or not previous
                        or previous.state != "invalid_output"
                        or not previous.partial_settlement
                    )
                )
                or attempt.input_sha256 != fingerprint(group)
                or attempt.group_id in self.settled
            ):
                raise ValueError("wrong group, input or attempt")
        self.intents[attempt.physical_id] = attempt

    def _publish(self, result: Extraction | Settlement) -> None:
        source = result.source if isinstance(result, Extraction) else result.group.source
        sid = source.source_id
        assignment = self.assigned.get(sid)
        if not assignment or assignment.source != source or sid in self.completed:
            raise ValueError("foreign or completed source")
        if isinstance(result, Extraction):
            if sid in self.extracted:
                raise ValueError("extraction already settled")
            result.check_input(assignment)
            if result.mirror_of:
                retained = self.assigned.get(result.mirror_of)
                if (
                    not retained
                    or retained.direction != assignment.direction
                    or not same_captured_body(retained.snapshot, assignment.snapshot)
                ):
                    raise ValueError("unverified mirror")
            if assignment.retrieval and result.failure:
                self.budget.close_source_slots(sid, ("extractor", "analyst"))
            if assignment.retrieval and result.candidates:
                policy = FindingPolicy(assignment, result)
                for candidate in result.candidates:
                    policy.view.verify(candidate)
            self.extracted[sid] = result
            self.groups.update((g.group_id, g) for g in result.groups)
        else:
            if sid not in self.extracted or result.group.group_id in self.settled:
                raise ValueError("missing extraction or duplicate settlement")
            extracted = self.extracted[sid]
            gaps = {
                gap
                for a in self.history.actions
                if a.action_id in assignment.origin_ids
                for gap in a.proposal.gap_ids
            }
            result.check_input(extracted, gaps)
            if assignment.retrieval:
                policy = FindingPolicy(assignment, extracted)
                for item in result.items:
                    if isinstance(item, Admission) and policy.revalidate(item) != item:
                        raise ValueError("unsafe admission")
                self.budget.close_source_slots(
                    sid, ("analyst",), extracted.groups.index(result.group)
                )
            self.settled[result.group.group_id] = result
            spans = {s.sentence_id: s for s in assignment.selected}
            for item in result.items:
                admitted = isinstance(item, Admission)
                self.rows["v3_findings"].append(
                    (
                        self.owner,
                        str(sid),
                        str(source.snapshot_id),
                        result.group.group_id,
                        item.finding_id,
                        item.state,
                        str(item.ledger_id) if admitted else None,
                        fingerprint(item),
                        self.revision,
                    )
                )
                if admitted:
                    candidate = extracted.candidates[extracted.finding_ids.index(item.finding_id)]
                    for quote in candidate.quotes:
                        span = quote.location or spans[quote.sentence_id]
                        self.rows["v3_quotes"].append(
                            (
                                self.owner,
                                item.finding_id,
                                quote.role,
                                quote.sentence_id,
                                span.start,
                                span.end,
                                digest(span.text),
                            )
                        )
        if all(g.group_id in self.settled for g in self.extracted[sid].groups):
            self.completed.append(sid)
            self.rows["v3_completions"].append((self.owner, str(sid), self.revision))

    def _release(self, order: FinalOrder) -> None:
        from researchassistant.storage.v3_finalization import final_unresolved_allowed
        from researchassistant.storage.v3_projection import validated

        cp = self.checkpoint()
        checked = validated(cp)
        historical = (
            order.publication is not None
            and order.publication.policy == "researchassistant-v3-release-v1"
            and not any(r.stage == "reviewer" for r in self.identity.settings.routes)
        )
        if (
            order.run != self.ref
            or order.revision != self.revision - 1
            or self.budget.holds
            or (self.budget.unknown and not final_unresolved_allowed(cp))
            or self.budget.inflight
            or len(self.completed) != len(self.assigned)
            or self.intents.keys() != self.outcomes.keys()
            or any(o.state == "unknown" for o in self.outcomes.values())
        ):
            raise ValueError("foreign, stale or unfinished release")
        # Mapped V3 evidence must reproduce every contributor, position, score,
        # axis, warning and combined entry. Legacy contract-only runs predate ranking.
        if historical:
            self._legacy_ranks(order)
        elif (
            order.recommendations is not None
            or not self.assigned
            or any(a.retrieval for a in self.assigned.values())
        ):
            if (
                order.recommendations != checked.recommendations
                or order.rankings != checked.rankings
            ):
                raise ValueError("ranking mismatch or unadmitted evidence")
        else:
            self._legacy_ranks(order)
        self.release = order
        self.rows["v3_releases"].append(
            (self.owner, self.revision, fingerprint(order), order.release_sha256)
        )

    def _legacy_ranks(self, order: FinalOrder) -> None:
        admitted = {
            item.finding_id: (s.group.source, item.assessment.relationship)
            for s in self.settled.values()
            for item in s.items
            if isinstance(item, Admission)
        }
        for rank in order.rankings:
            self.identity.settings.directions.require_permitted(rank.direction)
            relationship = "supports" if rank.direction.value == "support" else "challenges"
            if any(admitted.get(fid) != (rank.source, relationship) for fid in rank.finding_ids):
                raise ValueError("rank references unadmitted or wrong-direction evidence")
