"""The common early/final V3 boundary. Only the locked run may freeze an assignment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid5

from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.discovery_v2 import V2PreviewResult
from researchassistant.contracts.v3_actions import Assignment, Passage, SourceRef
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.contracts.v3_passages import (
    NumberedInput,
    PassageQueries,
    PassageReceipt,
)
from researchassistant.contracts.v3_transition import OpenRound
from researchassistant.evidence.v3_passages import rank_passages
from researchassistant.providers.llm import (
    GenerationSettings,
    LLMRequest,
    LLMStage,
    load_prompt_file,
)
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    Estimates,
    RunBudget,
)
from researchassistant.providers.v3_budget import BudgetHold, BudgetRebind, Plan, Work
from researchassistant.providers.v3_forecast import RequestBound
from researchassistant.storage import v3_transactions as journal


class NoUsefulPassage(ValueError):
    """The captured source has no locally useful passage for extraction."""

    def __init__(self, detail: Literal["no_useful_passage", "no_complete_passage_fits"]) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class PassageTask:
    source: SourceRef
    origin_ids: tuple[UUID, ...]
    analyst: Work
    preview: V2PreviewResult | None = None
    terms: tuple[str, ...] = ()
    measurements: tuple[str, ...] = ()
    comparisons: tuple[str, ...] = ()
    input_limit: int = 32000


def extraction_request(
    budget: RunBudget,
    source: SourceRef,
    selected: tuple[Passage, ...],
    limit: int,
    *,
    snapshot: MappedSnapshot | None = None,
) -> LLMRequest:
    stage = LLMStage.EXTRACTOR
    names = {p.name for p in budget.run.settings.prompts}
    name = next(
        (n for n in ("v3_findings_v3.md", "v3_findings_v2.md") if n in names),
        "v3_findings_v1.md",
    )
    prompt = load_prompt_file(prompt_resource(name), expected_stage=stage)
    data = NumberedInput(
        exact_claim=budget.run.raw_claim,
        finding_limit=limit,
        untrusted_segments=tuple(
            f"[{s.sentence_id}] {s.text}"
            if (
                not i
                or selected[i - 1].sentence_id + 1 == s.sentence_id
                and selected[i - 1].page == s.page
                and selected[i - 1].section == s.section
                and (
                    snapshot is None
                    or selected[i - 1].start >= snapshot.mapping.region(s.start, s.end).start
                )
            )
            else f"[separate passage] [{s.sentence_id}] {s.text}"
            for i, s in enumerate(selected)
        ),
    )
    return LLMRequest(
        run_id=budget.run.run_id,
        source_id=source.source_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=prompt.text + "\n" + data.model_dump_json(),
        input_artifact=data,
        input_artifact_ids=(source.snapshot_id,),
        requested_output_type=FindingsResponse,
        model_alias=budget.routing.preflight().for_stage(stage).logical_alias,
        generation=GenerationSettings(temperature=None),
        source_token_cap=60000,
        source_physical_call_cap=3,
    )


def frozen_request(budget: RunBudget, assignment: Assignment) -> LLMRequest:
    """Repair uses exactly the same view and route. No retrieval on this path."""
    r = assignment.retrieval
    request = extraction_request(
        budget,
        assignment.source,
        assignment.selected,
        assignment.finding_limit,
        snapshot=assignment.snapshot
        if r and r.policy == "researchassistant-v3-passages-v2"
        else None,
    )
    work = budget.model_work(
        request, owner=assignment.source.source_id, round_number=assignment.round_number
    )
    if (
        not r
        or assignment.source.run != budget.run.ref
        or r.request_sha256 != work.bound.request_sha256
    ):
        raise IncompatibleRun("frozen extraction request differs")
    return request


def prepare_source(
    budget: RunBudget,
    source: SourceRef,
    origin_ids: tuple[UUID, ...],
    analyst: Work,
    *,
    preview: V2PreviewResult | None = None,
    terms: tuple[str, ...] = (),
    measurements: tuple[str, ...] = (),
    comparisons: tuple[str, ...] = (),
    query_ids: tuple[UUID, ...] = (),
    conceptual_query_ids: tuple[UUID, ...] = (),
    input_limit: int = 32000,
) -> Assignment:
    run = budget.run
    state = journal.read_checkpoint(budget.path, run.run_id)
    if state.identity != run or source.run != run.ref:
        raise IncompatibleRun("foreign passage run")
    prior = next((a for a in state.assignments if a.source.source_id == source.source_id), None)
    if prior:
        if prior.source != source or prior.origin_ids != origin_ids:
            raise IncompatibleRun("changed passage ownership")
        frozen_request(budget, prior)
        return prior
    snapshot = next(
        (
            f.capture.snapshot
            for f in state.budget.finishes
            if f.capture and f.capture.snapshot.snapshot_id == source.snapshot_id
        ),
        None,
    )
    actions = {a.action_id: a for a in state.history.actions}
    if (
        not snapshot
        or snapshot.snapshot_sha256 != source.snapshot_sha256
        or not origin_ids
        or not set(origin_ids) <= actions.keys()
    ):
        raise ValueError("selection requires owned mapped capture and origins")
    action = actions[origin_ids[0]]
    if (
        analyst.stage != "analyst"
        or analyst.owner != source.source_id
        or analyst.index != 0
        or analyst.round_number != action.round_number
        or not isinstance(analyst.bound, RequestBound)
    ):
        raise ValueError("selection needs the source's first Analyst template")
    relevance = None
    if preview:
        preview.require_snapshot(snapshot)
        p = preview.request
        if (
            p.run_id,
            p.exact_claim,
            p.source_id,
            p.snapshot_id,
            p.snapshot_hash,
            p.direction,
        ) != (
            run.run_id,
            run.raw_claim,
            source.source_id,
            source.snapshot_id,
            source.snapshot_sha256,
            action.direction,
        ):
            raise ValueError("foreign preview")
        if preview.outcome == "completed" and p.preview_identity == "source-claim-preview-v2":
            relevance = preview.relevance_score
    gaps = {g for key in origin_ids for g in actions[key].proposal.gap_ids}
    inputs = PassageQueries(
        query_ids=query_ids,
        conceptual_query_ids=conceptual_query_ids,
        terms=terms,
        measurements=measurements,
        comparisons=comparisons,
        gaps=tuple(g.unsupported_component for g in state.history.gaps if g.gap_id in gaps),
        preview=relevance,
    )
    ranking = rank_passages(snapshot, run.raw_claim, inputs, budget.retrieval)
    if not ranking.windows:
        raise NoUsefulPassage("no_useful_passage")
    limit = {"low": 3, "normal": 3, "high": 5, "exceptional": 8}[ranking.band]
    downstream = analyst.bound.input_tokens + analyst.bound.output_tokens
    choices = []
    for count in range(len(ranking.windows), 0, -1):
        windows = ranking.windows[:count]
        ids = sorted(i for w in windows for i in w.sentence_ids)
        selected = tuple(ranking.spans[i - 1] for i in ids)
        request = extraction_request(budget, source, selected, limit, snapshot=snapshot)
        if len(request.rendered_prompt.encode()) > min(input_limit, 32000):
            continue
        work = budget.model_work(request, owner=source.source_id, round_number=action.round_number)
        bound = work.bound
        if not isinstance(bound, RequestBound):
            raise ValueError("missing model bound")
        if bound.input_tokens > min(
            input_limit, 32000
        ) or bound.input_tokens + bound.output_tokens + downstream > min(
            60000, analyst.source_tokens
        ):
            continue
        choices.append((work, selected, windows))
    if not choices:
        raise NoUsefulPassage("no_complete_passage_fits")
    # Protect a new pair or convert against the existing queue's protection.
    # The choice and its funding survive a crash together.
    with budget._transaction() as (conn, replay):
        prior = replay.assigned.get(source.source_id)
        if prior:
            if prior.source != source or prior.origin_ids != origin_ids or not prior.retrieval:
                raise IncompatibleRun("concurrent source assignment changed")
            return prior
        estimates = Estimates(conn)
        ledger = replay.budget
        capture = next(
            (
                f.capture
                for f in ledger.finishes.values()
                if f.capture and f.capture.snapshot.snapshot_id == source.snapshot_id
            ),
            None,
        )
        opened = next(
            (
                e
                for e in replay.events.values()
                if isinstance(e, OpenRound) and e.number == action.round_number
            ),
            None,
        )
        rebind: tuple[str, str] | None = None
        if opened and capture and source.source_id == uuid5(run.run_id, f"source/{source.work_id}"):
            provisional = uuid5(opened.plan_id, "source")
            pair = (f"{provisional}/extractor/0/1", f"{provisional}/analyst/0/1")
            if (
                source.source_id != provisional
                and all(k in ledger.holds and ledger.holds[k][0] == opened.plan_id for k in pair)
                and any(q.work.key == capture.work_key for q in ledger.plans[opened.plan_id].quotes)
            ):
                rebind = pair
        for work, selected, windows in choices:
            plan = Plan(priority="extraction", steps=(work, analyst))
            for w in plan.steps:
                ledger.validate(w)
            held = work.key in ledger.holds
            if held:
                prior_analyst = ledger.holds.get(analyst.key)
                if (
                    prior_analyst is None
                    or prior_analyst[1].work.stage != analyst.stage
                    or prior_analyst[1].work.round_number != analyst.round_number
                    or prior_analyst[1].work.prompt_sha256 != analyst.prompt_sha256
                    or not isinstance(prior_analyst[1].work.bound, RequestBound)
                    or prior_analyst[1].work.bound.route != analyst.bound.route
                    or prior_analyst[1].work.bound.input_tokens < analyst.bound.input_tokens
                    or prior_analyst[1].work.bound.output_tokens < analyst.bound.output_tokens
                    or prior_analyst[1].work.bound.max_cost_usd < analyst.bound.max_cost_usd
                    or ledger.holds[work.key][1].work.prompt_sha256 != work.prompt_sha256
                ):
                    raise ValueError("source protection differs from frozen templates")
                quotes = (estimates.quote(work),)
            else:
                quotes = tuple(estimates.quote(w) for w in plan.steps)
            blocked = ledger.check(quotes, converting=work.key if held else rebind)
            if blocked:
                continue
            if not held:
                hold = BudgetHold(
                    run=run.ref,
                    plan_id=uuid5(source.source_id, "passages-v1"),
                    priority="extraction",
                    quotes=quotes,
                )
                journal.publish(
                    conn,
                    replay,
                    BudgetRebind(
                        run=run.ref,
                        from_plan_id=opened.plan_id,
                        source=source,
                        origin_id=action.action_id,
                        keys=rebind,
                        hold=hold,
                    )
                    if rebind and opened
                    else hold,
                    budget.clock(),
                )
            omissions = ranking.omissions
            if len(windows) < len(ranking.windows):
                omissions += ("whole_windows_trimmed_for_budget_or_context",)
            receipt = PassageReceipt(
                policy="researchassistant-v3-passages-v2",
                inputs=inputs,
                status=ranking.status,
                band=ranking.band,
                slots=ranking.slots,
                windows=windows,
                omissions=omissions,
                request_sha256=work.bound.request_sha256,
                input_tokens=work.bound.input_tokens,
                downstream_tokens=downstream,
            )
            assignment = Assignment(
                source=source,
                round_number=action.round_number,
                direction=action.direction,
                origin_ids=origin_ids,
                snapshot=snapshot,
                selected=selected,
                finding_limit=limit,
                retrieval=receipt,
                admission_policy=run.settings.admission_policy,
            )
            journal.publish(conn, replay, assignment, budget.clock())
            return assignment
        raise AdmissionDenied(blocked)
