"""Single-attempt capture inside the existing V3 service admission and replay owner."""

from collections.abc import Callable
from contextlib import nullcontext
from decimal import Decimal
from typing import Protocol
from uuid import uuid5

from researchassistant.contracts.scraping import MappedResponse, ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_capture import (
    FALLBACK_CODES,
    UNUSABLE_CAPTURE_CODES,
    CaptureDiagnostic,
    CaptureFailure,
    CaptureInput,
    CaptureReceipt,
    DocumentProvenance,
    MappedSnapshot,
    UnusableCapture,
    mapped_id,
)
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_discovery import read_scout_batch
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.evidence.v3_content import redirect_reason, unusable_reason
from researchassistant.providers.acquisition import (
    AcquisitionFailureCode,
    WigoloAcquisitionAdapter,
    structured_ncbi_only,
)
from researchassistant.providers.firecrawl import FirecrawlPreDispatchError
from researchassistant.providers.scraper import ScraperProviderError
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    RunBudget,
    ServiceResult,
)
from researchassistant.providers.v3_budget import (
    Plan,
    ServiceBound,
    Shortfall,
    Work,
    firecrawl_request_bound,
)
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_transactions import read_checkpoint


class CaptureAdapter(Protocol):
    def capture(
        self, request: CaptureInput, *, check_cancelled: Callable[[], None]
    ) -> MappedResponse: ...


def _publisher_load_error(text: str) -> bool:
    # Require a short, complete error screen, not a mention in article text.
    text = " ".join(text.casefold().replace("’", "'").split())
    return (
        len(text) <= 300
        and text.startswith("a required part of this site couldn't load.")
        and "browser" in text
        and "ad blocker" in text
        and text.endswith("different browser.")
    )


def capture_location(
    budget: RunBudget,
    work: Work,
    inputs: CaptureInput,
    adapter: CaptureAdapter,
    *,
    target: Target | None = None,
) -> ServiceResult:
    """Dispatch one explicitly authorized location through the capture journal."""
    state = read_checkpoint(budget.path, budget.run.run_id)
    if state.identity != budget.run or not any(
        a.action_id == work.owner and a.round_number == work.round_number
        for a in state.history.actions
    ):
        raise ValueError("capture lacks an authorized action in this round")
    linked = next(
        (p for p in state.pursuits if p.action and p.action.action_id == work.owner),
        None,
    )
    if linked:
        if (work.stage == "capture" and (work.index or inputs.url != linked.target.location)) or (
            work.stage == "resolve" and target != linked.target
        ):
            raise ValueError("unowned linked capture")
        require_capture_eligible(state, linked.action)
    return _dispatch_capture(budget, work, inputs, adapter, target=target)


def capture_source(
    budget: RunBudget,
    work: Work,
    adapter: WigoloAcquisitionAdapter,
    request: ScrapeRequest,
    *,
    fallback: V3FirecrawlAdapter | None = None,
    target: Target | None = None,
) -> ServiceResult:
    """The dated snapshot and service charge commit atomically before downstream Probe."""
    if fallback is not None and fallback.primary is not adapter:
        raise ValueError("fallback belongs to a different primary adapter")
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
        (p for p in state.pursuits if p.action and p.action.action_id == work.owner),
        None,
    )
    if linked:
        if work.index or request.url != linked.target.location:
            raise ValueError("unowned linked capture")
        require_capture_eligible(state, linked.action)
    result = _dispatch_capture(budget, work, inputs, adapter, target=target)
    if fallback is None or result.state != "failed" or not result.result_json:
        return result
    try:
        failure = CaptureFailure.model_validate_json(result.result_json)
    except ValueError:
        return result
    if failure.request != inputs:
        raise ValueError("fallback failure belongs to a different request")
    if target and failure.code in {
        "authentication_failure",
        "paywalled",
        "challenge_blocked",
        "unusable_browser_check",
        "unusable_login",
    }:
        # An access screen cannot authorize a paid rendering service.
        return result
    configured = next(
        (
            b
            for b in run.settings.budgets.acquisition_budgets
            if b.provider == fallback.config.provider_name
        ),
        None,
    )
    if not configured or not configured.max_requests or configured.max_cost_usd <= 0:
        return result
    alternate = failure.firecrawl_input()
    alternate_work = Work(
        owner=work.owner,
        round_number=work.round_number,
        index=work.index,
        number=2,
        stage="capture",
        bound=ServiceBound(
            provider=alternate.provider,
            request_sha256=fingerprint(alternate),
            max_cost_usd=firecrawl_request_bound(configured),
            basis="configured_upper_bound",
        ),
    )

    # choose() atomically checks both run limits and reuses this attempt's saved plan.
    try:
        decision = budget.choose(
            (Plan(priority="capture", steps=(alternate_work,)),),
            plan_id=uuid5(work.owner, f"firecrawl/{work.index}"),
        )
        if not decision.hold:
            return result
        return _dispatch_capture(budget, alternate_work, alternate, fallback, target=target)
    except AdmissionDenied as exc:
        if exc.reason.reason in {"unknown_outcome", "wait_for_settlement"}:
            raise
        return result


def _dispatch_capture(
    budget: RunBudget,
    work: Work,
    inputs: CaptureInput,
    adapter: CaptureAdapter,
    *,
    target: Target | None = None,
) -> ServiceResult:
    run = budget.run
    bound = work.bound
    if (
        work.stage not in {"capture", "resolve"}
        or not isinstance(bound, ServiceBound)
        or bound.request_sha256 != fingerprint(inputs)
        or bound.provider != inputs.provider
    ):
        raise ValueError("capture request differs from authorized input")
    state = read_checkpoint(budget.path, run.run_id)
    for start in state.budget.starts:
        if start.quote.work.key != work.key:
            continue
        if start.quote.work != work:
            raise ValueError("changed capture request")
        for finish in state.budget.finishes:
            if finish.physical_id == start.physical_id and finish.state == "unknown":
                raise _unknown_transport()
            if finish.physical_id == start.physical_id and finish.state in {
                "completed",
                "failed",
            }:
                if finish.state == "completed" and not finish.capture:
                    raise ValueError("missing mapped capture")
                if finish.capture and (
                    finish.capture.request != inputs
                    or finish.capture.work_key != work.key
                    or finish.capture.snapshot.run_id != run.run_id
                ):
                    raise ValueError("replayed capture belongs to a different request")
                if finish.capture and target and finish.capture.snapshot.mapping.document:
                    document = finish.capture.snapshot.mapping.document
                    if any(
                        getattr(target, name)
                        and getattr(document, name)
                        and getattr(target, name) != getattr(document, name)
                        for name in ("doi", "pmid", "pmcid", "openalex")
                    ):
                        raise ValueError("replayed capture belongs to a different work")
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
            with structured_ncbi_only() if target else nullcontext():
                result = adapter.capture(inputs, check_cancelled=budget.scheduler.check_cancelled)
        except FirecrawlPreDispatchError as exc:
            # The independently verified source failed before any paid request.
            return ServiceResult(state="failed", cost_usd=Decimal(0), result_json=exc.code)
        except ScraperProviderError as exc:
            if exc.code == "cancelled_before_dispatch":
                return ServiceResult(state="pre_dispatch_failure", cost_usd=Decimal(0))
            if (
                isinstance(adapter, V3FirecrawlAdapter)
                or bound.max_cost_usd
                or (work.stage == "resolve" and bound.provider == "ncbi")
            ) and exc.code in {
                AcquisitionFailureCode.TIMEOUT,
                AcquisitionFailureCode.CONNECTION,
            }:
                # The provider may have accepted and billed the request before
                # the response was lost. Retain the full reservation.
                return ServiceResult(state="unknown", cost_usd=None, result_json=exc.code)
            if exc.code in UNUSABLE_CAPTURE_CODES:
                return ServiceResult(
                    state="failed",
                    cost_usd=cost,
                    result_json=UnusableCapture(request=inputs, code=exc.code).model_dump_json(),
                )
            detail = exc.code
            if work.number == 1 and exc.code in FALLBACK_CODES:
                detail = CaptureFailure(request=inputs, code=exc.code).model_dump_json()
            elif exc.code in {
                "inaccessible",
                "connection_failure",
                "timeout",
                "rate_limit",
                "transient_outage",
                "authentication_failure",
                "paywalled",
                "challenge_blocked",
                "extraction_failure",
                "unsupported_content",
            }:
                mapping_failed = exc.code == "extraction_failure" or (
                    exc.code == "unsupported_content" and exc.verified_preflight is not None
                )
                detail = CaptureDiagnostic(
                    request=inputs,
                    reason="text_mapping_failed" if mapping_failed else "access_failed",
                    provider_code=exc.code,
                ).model_dump_json()
            return ServiceResult(state="failed", cost_usd=cost, result_json=detail)
        if bound.provider == "openalex_content":
            # A completed content download has the documented fixed unit price.
            cost = bound.max_cost_usd
        if _publisher_load_error(result.text):
            detail = (
                CaptureFailure(request=inputs, code="extraction_failure").model_dump_json()
                if work.number == 1
                else CaptureDiagnostic(
                    request=inputs,
                    reason="text_mapping_failed",
                    provider_code="extraction_failure",
                ).model_dump_json()
            )
            return ServiceResult(state="failed", cost_usd=cost, result_json=detail)
        unusable = redirect_reason(result.original_url, result.resolved_url) or unusable_reason(
            result.text, result.mapping
        )
        if target:
            from researchassistant.evidence.v3_work_identity import (
                capture_identity_conflict,
            )

            conflict = capture_identity_conflict(
                target,
                requested_url=inputs.url,
                resolved_url=result.resolved_url,
                text=result.text,
            )
            if conflict:
                return ServiceResult(state="failed", cost_usd=cost, result_json=conflict)
            if result.mapping.document is None:
                from researchassistant.evidence.v3_document import document_access

                document = DocumentProvenance(
                    doi=target.doi,
                    pmid=target.pmid,
                    pmcid=target.pmcid,
                    openalex=target.openalex,
                    urls=tuple(
                        dict.fromkeys(
                            u
                            for u in (
                                target.url,
                                *target.alternate_urls,
                                result.resolved_url,
                            )
                            if u
                        )
                    )[:100],
                    origins=target.origins,
                    access=document_access(result),
                    route=inputs.provider,
                )
                mapping = result.mapping.model_copy(update={"document": document})
                result = result.model_copy(
                    update={"mapping": mapping, "map_sha256": fingerprint(mapping)}
                )
        if unusable:
            # Preserve the charge even when the response is only a shell.
            # Only explicitly eligible browser/login codes permit an alternate.
            return ServiceResult(
                state="failed",
                cost_usd=cost,
                result_json=UnusableCapture(request=inputs, code=unusable).model_dump_json(),
            )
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

    result = budget.dispatch_service(work, concrete=lambda: bound, send=send)
    if result.state == "unknown":
        raise _unknown_transport()
    return result


def _unknown_transport() -> AdmissionDenied:
    return AdmissionDenied(
        Shortfall(
            reason="unknown_outcome",
            resource="transport",
            required=Decimal(1),
            available=Decimal(0),
            held=Decimal(0),
            committed=Decimal(1),
        )
    )


def require_capture_eligible(state: Checkpoint, action: Action) -> None:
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
            result = read_scout_batch(finish.result_json)
            approved = (
                result.run_id == state.identity.run_id
                and len(result.items) == 1
                and result.items[0].item_id == action.action_id
                and result.items[0].decision.permits_capture
            )
    if not approved:
        raise ValueError("linked capture requires a settled Scout capture-eligible decision")
