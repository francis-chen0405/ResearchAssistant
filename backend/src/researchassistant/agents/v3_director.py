"""Event-driven, single-flight Director. All observations come from the shared journal."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from time import monotonic
from uuid import UUID, uuid5

from pydantic import BaseModel

from researchassistant.agents.v3_director_view import (
    assessed_sources,
    build_director_view,
)
from researchassistant.agents.v3_strategy_attempt import (
    StrategyFailure,
    strategy_attempt,
)
from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.v3_common import V3Model, digest, fingerprint
from researchassistant.contracts.v3_director import (
    Authorization,
    Briefing,
    DirectorDecision,
    Failure,
    Invalidation,
    Invocation,
    Opportunities,
    ReviewIntent,
    ReviewResult,
    Trigger,
)
from researchassistant.contracts.v3_evidence import Admission
from researchassistant.contracts.v3_priority import choose_action, rank_actions
from researchassistant.contracts.v3_transition import Stopping
from researchassistant.providers.llm import (
    GenerationSettings,
    LLMProvider,
    LLMRequest,
    LLMStage,
    V2CancellationRequested,
    load_prompt_file,
)
from researchassistant.providers.v3_admission import AdmissionDenied, RunBudget
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_transitions import remaining_gaps as open_gaps


def strategy_request(
    budget: RunBudget,
    owner: UUID,
    data: V3Model,
    output: type[BaseModel],
    stage: LLMStage,
    name: str,
) -> LLMRequest:
    prompt = load_prompt_file(prompt_resource(name), expected_stage=stage)
    return LLMRequest(
        run_id=budget.run.run_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=prompt.text + "\n" + data.model_dump_json(),
        input_artifact=data,
        input_artifact_ids=(owner,),
        requested_output_type=output,
        model_alias=budget.routing.preflight().for_stage(stage).logical_alias,
        generation=GenerationSettings(temperature=None),
    )


def material_key(cp: Checkpoint) -> str:
    return digest(
        "/".join(
            [i.finding_id for s in cp.settlements for i in s.items if isinstance(i, Admission)]
            + [fingerprint(c) for c in cp.changes]
        )
    )


def trigger(
    now: datetime,
    current: Opportunities,
    sources: tuple[UUID, ...],
    material: str,
    previous: ReviewIntent | None,
    invoked: datetime | None,
    valid: bool,
) -> Trigger | None:
    if (
        not current.started
        or not current.productive
        or not current.affordable
        or current.round_number >= 6
    ):
        return None
    changed = not previous or previous.material != material
    first_five = len(sources) >= 5 and (not previous or len(previous.sources) < 5)
    if previous and not changed and previous.opportunity == fingerprint(current) and not first_five:
        return None
    if current.ambiguous and not valid:
        return "ambiguity"
    if current.transition and not valid and current.round_number < 6:
        return "transition"
    if (
        current.promising < 3
        and not valid
        and (
            not previous
            or changed
            or previous.briefing.round_number != current.round_number
            or previous.briefing.reason != "depletion"
        )
    ):
        return "depletion"
    if invoked and (now - invoked).total_seconds() < 20:
        return None
    # An earlier depletion or ambiguity review must not hide the first
    # five-source milestone. Subsequent routine reviews use the eight-source
    # increment from the latest review.
    if first_five:
        return "five"
    if previous and changed and len(set(sources) - set(previous.sources)) >= 8:
        return "eight_material"
    return None


def rejection(
    cp: Checkpoint, current: Opportunities, authorization: Authorization
) -> Failure | None:
    # The frontier owner checks the complete path, including its own reservation.
    if not current.affordable:
        return "budget"
    decision = authorization.decision
    if (
        authorization.run != cp.identity.ref
        or current.round_number != authorization.origin_round
        or not current.productive
        or any(
            isinstance(e, Invalidation) and e.review_id == authorization.review_id
            for e in cp.reviews
        )
        or any(
            a.kind == "search" and a.round_number > authorization.origin_round
            for a in cp.history.actions
        )
        or any(
            p.gap_id not in set(open_gaps(cp)) - set(current.closed) for p in decision.priorities
        )
        or (decision.intent == "stop" and (current.leads or current.promising))
        or (decision.intent in {"broad", "targeted"} and current.round_number >= 6)
    ):
        return "stale"
    if authorization.priority and authorization.priority.selected.action.action_id not in {
        r.action.action_id for r in rank_actions(current.options)
    }:
        return "stale"
    permissions = cp.identity.settings.expansion_permissions
    if (decision.extension == "citation" and not permissions.citation_enabled) or (
        decision.extension == "trace" and not permissions.original_source_tracing_enabled
    ):
        return "stale"
    if decision.extension and not any(
        p.lead.key == decision.override_id
        and ("trace" if p.relation == "original" else "citation") == decision.extension
        and p.status in {"depth", "quota"}
        for p in cp.pursuits
    ):
        return "stale"
    return None


class Director:
    """One owner calls update on changes and scheduler wakes. No timer polling thread."""

    def __init__(
        self,
        budget: RunBudget,
        provider: LLMProvider,
        opportunities: Callable[[Checkpoint], Opportunities],
        *,
        timer: Callable[[], float] = monotonic,
    ) -> None:
        self.budget = budget
        self.provider = provider
        self.opportunities = opportunities
        self.timer = timer
        self.blocked_resource: str | None = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="director")
        self.running: Future[ReviewResult] | None = None
        self.pending = False

    def checkpoint(self) -> Checkpoint:
        return journal.read_checkpoint(self.budget.path, self.budget.run.run_id)

    def save(self, event: ReviewIntent | Invocation | ReviewResult | Invalidation) -> None:
        journal.append(self.budget.path, self.budget.run, event, self.budget.clock())

    def close(self) -> None:
        self.worker.shutdown(wait=True)
        if self.running:
            self.running.result()

    def current(self, cp: Checkpoint) -> Authorization | None:
        last = next(
            (r for r in reversed(cp.reviews) if isinstance(r, ReviewResult | ReviewIntent)),
            None,
        )
        if not isinstance(last, ReviewResult) or not last.authorization:
            return None
        auth = last.authorization
        if any(isinstance(i, Invalidation) and i.review_id == auth.review_id for i in cp.reviews):
            return None
        reason = rejection(cp, self.opportunities(cp), auth)
        if reason:
            if not any(
                a.kind == "search" and a.round_number > auth.origin_round
                for a in cp.history.actions
            ):
                self.save(Invalidation(review_id=auth.review_id, reason=reason))
            return None
        return auth

    def update(self) -> Future[ReviewResult] | None:
        self.budget.scheduler.check_cancelled()
        if self.running and not self.running.done():
            self.pending = True
            return self.running
        if self.running:
            self.running.result()
            self.running = None
        self.pending = False
        cp = self.checkpoint()
        current = self.opportunities(cp)
        intents = [e for e in cp.reviews if isinstance(e, ReviewIntent)]
        previous = intents[-1] if intents else None
        outcomes = [e for e in cp.reviews if isinstance(e, ReviewResult)]
        if previous and len(intents) > len(outcomes):
            intent = previous
        else:
            auth = self.current(cp)
            invoked = next((e.at for e in reversed(cp.reviews) if isinstance(e, Invocation)), None)
            sources = assessed_sources(cp)
            material = material_key(cp)
            reason = trigger(
                self.budget.clock(),
                current,
                sources,
                material,
                previous,
                invoked,
                auth is not None,
            )
            if not reason:
                return None
            review_id = uuid5(cp.identity.run_id, f"director-v1/{len(intents) + 1}")
            history = tuple(
                f"{o.authorization.decision.intent}: {o.authorization.decision.strategy}"
                if o.authorization
                else str(o.rejected)
                for o in reversed(outcomes)
            )
            closed = tuple(
                g.gap_id
                for g in cp.history.gaps
                if g.gap_id not in open_gaps(cp) or g.gap_id in current.closed
            )
            view = build_director_view(
                cp,
                closed_gap_ids=closed,
                leads=current.leads,
                prior_decisions=history,
                pending=current.pending,
                previous_sources=previous.sources if previous else (),
            )
            briefing = Briefing(
                view=view,
                gap_ids=tuple(g.gap_id for g in view.gaps),
                eligible_ids=tuple(r.action.action_id for r in rank_actions(current.options)[:16]),
                reason=reason,
                round_number=current.round_number,
            )
            request = self.request(review_id, briefing)
            work = self.budget.model_work(
                request, owner=review_id, round_number=current.round_number
            )
            if current.pending and any(
                amount > cp.budget.balance(key).remaining
                for key, amount in work.resources().items()
            ):
                # Retry on the next scheduler wake, without journaling an
                # unsuccessful review or occupying a model slot.
                return None
            intent = ReviewIntent(
                policy="researchassistant-director-v2",
                review_id=review_id,
                sequence=len(intents) + 1,
                queued_at=self.budget.clock(),
                briefing=briefing,
                sources=sources,
                material=material,
                opportunity=fingerprint(current),
                input_bound=work.bound.input_tokens,
            )
            self.save(intent)
        self.running = self.worker.submit(self._review, intent, self.timer())
        self.running.add_done_callback(lambda _: self.budget.scheduler.notify())
        return self.running

    def request(self, owner: UUID, data: Briefing, *, legacy: bool = False) -> LLMRequest:
        name = (
            "v3_director_v1.md"
            if legacy
            else "v3_director_v3.md"
            if any(p.name == "v3_director_v3.md" for p in self.budget.run.settings.prompts)
            else "v3_director_v2.md"
        )
        return strategy_request(
            self.budget,
            owner,
            data,
            DirectorDecision,
            LLMStage.GAP_ANALYSIS,
            name,
        )

    def _review(self, intent: ReviewIntent, start: float) -> ReviewResult:
        self.blocked_resource = None
        data = intent.briefing
        rid = intent.review_id

        def check() -> None:
            cp = self.checkpoint()
            current = self.opportunities(cp)
            if not current.affordable:
                raise UnaffordableReview(current.blocked_resource)
            if (
                any(isinstance(e, Stopping) for e in cp.rounds)
                or not current.productive
                or current.round_number != data.round_number
                or material_key(cp) != intent.material
                or not set(data.gap_ids) <= set(open_gaps(cp)) - set(current.closed)
            ):
                raise StaleReview
            if not any(isinstance(e, Invocation) and e.review_id == rid for e in cp.reviews):
                self.save(
                    Invocation(
                        review_id=rid,
                        at=self.budget.clock(),
                        queue_seconds=max(0.0, self.timer() - start),
                    )
                )

        auth = None
        reason: Failure | None = None
        frozen_pursuits = self.checkpoint().pursuits

        def validate(output: BaseModel) -> BaseModel:
            decision = DirectorDecision.model_validate(output)
            if any(p.gap_id not in data.gap_ids for p in decision.priorities) or (
                decision.override_id and decision.override_id not in data.eligible_ids
            ):
                raise ValueError("unsupplied objective or override")
            observations = {o.finding_id for o in data.view.observations}
            gaps = {g.gap_id: g for g in data.view.gaps}
            if any(
                j.gap_id not in gaps
                or j.component != gaps[j.gap_id].unsupported_component
                or not set(j.finding_ids) <= observations
                for j in decision.gap_judgments
            ):
                raise ValueError("unsupplied gap judgment or finding")
            if decision.extension and not decision.override_id:
                raise ValueError("extension requires an eligible action")
            extension_kind = next(
                (
                    "trace" if p.relation == "original" else "citation"
                    for p in frozen_pursuits
                    if p.lead.key == decision.override_id and p.status in {"depth", "quota"}
                ),
                None,
            )
            if decision.extension != extension_kind:
                raise ValueError("linked override requires the matching extension kind")
            return decision

        try:
            decision = DirectorDecision.model_validate(
                strategy_attempt(
                    self.budget,
                    self.request(
                        rid,
                        data,
                        legacy=intent.policy == "researchassistant-director-v1",
                    ),
                    self.provider,
                    owner=rid,
                    round_number=data.round_number,
                    pre_dispatch=check,
                    validate_output=validate,
                )
            )
            self.budget.scheduler.check_cancelled()
            cp = self.checkpoint()
            current = self.opportunities(cp)
            if decision.override_id and decision.override_id not in {
                r.action.action_id for r in rank_actions(current.options)
            }:
                raise StaleReview
            choice = choose_action(
                tuple(a for a in current.options if a.action_id in data.eligible_ids),
                override_id=decision.override_id,
                override_reason=decision.justification,
            )
            auth = Authorization(
                run=cp.identity.ref,
                review_id=rid,
                origin_round=data.round_number,
                decision=decision,
                priority=choice,
            )
            reason = rejection(cp, current, auth)
            if reason == "budget":
                self.blocked_resource = current.blocked_resource
        except V2CancellationRequested:
            reason = "cancelled"
        except UnaffordableReview as exc:
            self.blocked_resource = exc.resource
            reason = "budget"
        except StaleReview:
            reason = "stale"
        except StrategyFailure as exc:
            reason = exc.reason
            if isinstance(exc.__cause__, AdmissionDenied):
                self.blocked_resource = exc.__cause__.reason.resource
        result = ReviewResult(
            review_id=rid,
            authorization=None if reason else auth,
            rejected=reason,
            finished_at=self.budget.clock(),
            elapsed_seconds=max(0.0, self.timer() - start),
        )
        self.save(result)
        return result


class StaleReview(Exception):
    pass


class UnaffordableReview(Exception):
    def __init__(self, resource: str | None) -> None:
        self.resource = resource
        super().__init__(resource)
