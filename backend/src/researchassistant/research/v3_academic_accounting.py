"""Release the unused primary request after a journal-owned academic capture."""

from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_capture import CaptureReceipt
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import BudgetRelease, ServiceBound, Work
from researchassistant.storage import v3_transactions as journal


def release_replaced(
    budget: RunBudget,
    original: Work,
    receipt: CaptureReceipt,
    adapter: WigoloAcquisitionAdapter,
    request: ScrapeRequest,
) -> None:
    from researchassistant.research.v3_capacity import round_capture_template

    with budget._transaction() as (conn, replay):
        ledger = replay.budget
        held = ledger.holds.get(original.key)
        if held is None:
            return
        plan_id, quote = held
        if quote.work != original:
            # A round reserves slot zero before discovery knows its URL. Only
            # that exact template may differ from the concrete request hash.
            plan = ledger.plans[plan_id]
            bound = original.bound
            template = adapter.capture_input(round_capture_template(), budget.run.raw_claim)
            expected = bound.model_copy(update={"request_sha256": fingerprint(template)})
            if (
                plan.priority not in {"targeted", "broad"}
                or not any(
                    q.work.stage == "page" and q.work.owner == original.owner for q in plan.quotes
                )
                or original.stage != "capture"
                or original.index != 0
                or original.number != 1
                or not isinstance(bound, ServiceBound)
                or bound.request_sha256
                != fingerprint(adapter.capture_input(request, budget.run.raw_claim))
                or quote.work != original.model_copy(update={"bound": expected})
            ):
                raise ValueError("academic replacement changed the owned capture")
        start = ledger.by_work.get(receipt.work_key)
        finish = ledger.finishes.get(start.physical_id) if start else None
        if not finish or finish.state != "completed" or finish.capture != receipt:
            raise ValueError("academic replacement lacks its completed receipt")
        journal.publish(
            conn,
            replay,
            BudgetRelease(
                run=budget.run.ref,
                plan_id=plan_id,
                keys=(original.key,),
                reason="capture_replaced",
                evidence_sha256=fingerprint(finish),
            ),
            budget.clock(),
        )
    budget.scheduler.notify()
