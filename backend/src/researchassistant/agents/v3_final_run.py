"""Execute bounded final calls through the existing budget and replay owner."""

from collections.abc import Callable
from uuid import UUID

from researchassistant.agents.v3_director import strategy_request
from researchassistant.agents.v3_strategy_attempt import StrategyFailure, strategy_attempt
from researchassistant.providers.llm import LLMProvider, LLMStage
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_finalization import (
    final_enabled,
    final_input,
    final_owner,
    final_result,
    final_spec,
)


def run_final_stages(
    budget: RunBudget, provider: LLMProvider, checkpoint: Callable[[], Checkpoint]
) -> None:
    cp = checkpoint()
    if not final_enabled(cp) or not final_input(cp).findings:
        return
    round_number = max((getattr(r, "number", 0) for r in cp.rounds), default=1) or 1

    def run(stage: LLMStage, attempt: int) -> bool:
        owner: UUID = final_owner(cp.identity.run_id, stage, attempt)
        spec = final_spec(checkpoint(), stage, owner)
        name = "v3_synthesis_v1.md" if stage is LLMStage.SYNTHESIZER else "v3_review_v1.md"
        request = strategy_request(budget, owner, spec.artifact, spec.output, stage, name)

        def check() -> None:
            budget.scheduler.check_cancelled()
            if final_spec(checkpoint(), stage, owner).binding != spec.binding:
                raise ValueError("final evidence changed before dispatch")

        try:
            strategy_attempt(
                budget,
                request,
                provider,
                owner=owner,
                round_number=round_number,
                pre_dispatch=check,
            )
        except StrategyFailure:
            # Unknown transport retains its reservation. No subsequent call is authorized.
            return False
        return True

    if not run(LLMStage.SYNTHESIZER, 0) or not run(LLMStage.REVIEWER, 0):
        return
    _, review = final_result(checkpoint())
    if review and review.status == "failed" and review.issues:
        if run(LLMStage.SYNTHESIZER, 1):
            try:
                final_spec(
                    checkpoint(),
                    LLMStage.REVIEWER,
                    final_owner(cp.identity.run_id, LLMStage.REVIEWER, 1),
                )
            except ValueError:
                return
            run(LLMStage.REVIEWER, 1)
