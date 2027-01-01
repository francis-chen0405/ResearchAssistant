"""Presentation rows derived from a validated, connection-free V3 snapshot."""

from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter

from researchassistant.contracts.v3_capture import (
    CaptureDiagnostic,
    CaptureFailure,
    UnusableCapture,
)
from researchassistant.contracts.v3_common import V3Model, digest, fingerprint
from researchassistant.contracts.v3_discovery import read_scout_batch
from researchassistant.contracts.v3_evidence import (
    Assessment,
    Candidate,
    Withheld,
    display_ratio,
)
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.contracts.v3_transition import ActionDone
from researchassistant.evidence.evidence_core import END_MARKER, START_MARKER, TRUNCATED_END_MARKER
from researchassistant.evidence.v3_quotes import Occurrences
from researchassistant.evidence.v3_ranking import VerifiedFinding
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_projection import Projection


class V3Quote(V3Model):
    role: str
    text: str
    location: str
    start: int
    end: int
    page: int | None
    section: str | None
    table_labels: tuple[tuple[int, int, str], ...]
    before: str = ""
    after: str = ""


class V3Finding(V3Model):
    finding_id: str
    source_id: UUID
    snapshot_id: UUID
    snapshot_sha256: str
    direction: str
    relationship: str
    score: str
    proposition: str
    placement: str | None = None
    limitations: tuple[str, ...]
    quotes: tuple[V3Quote, ...]


class V3AuditFinding(V3Model):
    """Inspection only. These candidates have not been admitted to the Ledger."""

    finding_id: str
    source_id: UUID
    snapshot_id: UUID
    snapshot_sha256: str
    proposition: str | None
    assessment: Assessment | None
    quotes: tuple[V3Quote, ...]


class V3Rank(V3Model):
    direction: str
    position: int | None
    score: str
    axes: tuple[str, ...]
    recommended: bool


class V3Original(V3Model):
    reporting_finding_id: str
    original_finding_id: str
    preferred_finding_id: str
    discrepancies: tuple[str, ...]
    incomplete: tuple[str, ...]


class V3Row(V3Model):
    section: Literal["analyzed", "promising", "trail"]
    work_id: str
    title: str | None = None
    publisher: str | None = None
    author: str | None = None
    access: str | None = None
    date: str | None = None
    url: str | None = None
    status: str
    audit_id: str | None = None
    reason: str | None = None
    partial: bool = False
    rankings: tuple[V3Rank, ...] = ()
    findings: tuple[V3Finding, ...] = ()
    warnings: tuple[str, ...] = ()
    originals: tuple[V3Original, ...] = ()
    audit_finding: V3AuditFinding | None = None


def _quote_rows(candidate: Candidate, snapshot_text: str | None = None) -> tuple[V3Quote, ...]:
    quotes: list[V3Quote] = []
    for q in candidate.quotes:
        loc = q.location
        if loc is None:
            if snapshot_text is None:
                raise ValueError("validated quote lacks location")
            continue
        # Audit excerpts are shown only when their offsets still match the frozen source.
        if snapshot_text is not None and (
            loc.start < 0
            or loc.end > len(snapshot_text)
            or snapshot_text[loc.start : loc.end] != loc.text
        ):
            continue
        label = ", ".join(
            x for x in (f"page {loc.page}" if loc.page else "", loc.section or "") if x
        )
        quotes.append(
            V3Quote(
                role=q.role,
                text=loc.text,
                location=", ".join(
                    filter(
                        None,
                        (
                            label,
                            *(
                                f"row {cell.value.row}, column {cell.value.column}: "
                                f"{cell.row_label.value} / "
                                + " / ".join(header.value for header in cell.headers)
                                for cell in loc.tables
                            ),
                            *(name for _, _, name in loc.table_labels),
                        ),
                    )
                ),
                start=loc.start,
                end=loc.end,
                page=loc.page,
                section=loc.section,
                table_labels=loc.table_labels,
                before="" if loc.before in {START_MARKER, "Block boundary"} else loc.before,
                after=""
                if loc.after in {END_MARKER, TRUNCATED_END_MARKER, "Block boundary"}
                else loc.after,
            )
        )
    return tuple(quotes)


def _safe_url(value: str) -> str | None:
    try:
        return Target(url=value).location
    except ValueError:
        return None


def unusable_captures(state: Checkpoint) -> tuple[UnusableCapture, ...]:
    """Read only typed, settled capture diagnostics from the journal."""
    capture_ids = {s.physical_id for s in state.budget.starts if s.quote.work.stage == "capture"}
    receipts = []
    for finish in state.budget.finishes:
        if (
            finish.physical_id not in capture_ids
            or finish.state != "failed"
            or not finish.result_json
        ):
            continue
        try:
            receipts.append(UnusableCapture.model_validate_json(finish.result_json))
        except ValueError:
            continue
    return tuple(receipts)


def capture_diagnostics(state: Checkpoint) -> dict[str, str]:
    successful = {
        url
        for f in state.budget.finishes
        if f.capture and (url := _safe_url(f.capture.request.url))
    }
    reasons: dict[str, str] = {}
    receipts = TypeAdapter(UnusableCapture | CaptureFailure | CaptureDiagnostic)
    captures = {
        s.physical_id: s.quote.work for s in state.budget.starts if s.quote.work.stage == "capture"
    }
    # A fallback's terminal receipt supersedes the initial access failure.
    for finish in sorted(
        state.budget.finishes,
        key=lambda f: captures[f.physical_id].number if f.physical_id in captures else 0,
    ):
        if finish.physical_id not in captures or finish.state != "failed" or not finish.result_json:
            continue
        try:
            receipt = receipts.validate_json(finish.result_json)
        except ValueError:
            continue
        url = _safe_url(receipt.request.url)
        if not url or url in successful:
            continue
        if isinstance(receipt, UnusableCapture):
            reasons[url] = receipt.code
        elif isinstance(receipt, CaptureDiagnostic):
            reasons[url] = receipt.reason
        else:
            reasons[url] = (
                "text_mapping_failed" if receipt.code == "extraction_failure" else "access_failed"
            )
    releases = {
        r.evidence_sha256: (
            r.reason
            if r.reason in {"duplicate_capture", "capture_conflict"}
            else r.detail or "no_useful_passage"
        )
        for r in state.budget.no_passage_releases
    }
    if releases:
        for finish in state.budget.finishes:
            if finish.capture and fingerprint(finish) in releases:
                if url := _safe_url(finish.capture.request.url):
                    reasons[url] = releases[fingerprint(finish)]
    return reasons


def screening(state: Checkpoint) -> dict[UUID, str]:
    """Join only completed Scout receipts to their frozen input and exact item set."""
    decisions: dict[UUID, str] = {}
    plans = {plan.owner: plan for plan in (*state.discovery, *state.linked)}
    finishes = {f.physical_id: f for f in state.budget.finishes}
    for start in state.budget.starts:
        work = start.quote.work
        if work.stage != "scout" or work.owner not in plans:
            continue
        plan = plans[work.owner]
        finish = finishes.get(start.physical_id)
        if not finish:
            continue
        expected = set(plan.batches[work.index])
        if finish.state != "completed" or not finish.result_json:
            decisions.update(dict.fromkeys(expected, "screening_failed"))
            continue
        batch = read_scout_batch(finish.result_json)
        if (
            batch.run_id != state.identity.run_id
            or {item.item_id for item in batch.items} != expected
        ):
            raise ValueError("Scout result does not match saved assignment")
        decisions.update((item.item_id, item.decision.value) for item in batch.items)
    return decisions


def rows(state: Checkpoint, view: Projection) -> tuple[V3Row, ...]:
    """Project admitted works and durable pursuit outcomes without performing reads."""
    assignments = {a.source.source_id: a for a in state.assignments}
    extractions = {e.source.source_id: e for e in state.extractions}
    by_work: dict[str, list[VerifiedFinding]] = {}
    for finding in view.evidence:
        by_work.setdefault(finding.source.work_id, []).append(finding)
    result: list[V3Row] = []
    for work in view.recommendations.combined:
        indexed = {(f.source.source_id, f.item.finding_id): f for f in by_work[work.work_id]}
        findings = [indexed[(f.source_id, f.finding_id)] for f in work.findings]
        if len(findings) != len(indexed):
            raise ValueError("ranked findings do not match validated evidence")
        source_ids = {
            a.source.source_id for a in state.assignments if a.source.work_id == work.work_id
        }
        assignment = assignments[findings[0].source.source_id]
        rendered: list[V3Finding] = []
        for f in findings:
            rendered.append(
                V3Finding(
                    finding_id=f.item.finding_id,
                    source_id=f.source.source_id,
                    snapshot_id=f.source.snapshot_id,
                    snapshot_sha256=f.source.snapshot_sha256,
                    direction=f.direction.value,
                    relationship=f.item.assessment.relationship,
                    score=display_ratio(f.hundredths, 100),
                    proposition=f.item.assessment.statement,
                    placement=f.item.placement,
                    limitations=f.item.assessment.limitations,
                    quotes=_quote_rows(f.candidate),
                )
            )
        pending = any(
            g.group_id in view.pending
            for sid in source_ids
            if sid in extractions
            for g in extractions[sid].groups
        )
        ranks = tuple(
            V3Rank(
                direction=r.direction.value,
                position=r.position,
                score=r.display,
                axes=r.axes.display if r.axes else (),
                recommended=r.recommended,
            )
            for r in view.rankings
            if r.source.work_id == work.work_id
        )
        originals = tuple(
            V3Original(
                reporting_finding_id=o.reporting.item.finding_id,
                original_finding_id=o.original.item.finding_id,
                preferred_finding_id=o.preferred.item.finding_id,
                discrepancies=o.discrepancies,
                incomplete=o.incomplete,
            )
            for o in view.originals
            if o.reporting.source.work_id == work.work_id
            or o.original.source.work_id == work.work_id
        )
        result.append(
            V3Row(
                section="analyzed",
                work_id=work.work_id,
                url=_safe_url(str(assignment.snapshot.source_url)),
                status="analysis_pending" if pending else "analyzed",
                partial=pending,
                rankings=ranks,
                findings=tuple(rendered),
                warnings=work.warnings,
                originals=originals,
            )
        )
    targets = [target for plan in state.discovery for _, target in plan.targets]
    targets.extend(p.target for p in state.pursuits)
    capture_reasons = capture_diagnostics(state)

    # Redirects retain their original discovery identity and bibliographic metadata.
    origins = {
        _safe_url(str(a.snapshot.source_url)): _safe_url(str(a.snapshot.original_url))
        for a in state.assignments
        if a.snapshot.original_url
    }
    captured = {_safe_url(f.capture.request.url) for f in state.budget.finishes if f.capture}

    def metadata(url: str | None) -> Target | None:
        return next((t for t in targets if url and t.location in (url, origins.get(url))), None)

    candidates = {
        fid: (extraction.source, candidate)
        for extraction in state.extractions
        for fid, candidate in zip(extraction.finding_ids, extraction.candidates, strict=True)
    }

    def audit_row(item: Withheld, work_id: str) -> V3Row:
        found = candidates.get(item.finding_id)
        source = found[0] if found else None
        assignment = assignments.get(source.source_id) if source else None
        url = _safe_url(str(assignment.snapshot.source_url)) if assignment else None
        target = metadata(url)
        audit = None
        if found and source and assignment and source.work_id == work_id:
            candidate = found[1]
            assessment = getattr(item, "assessment", None)
            try:
                Occurrences(assignment).verify(candidate)
                audit_quotes = _quote_rows(candidate, assignment.snapshot.normalized_text)
                if len(audit_quotes) != len(candidate.quotes):
                    audit_quotes = ()
            except ValueError:
                audit_quotes = ()
            audit = V3AuditFinding(
                finding_id=item.finding_id,
                source_id=source.source_id,
                snapshot_id=source.snapshot_id,
                snapshot_sha256=source.snapshot_sha256,
                proposition=None
                if assignment.admission_policy == "context_v2"
                else candidate.proposition,
                assessment=assessment
                if assignment.admission_policy != "context_v2"
                and assessment
                and assessment.finding_id == item.finding_id
                else None,
                quotes=audit_quotes,
            )
        return V3Row(
            section="trail",
            work_id=work_id,
            title=target.title if target else None,
            date=str(target.year) if target and target.year else None,
            url=url,
            status=item.state,
            audit_id=item.finding_id,
            reason=item.reason,
            audit_finding=audit,
        )

    for index, row in enumerate(result):
        target = metadata(row.url)
        if target:
            result[index] = row.model_copy(
                update={
                    "title": target.title,
                    "date": str(target.year) if target.year else None,
                }
            )
    seen = set(by_work)
    for a in state.assignments:
        wid = a.source.work_id
        if wid in seen:
            continue
        seen.add(wid)
        extraction = extractions.get(a.source.source_id)
        if extraction and (
            extraction.failure or not any(g.group_id in view.pending for g in extraction.groups)
        ):
            section, status = "trail", extraction.failure or "withheld"
        else:
            section, status = (
                "promising",
                "analysis_pending" if extraction else "extraction_pending",
            )
        url = _safe_url(str(a.snapshot.source_url))
        target = metadata(url)
        result.append(
            V3Row(
                section=section,
                work_id=wid,
                url=url,
                status=status,
                title=target.title if target else None,
                date=str(target.year) if target and target.year else None,
            )
        )
    decisions = screening(state)
    dispositions = {e.action_id: e.outcome for e in state.rounds if isinstance(e, ActionDone)}
    for pursuit in state.pursuits:
        action = pursuit.action
        outcome = dispositions.get(action.action_id) if action else None
        if pursuit.status == "accepted" and pursuit.work_id not in seen:
            seen.add(pursuit.work_id)
            decision = decisions.get(action.action_id) if action else None
            inactive = outcome or state.release or decision in {"skip", "screening_failed", "maybe"}
            status = outcome or decision or "screening_pending"
            if decision == "retrieve" and not inactive:
                status = (
                    "extraction_pending"
                    if pursuit.target.location in captured
                    else "capture_pending"
                )
            capture_reason = capture_reasons.get(pursuit.target.location)
            result.append(
                V3Row(
                    section="trail" if inactive or capture_reason else "promising",
                    work_id=pursuit.work_id,
                    title=pursuit.target.title,
                    url=pursuit.target.location,
                    status=status,
                    reason=capture_reason,
                )
            )
        elif pursuit.status != "accepted":
            result.append(
                V3Row(
                    section="trail",
                    work_id=pursuit.work_id,
                    title=pursuit.target.title,
                    url=pursuit.target.location,
                    status=pursuit.status,
                )
            )
    known_urls = {row.url for row in result if row.url} | set(origins.values())
    done = {event.action_id for event in state.rounds if isinstance(event, ActionDone)}
    for plan in state.discovery:
        target_by_id = dict(plan.targets)
        batched = {item for batch in plan.batches for item in batch}
        for rank in plan.ranks:
            target = target_by_id.get(rank.item_id)
            url = target.location if target else None
            if rank.work_key in seen or (url and url in known_urls):
                continue
            seen.add(rank.work_key)
            if url:
                known_urls.add(url)
            decision = decisions.get(rank.item_id)
            active = (
                rank.item_id in batched
                and plan.owner not in done
                and decision not in {"skip", "screening_failed", "maybe"}
            )
            status = decision or (
                "screening_unavailable" if rank.item_id in batched else "not_selected"
            )
            if active:
                status = "screening_pending"
                if decision == "retrieve":
                    status = "extraction_pending" if url and url in captured else "capture_pending"
            elif decision == "retrieve":
                status = dispositions.get(plan.owner, "not_selected")
            capture_reason = capture_reasons.get(url) if url else None
            result.append(
                V3Row(
                    section="promising" if active and not capture_reason else "trail",
                    work_id=rank.work_key,
                    title=target.title if target else None,
                    date=str(target.year) if target and target.year else None,
                    url=url,
                    status=status,
                    reason=capture_reason,
                )
            )
    for settlement in state.settlements:
        for item in settlement.items:
            if item.state != "admitted":
                result.append(audit_row(item, settlement.group.source.work_id))
    recorded = {
        item.finding_id
        for settlement in state.settlements
        for item in settlement.items
        if item.state != "admitted"
    }
    owners = {fid: e.source.work_id for e in state.extractions for fid in e.finding_ids}
    for item in view.withheld:
        if item.finding_id not in recorded and item.finding_id in owners:
            result.append(audit_row(item, owners[item.finding_id]))
    # Keep the immutable audit history, and surface only relevant verification failures
    # as one review lead per work. The review never carries the failed interpretation.
    review_reasons = {
        "unsafe_occurrence": "Quote mismatch",
        "projection_mismatch": "Quote mismatch",
        "invalid_range": "Quote mismatch",
        "outside_selection": "Quote mismatch",
        "unmapped_cell": "Figures differ",
        "invalid_output": "Context mismatch",
        "duplicate_id": "Context mismatch",
        "invalid_assessment": "Context mismatch",
        "missing_assessment": "Context mismatch",
        "binding_mismatch": "Quote mismatch",
        "unverified_attribution": "Attribution unclear",
        "unbound_attribution": "Attribution unclear",
        "numeric_mismatch": "Figures differ",
        "table_association": "Figures differ",
        "table_qualification": "Context mismatch",
        "period_mismatch": "Context mismatch",
        "scope_mismatch": "Context mismatch",
        "unsupported_causation": "Context mismatch",
        "unsupported_polarity": "Context mismatch",
        "projection_lost": "Context mismatch",
        "qualification_required": "Context mismatch",
        "missing_qualification": "Context mismatch",
    }
    # A failed primary range can disappear before a finding ID exists. Keep
    # only the source and the durable issue, never reconstruct a quotation.
    for extraction in state.extractions:
        assignment = assignments[extraction.source.source_id]
        issues = extraction.issues
        if extraction.failure and not issues:
            issues = next(
                (
                    o.issues
                    for o in reversed(state.outcomes)
                    if o.attempt.source == extraction.source and not o.attempt.group_id and o.issues
                ),
                (),
            )
        for issue in issues:
            if issue.reason not in review_reasons:
                continue
            if issue.reason == "invalid_range" and extraction.candidates:
                # A repaired child can retain the first attempt's diagnostic.
                prior = next(
                    (
                        o.partial
                        for o in state.outcomes
                        if o.attempt.source == extraction.source and o.partial
                    ),
                    None,
                )
                if (
                    prior
                    and len(extraction.candidates) > len(prior.candidates)
                    and issue in prior.issues
                ):
                    continue
            url = _safe_url(str(assignment.snapshot.source_url))
            target = metadata(url)
            result.append(
                V3Row(
                    section="trail",
                    work_id=extraction.source.work_id,
                    title=target.title if target else None,
                    url=url,
                    date=str(target.year) if target and target.year else None,
                    status="rejected",
                    reason=issue.reason,
                    audit_id=digest(f"{extraction.assignment_sha256}/{fingerprint(issue)}"),
                )
            )

    visible = {r.work_id: i for i, r in enumerate(result) if r.section != "trail"}
    reviewed: set[str] = set()
    for audit in tuple(result):
        label = review_reasons.get(audit.reason or "")
        if (
            audit.section != "trail"
            or not label
            or not audit.audit_id
            or not audit.url
            or audit.work_id in reviewed
        ):
            continue
        reviewed.add(audit.work_id)
        index = visible.get(audit.work_id)
        if index is not None and result[index].section == "analyzed":
            result[index] = result[index].model_copy(
                update={"audit_id": audit.audit_id, "reason": label}
            )
            continue
        safe = audit.audit_finding
        if safe:
            safe = safe.model_copy(update={"proposition": None, "assessment": None})
        review = audit.model_copy(
            update={
                "section": "promising",
                "reason": label,
                "audit_finding": safe,
                "status": result[index].status if index is not None else "review_needed",
                "partial": index is not None,
            }
        )
        if index is None:
            result.append(review)
        else:
            result[index] = review
    for outcome in state.outcomes:
        if outcome.state != "completed":
            result.append(
                V3Row(
                    section="trail",
                    work_id=outcome.attempt.source.work_id,
                    status=outcome.state,
                    audit_id=str(outcome.attempt.physical_id),
                )
            )
    sources = {
        (a.source.work_id, _safe_url(str(a.snapshot.source_url))): a for a in state.assignments
    }
    for index, row in enumerate(result):
        assignment = sources.get((row.work_id, row.url))
        if assignment:
            mapping = getattr(assignment.snapshot, "mapping", None)
            document = getattr(mapping, "document", None)
            target = metadata(row.url)
            result[index] = row.model_copy(
                update={
                    "author": getattr(mapping, "author", None)
                    or (target.first_author if target else None),
                    "access": document.access if document else None,
                }
            )
    order = {"analyzed": 0, "promising": 1, "trail": 2}
    return tuple(sorted(result, key=lambda row: order[row.section]))
