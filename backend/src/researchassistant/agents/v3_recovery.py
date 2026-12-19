"""Run a frozen, journal-authorized alternative capture and bind fuller text."""

from researchassistant.agents.v3_capture import capture_source
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_recovery import RecoveryBinding, RecoveryPlan
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import Work
from researchassistant.storage import v3_transactions as journal


def recover_capture(
    budget: RunBudget,
    plan: RecoveryPlan,
    action: Action,
    work: Work,
    adapter: WigoloAcquisitionAdapter,
    request: ScrapeRequest,
) -> ServiceResult:
    inputs = adapter.capture_input(request, budget.run.raw_claim)
    if (
        plan.run != budget.run.ref
        or action.run != plan.run
        or action.kind != "recovery"
        or action.parent_id != plan.parent_id
        or action.action_id != work.owner
        or action.round_number != work.round_number
        or action.input_sha256 != fingerprint(inputs)
        or not any(x.request == inputs for x in plan.alternatives)
    ):
        raise ValueError("recovery request differs from frozen plan")
    journal.append(budget.path, budget.run, plan, budget.clock())
    journal.append(budget.path, budget.run, action, budget.clock())
    return capture_source(budget, work, adapter, request)


def bind_replacement(budget: RunBudget, binding: RecoveryBinding) -> None:
    """Commit the chosen fuller snapshot before creating its assignment."""
    journal.append(budget.path, budget.run, binding, budget.clock())
