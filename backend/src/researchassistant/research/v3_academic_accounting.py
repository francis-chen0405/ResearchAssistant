"""Release the unused primary request after a journal-owned academic capture."""

from uuid import uuid5

from researchassistant.contracts.v3_capture import CaptureReceipt
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import BudgetRelease, Work
from researchassistant.storage import v3_transactions as journal


def release_replaced(budget: RunBudget, original: Work, receipt: CaptureReceipt) -> None:
    plan_id = uuid5(original.owner, f"capture/{original.index}")
    with budget._transaction() as (conn, replay):
        ledger = replay.budget
        if original.key not in ledger.holds:
            return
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
