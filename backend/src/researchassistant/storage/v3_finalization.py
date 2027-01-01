"""Reconstruct final-stage authority and results from the budget journal."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from pydantic import BaseModel

from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_synthesis import (
    CorrectionInput,
    Draft,
    ReviewInput,
    ReviewResponse,
    ReviewResult,
    SynthesisInput,
)
from researchassistant.contracts.v3_transition import FinalSettlement
from researchassistant.evidence.v3_synthesis import assess_review, check_correction, synthesis_input
from researchassistant.providers.llm import LLMStage
from researchassistant.providers.v3_budget import optional_followup
from researchassistant.providers.v3_final_binding import final_binding
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_projection import validated


def final_owner(run_id: UUID, stage: LLMStage, attempt: int) -> UUID:
    if stage not in {LLMStage.SYNTHESIZER, LLMStage.REVIEWER} or attempt not in {0, 1}:
        raise ValueError("invalid final stage")
    return uuid5(run_id, f"v3-final/{stage.value}/{attempt}")


def final_enabled(cp: Checkpoint) -> bool:
    return {"synthesizer", "reviewer"} <= {r.stage for r in cp.identity.settings.routes}


def final_input(cp: Checkpoint) -> SynthesisInput:
    view = validated(cp)
    return synthesis_input(cp, view, view.evidence_status)


@dataclass(frozen=True)
class FinalSpec:
    stage: LLMStage
    artifact: BaseModel
    output: type[BaseModel]

    @property
    def binding(self) -> str:
        return final_binding(self.stage, self.artifact, self.output.__name__)


def _saved(cp: Checkpoint, owner: UUID, spec: FinalSpec) -> BaseModel | None:
    finishes = {f.physical_id: f for f in cp.budget.finishes}
    value = None
    for start in cp.budget.starts:
        work = start.quote.work
        if work.owner != owner or work.stage != spec.stage.value:
            continue
        if work.prompt_sha256 != spec.binding:
            raise ValueError("final-stage evidence binding changed")
        finish = finishes.get(start.physical_id)
        if finish and finish.state == "completed" and finish.result_json:
            value = spec.output.model_validate_json(finish.result_json)
    return value


def _first(cp: Checkpoint, data: SynthesisInput) -> tuple[Draft | None, ReviewResult | None]:
    run_id = cp.identity.run_id
    draft = _saved(
        cp,
        final_owner(run_id, LLMStage.SYNTHESIZER, 0),
        FinalSpec(LLMStage.SYNTHESIZER, data, Draft),
    )
    if not isinstance(draft, Draft):
        return None, None
    inp = ReviewInput(
        evidence=data,
        draft=draft,
        draft_sha256=fingerprint(draft),
        statement_ids=draft.statement_ids,
    )
    response = _saved(
        cp,
        final_owner(run_id, LLMStage.REVIEWER, 0),
        FinalSpec(LLMStage.REVIEWER, inp, ReviewResponse),
    )
    return draft, assess_review(
        data, draft, response if isinstance(response, ReviewResponse) else None
    )


def final_spec(cp: Checkpoint, stage: LLMStage, owner: UUID) -> FinalSpec:
    """Only the settled frontier and a failed bound review authorize final work."""
    if not final_enabled(cp) or not any(isinstance(r, FinalSettlement) for r in cp.rounds):
        raise ValueError("final stages require a settled V3 frontier")
    data = final_input(cp)
    run_id = cp.identity.run_id
    if owner == final_owner(run_id, LLMStage.SYNTHESIZER, 0) and stage is LLMStage.SYNTHESIZER:
        return FinalSpec(stage, data, Draft)
    draft, review = _first(cp, data)
    if not draft or not review:
        raise ValueError("final stage requires a saved draft")
    if owner == final_owner(run_id, LLMStage.REVIEWER, 0) and stage is LLMStage.REVIEWER:
        return FinalSpec(
            stage,
            ReviewInput(
                evidence=data,
                draft=draft,
                draft_sha256=fingerprint(draft),
                statement_ids=draft.statement_ids,
            ),
            ReviewResponse,
        )
    if review.status != "failed":
        raise ValueError("correction requires a failed independent review")
    if owner == final_owner(run_id, LLMStage.SYNTHESIZER, 1) and stage is LLMStage.SYNTHESIZER:
        if not review.issues:
            raise ValueError("correction requires identified issues")
        return FinalSpec(
            stage, CorrectionInput(evidence=data, draft=draft, issues=review.issues), Draft
        )
    if owner == final_owner(run_id, LLMStage.REVIEWER, 1) and stage is LLMStage.REVIEWER:
        correction = final_spec(
            cp, LLMStage.SYNTHESIZER, final_owner(run_id, LLMStage.SYNTHESIZER, 1)
        )
        revised = _saved(cp, final_owner(run_id, LLMStage.SYNTHESIZER, 1), correction)
        if not isinstance(revised, Draft) or check_correction(data, draft, revised, review):
            raise ValueError("invalid corrected draft")
        return FinalSpec(
            stage,
            ReviewInput(
                evidence=data,
                draft=revised,
                draft_sha256=fingerprint(revised),
                statement_ids=revised.statement_ids,
            ),
            ReviewResponse,
        )
    raise ValueError("unowned final-stage request")


def final_result(cp: Checkpoint) -> tuple[Draft | None, ReviewResult | None]:
    """Return the last independently assessed draft, including a failed assessment."""
    data = final_input(cp)
    draft, review = _first(cp, data)
    if not draft or not review or review.status != "failed":
        return draft, review
    run_id = cp.identity.run_id
    spec = final_spec(cp, LLMStage.SYNTHESIZER, final_owner(run_id, LLMStage.SYNTHESIZER, 1))
    revised = _saved(cp, final_owner(run_id, LLMStage.SYNTHESIZER, 1), spec)
    if not isinstance(revised, Draft) or check_correction(data, draft, revised, review):
        return draft, review
    spec = final_spec(cp, LLMStage.REVIEWER, final_owner(run_id, LLMStage.REVIEWER, 1))
    response = _saved(cp, final_owner(run_id, LLMStage.REVIEWER, 1), spec)
    return revised, assess_review(
        data, revised, response if isinstance(response, ReviewResponse) else None
    )


def final_unresolved_allowed(cp: Checkpoint) -> bool:
    """Unknown final transport retains its full exposure and cannot be retried."""
    starts = {s.physical_id: s for s in cp.budget.starts}
    finishes = {f.physical_id: f for f in cp.budget.finishes}
    return all(
        pid in starts
        and pid in finishes
        and finishes[pid].state == "unknown"
        and (
            starts[pid].quote.work.stage in {"synthesizer", "reviewer", "capture", "resolve"}
            or optional_followup(starts[pid].quote.work)
        )
        for pid in cp.budget.unresolved
    )
