"""Single-attempt capture inside the existing V3 service admission and replay owner."""

from decimal import Decimal
from uuid import uuid5

from researchassistant.contracts.research_discovery import ScoutBatch, ScoutDecision
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_capture import CaptureReceipt, MappedSnapshot, mapped_id
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.scraper import ScraperProviderError
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import ServiceBound, Work
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_transactions import read_checkpoint


def capture_source(
    budget: RunBudget, work: Work, adapter: WigoloAcquisitionAdapter, request: ScrapeRequest
) -> ServiceResult:
    """The dated snapshot and service charge commit atomically before downstream Probe."""
    run = budget.run
    inputs = adapter.capture_input(request, run.raw_claim)
    bound = work.bound
    if (
        work.stage != "capture"
        or not isinstance(bound, ServiceBound)
        or bound.request_sha256 != fingerprint(inputs)
        or bound.provider != inputs.provider
    ):
        raise ValueError("capture request differs from authorized input")
    state = read_checkpoint(budget.path, run.run_id)
    if state.identity != run:
        raise ValueError("changed capture run")
    if not any(
        a.action_id == work.owner and a.round_number == work.round_number
        for a in state.history.actions
    ):
        raise ValueError("capture lacks an authorized action in this round")
    linked = next(
        (p for p in state.pursuits if p.action and p.action.action_id == work.owner), None
    )
    if linked:
        if work.index or request.url != linked.target.location:
            raise ValueError("unowned linked capture")
        require_retrieve(state, linked.action)
    for start in state.budget.starts:
        if start.quote.work.key != work.key:
            continue
        if start.quote.work != work:
            raise ValueError("changed capture request")
        for finish in state.budget.finishes:
            if finish.physical_id == start.physical_id and finish.state in {"completed", "failed"}:
                if finish.state == "completed" and not finish.capture:
                    raise ValueError("missing mapped capture")
                return ServiceResult(
                    state=finish.state,
                    capture=finish.capture,
                    cost_usd=finish.service_cost_usd,
                    result_json=finish.result_json,
                )
        raise ValueError("unresolved capture transport")

    def send(_: ServiceBound) -> ServiceResult:
        # No measured fee is available here for a paid route. Keep its reservation.
        cost = Decimal(0) if not bound.max_cost_usd else None
        try:
            result = adapter.capture(inputs, check_cancelled=budget.scheduler.check_cancelled)
        except ScraperProviderError as exc:
            return ServiceResult(state="failed", cost_usd=cost, result_json=exc.code)
        now = budget.clock()
        attempt = uuid5(run.run_id, work.key)
        snapshot = MappedSnapshot(
            run_id=run.run_id,
            retrieval_attempt_id=attempt,
            snapshot_id=mapped_id(run.run_id, attempt, result.resolved_url, result.map_sha256),
            source_url=result.resolved_url,
            original_url=result.original_url,
            canonical_url=result.canonical_url,
            retrieved_at=now,
            created_at=now,
            normalized_text=result.text,
            snapshot_sha256=result.snapshot_sha256,
            word_count=result.word_count,
            truncated=result.truncated,
            acquisition_version=result.acquisition_version,
            provider_name=result.provider_name,
            provider_version=result.provider_version,
            media_type_provenance=result.media_type_provenance,
            mapping=result.mapping,
            rendered=result.rendered,
        )
        return ServiceResult(
            state="completed",
            cost_usd=cost,
            capture=CaptureReceipt(request=inputs, work_key=work.key, snapshot=snapshot),
        )

    return budget.dispatch_service(work, concrete=lambda: bound, send=send)


def require_retrieve(state: Checkpoint, action: Action) -> None:
    """No direct or alternate caller can bypass a linked work's Scout decision."""
    plan = next((p for p in state.linked if p.owner == action.action_id), None)
    if not plan or plan.batches != ((action.action_id,),):
        raise ValueError("missing linked Scout plan")
    starts = [
        s
        for s in state.budget.starts
        if s.quote.work.owner == action.action_id
        and s.quote.work.stage == "scout"
        and s.quote.work.index == 0
        and s.quote.work.bound.request_sha256 == plan.request_hashes[0]
    ]
    approved = False
    for start in starts:
        for finish in state.budget.finishes:
            if (
                finish.physical_id != start.physical_id
                or finish.state != "completed"
                or not finish.result_json
            ):
                continue
            result = ScoutBatch.model_validate_json(finish.result_json)
            approved = (
                result.run_id == state.identity.run_id
                and len(result.items) == 1
                and result.items[0].item_id == action.action_id
                and result.items[0].decision == ScoutDecision.RETRIEVE
            )
    if not approved:
        raise ValueError("linked capture requires a settled Scout retrieve decision")
