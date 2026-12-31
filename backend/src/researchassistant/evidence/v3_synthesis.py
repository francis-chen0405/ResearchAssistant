"""Pure binding and validation of V3 synthesis and review."""

import re
from typing import TYPE_CHECKING

from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_synthesis import (
    BoundFinding,
    BoundPassage,
    CheckIssue,
    Draft,
    ReviewResponse,
    ReviewResult,
    SynthesisInput,
)
from researchassistant.evidence.v3_admission import (
    condition_in_statement,
    polarity_mismatch,
    reversed_causation,
    swapped_number_associations,
)
from researchassistant.evidence.v3_study_lineage import registered_study

if TYPE_CHECKING:
    from researchassistant.contracts.v3_evidence_status import EvidenceStatus
    from researchassistant.storage.v3_checkpoint import Checkpoint
    from researchassistant.storage.v3_projection import Projection


def synthesis_input(
    cp: "Checkpoint", view: "Projection", status: "EvidenceStatus"
) -> SynthesisInput:
    """Bind only revalidated admitted findings from the authoritative frozen view."""
    findings = []
    assignments = {a.source.source_id: a for a in cp.assignments}
    for row in view.evidence:
        if row.source.run != cp.identity.ref:
            raise ValueError("foreign evidence")
        a = row.item.assessment
        passages = []
        quotes = row.candidate.quotes
        if row.candidate.contextual_in_primary:
            quotes = (*quotes, row.candidate.contextual_in_primary)
        for q in quotes:
            loc = q.location
            if loc is None:
                raise ValueError("unmapped quotation")
            passages.append(
                BoundPassage(
                    text=loc.text,
                    role=q.role,
                    start=loc.start,
                    end=loc.end,
                    page=loc.page,
                    section=loc.section,
                    before=loc.before,
                    after=loc.after,
                )
            )
        snapshot = assignments[row.source.source_id].snapshot
        mapping = getattr(snapshot, "mapping", None)
        findings.append(
            BoundFinding(
                finding_id=row.item.finding_id,
                ledger_id=row.item.ledger_id,
                source_id=row.source.source_id,
                snapshot_id=row.source.snapshot_id,
                snapshot_sha256=row.source.snapshot_sha256,
                work_id=row.source.work_id,
                study_id=row.item.study_id
                or registered_study(
                    snapshot,
                    primary_outcome=bool(a.review and a.review.basis == "outcome"),
                ),
                source_url=snapshot.source_url,
                author=getattr(mapping, "author", None),
                published=getattr(mapping, "published", None),
                lineage_notes=tuple(
                    n.explanation for n in view.lineage if row.source.source_id in n.source_ids
                ),
                search_direction=row.direction,
                relationship=a.relationship,
                passages=tuple(passages),
                qualifiers=a.limitations,
                statement=a.statement,
                addressed_gap_ids=a.addressed_gap_ids,
            )
        )
    return SynthesisInput(
        version="v3-synthesis-input-v2"
        if cp.identity.settings.admission_policy == "context_v2"
        else "v3-synthesis-input-v1",
        run=cp.identity.ref,
        exact_claim=cp.identity.raw_claim,
        directions=status.requested_directions,
        evidence_status=status,
        findings=tuple(findings),
        scope=tuple(dict.fromkeys(g.component for g in status.gaps)),
    )


# Include units and signs in the literal token. Matching a bare integer cannot
# authorize a percentage, a different sign, or a different denominator.
_NUMBER = re.compile(
    r"(?<![\w.])[+−-]?\d+(?:[,.]\d+)*(?:\s*(?:%|percent\b|percentage points?\b|"
    r"million\b|billion\b|kg\b|km\b|mg\b|years?\b|days?\b|USD\b))?(?!\w)",
    re.I,
)


def _numbers(text: str) -> set[str]:
    return {
        " ".join(m.group().casefold().replace("−", "-").split()) for m in _NUMBER.finditer(text)
    }


def check_draft(data: SynthesisInput, draft: Draft) -> tuple[CheckIssue, ...]:
    """Check exact bindings and conservative literal facts. Semantics need review."""
    issues = []
    by_id = {f.finding_id: f for f in data.findings}
    conditions = {
        f.finding_id: p.text
        for f in data.findings
        for p in f.passages
        if data.version == "v3-synthesis-input-v2"
        and p.role == "contextual"
        and p.text in f.qualifiers
    }

    def check_facts(finding: BoundFinding, text: str, statement_id: str) -> None:
        if data.version != "v3-synthesis-input-v2":
            return
        for passage in finding.passages:
            if passage.role != "primary":
                continue
            if swapped_number_associations(passage.text, text):
                issues.append(CheckIssue(statement_id=statement_id, code="unsupported_number"))
            if polarity_mismatch(passage.text, text):
                issues.append(CheckIssue(statement_id=statement_id, code="unsupported_polarity"))
            if reversed_causation(passage.text, text):
                issues.append(CheckIssue(statement_id=statement_id, code="unsupported_causation"))

    seen = set()
    for s in draft.statements:

        def issue(code: str, statement_id: str = s.statement_id) -> None:
            issues.append(CheckIssue(statement_id=statement_id, code=code))

        f = by_id.get(s.finding_id)
        if f is None:
            issue("foreign_finding")
            continue
        if s.finding_id in seen:
            issue("duplicate_finding")
        seen.add(s.finding_id)
        check_facts(f, s.text, s.statement_id)
        if (s.ledger_id, s.source_id, s.relationship) != (
            f.ledger_id,
            f.source_id,
            f.relationship,
        ):
            issue("citation_or_relationship")
        if len(set(s.passage_indexes)) != len(s.passage_indexes) or any(
            i < 0 or i >= len(f.passages) for i in s.passage_indexes
        ):
            issue("foreign_passage")
            continue
        passages = tuple(f.passages[i].text for i in s.passage_indexes)
        if s.quote is not None and (not s.quote.strip() or not any(s.quote in p for p in passages)):
            issue("quote_not_verbatim")
        if s.qualifiers != f.qualifiers or (
            s.finding_id in conditions
            and not condition_in_statement(conditions[s.finding_id], s.text)
        ):
            issue("missing_or_changed_caveat")
        # Never join passages: a quotation or number cannot bridge an omission.
        available = set().union(*(_numbers(p) for p in passages))
        if not _numbers(s.text) <= available:
            issue("unsupported_number")
    interpretation = draft.interpretation
    if data.evidence_status.status in {"strong", "partial", "conflicting"} and not interpretation:
        issues.append(CheckIssue(code="missing_interpretation"))
    if interpretation:
        refs = interpretation.finding_ids
        if data.evidence_status.status == "insufficient":
            issues.append(
                CheckIssue(
                    statement_id=interpretation.statement_id,
                    code="insufficient_conclusion",
                )
            )
        if len(set(refs)) != len(refs) or not set(refs) <= set(by_id):
            issues.append(
                CheckIssue(
                    statement_id=interpretation.statement_id,
                    code="foreign_interpretation_citation",
                )
            )
        else:
            for fid in refs:
                check_facts(by_id[fid], interpretation.text, interpretation.statement_id)
            if any(
                fid in conditions
                and not condition_in_statement(conditions[fid], interpretation.text)
                for fid in refs
            ):
                issues.append(
                    CheckIssue(
                        statement_id=interpretation.statement_id,
                        code="missing_or_changed_caveat",
                    )
                )
            available = set().union(
                *(_numbers(p.text) for fid in refs for p in by_id[fid].passages)
            )
            if not _numbers(interpretation.text) <= available:
                issues.append(
                    CheckIssue(
                        statement_id=interpretation.statement_id,
                        code="unsupported_number",
                    )
                )
    if seen != set(by_id):
        issues.append(CheckIssue(code="missing_finding"))
    if len(set(draft.gap_ids)) != len(draft.gap_ids) or set(draft.gap_ids) != set(
        data.evidence_status.unresolved_gap_ids
    ):
        issues.append(CheckIssue(code="missing_or_foreign_gap"))
    return tuple(issues)


def assess_review(
    data: SynthesisInput, draft: Draft, response: ReviewResponse | None
) -> ReviewResult:
    """Fail closed on incomplete review or a review of a different draft."""
    sha = fingerprint(draft)
    issues = list(check_draft(data, draft))
    if response is None:
        return ReviewResult(draft_sha256=sha, status="unavailable", issues=tuple(issues))
    if response.draft_sha256 != sha:
        issues.append(CheckIssue(code="foreign_review"))
    expected = set(draft.statement_ids)
    ids = [r.statement_id for r in response.statements]
    if len(ids) != len(set(ids)) or set(ids) != expected:
        issues.append(CheckIssue(code="incomplete_review"))
    for r in response.statements:
        if r.statement_id in expected:
            issues.extend(
                CheckIssue(statement_id=r.statement_id, code="review_" + f) for f in r.failed
            )
    issues.extend(CheckIssue(code="review_" + f) for f in response.global_failures)
    return ReviewResult(
        draft_sha256=sha,
        status="failed" if issues else "passed",
        issues=tuple(issues),
        response=response,
    )


def check_correction(
    data: SynthesisInput, original: Draft, revised: Draft, result: ReviewResult
) -> tuple[CheckIssue, ...]:
    """Allow changes only to explicitly flagged statements or missing coverage."""
    issues = list(check_draft(data, revised))
    if (
        result.status != "failed"
        or result.draft_sha256 != fingerprint(original)
        or not result.issues
    ):
        issues.append(CheckIssue(code="unbound_correction"))
        return tuple(issues)
    flagged = {i.statement_id for i in result.issues if i.statement_id}
    global_codes = {i.code for i in result.issues if i.statement_id is None}
    old = {s.finding_id: s for s in original.statements}
    new = {s.finding_id: s for s in revised.statements}
    for fid, s in old.items():
        if s.statement_id not in flagged and new.get(fid) != s:
            issues.append(
                CheckIssue(statement_id=s.statement_id, code="changed_unflagged_statement")
            )
    if new.keys() - old.keys() and "missing_finding" not in global_codes:
        issues.append(CheckIssue(code="added_unflagged_statement"))
    if original.interpretation != revised.interpretation:
        if original.interpretation and original.interpretation.statement_id not in flagged:
            issues.append(CheckIssue(code="changed_unflagged_interpretation"))
        if not original.interpretation and "missing_interpretation" not in global_codes:
            issues.append(CheckIssue(code="added_unflagged_interpretation"))
    if original.gap_ids != revised.gap_ids and "missing_or_foreign_gap" not in global_codes:
        issues.append(CheckIssue(code="changed_unflagged_gaps"))
    return tuple(issues)
