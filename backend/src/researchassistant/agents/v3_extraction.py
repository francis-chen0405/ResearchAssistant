"""One frozen selection, one measured repair at most, independent child dispositions."""

import json
from uuid import uuid5

from pydantic import BaseModel, ValidationError

from researchassistant.agents.v3_model_attempt import dispatch_attempt
from researchassistant.agents.v3_passages import frozen_request
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_evidence import (
    Attempt,
    Candidate,
    Extraction,
    Outcome,
)
from researchassistant.contracts.v3_findings import (
    FindingsResponse,
    Issue,
    Proposal,
    Range,
    ResultKey,
)
from researchassistant.evidence.v3_admission import numbers
from researchassistant.evidence.v3_quotes import Occurrences
from researchassistant.providers.llm import LLMProvider
from researchassistant.providers.v3_admission import AdmissionDenied, RunBudget
from researchassistant.storage import v3_transactions as journal


def parse_findings(a: Assignment, attempt: Attempt, output: BaseModel) -> Outcome:
    if not isinstance(output, FindingsResponse):
        return Outcome(attempt=attempt, state="invalid_output")
    view = Occurrences(a)
    accepted: dict[tuple[ResultKey, str, tuple[str, ...]], Candidate] = {}
    issues = []
    for index, raw in enumerate(output.candidates):
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            issues.append(Issue(index=index, reason="invalid_child"))
            continue
        if not isinstance(data, dict):
            issues.append(Issue(index=index, reason="invalid_child"))
            continue
        primary = data.get("primary")
        sid = primary.get("sentence_id") if isinstance(primary, dict) else None
        if type(sid) is not int or not 0 < sid <= len(view.all):
            sid = None
        try:
            optional = {}
            contextual_in_primary = None
            for role in ("supporting", "contextual"):
                value = data.pop(role, None)
                if value is not None:
                    try:
                        optional[role] = view.bind(role, Range.model_validate(value))
                    except ValueError:
                        issues.append(Issue(index=index, reason=f"invalid_{role}", sentence_id=sid))
                        if data.get("material"):
                            raise ValueError("missing_qualification") from None
                data[role] = None
            item = Proposal.model_validate_json(json.dumps(data))
            quotes = [view.bind("primary", item.primary)]
            for q in optional.values():
                primary_loc = quotes[0].location
                if (
                    q.role == "contextual"
                    and primary_loc.start <= q.location.start < q.location.end <= primary_loc.end
                ):
                    contextual_in_primary = q
                    continue
                if any(
                    q.location.start < p.location.end and p.location.start < q.location.end
                    for p in quotes
                ):
                    issues.append(Issue(index=index, reason=f"overlap_{q.role}", sentence_id=sid))
                    if item.material:
                        raise ValueError("missing_qualification")
                else:
                    quotes.append(q)
            key = ResultKey.model_validate(item.model_dump(include=set(ResultKey.model_fields)))
            candidate = Candidate(
                key=key,
                proposition=item.proposition,
                material=item.material,
                pointers=item.pointers,
                contextual_in_primary=contextual_in_primary,
                quotes=tuple(sorted(quotes, key=lambda q: q.location.start)),
            )
            view.verify(candidate)
        except ValueError as exc:
            reason = (
                str(exc)
                if str(exc)
                in {
                    "missing_qualification",
                    "unmapped_cell",
                    "unbound_attribution",
                    "outside_selection",
                    "invalid_range",
                }
                else (
                    "invalid_child_schema"
                    if isinstance(exc, ValidationError)
                    else "unsafe_occurrence"
                )
            )
            issues.append(Issue(index=index, reason=reason, sentence_id=sid))
            continue
        primary_text = next(q.location.text for q in candidate.quotes if q.role == "primary")
        identity = (key, " ".join(item.proposition.split()), numbers(primary_text))
        prior = accepted.get(identity)
        if prior:
            issues.append(Issue(index=index, reason="duplicate", sentence_id=sid))
            combined = list(prior.quotes)
            for q in candidate.quotes:
                role = "supporting" if q.role == "primary" else q.role
                if not any(
                    p.role == role
                    or (q.location.start < p.location.end and p.location.start < q.location.end)
                    for p in combined
                ):
                    combined.append(q.model_copy(update={"role": role}))
            candidate = prior.model_copy(
                update=dict(
                    quotes=tuple(sorted(combined, key=lambda q: q.location.start)),
                    pointers=tuple(dict.fromkeys(prior.pointers + candidate.pointers)),
                    material=prior.material or candidate.material,
                )
            )
            try:
                view.verify(candidate)
            except ValueError:
                continue
        elif len(accepted) >= a.finding_limit:
            issues.append(Issue(index=index, reason="overflow", sentence_id=sid))
            continue
        accepted[identity] = candidate
    if (
        output.candidates
        and not accepted
        and any(
            e.reason in {"invalid_child", "invalid_range", "invalid_child_schema"} for e in issues
        )
    ):
        return Outcome(attempt=attempt, state="invalid_output", issues=tuple(issues))
    result = Extraction(
        source=a.source,
        assignment_sha256=fingerprint(a),
        candidates=tuple(accepted.values()),
        issues=tuple(issues),
    )
    return Outcome(attempt=attempt, state="completed", result=result)


def extract(budget: RunBudget, a: Assignment, provider: LLMProvider) -> Extraction:
    request = frozen_request(budget, a)
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    if a not in state.assignments:
        raise ValueError("foreign assignment")
    for result in state.extractions:
        if result.source == a.source:
            return result
    failure = "rejected"
    issues: tuple[Issue, ...] = ()
    for number in (1, 2):
        attempt = Attempt(
            source=a.source,
            group_id=None,
            input_sha256=fingerprint(a),
            number=number,
            physical_id=uuid5(a.source.source_id, f"extract/{number}"),
        )

        def assess(output: BaseModel, owned: Attempt = attempt) -> Outcome:
            outcome = parse_findings(a, owned, output)
            child_issues = (
                outcome.result.issues if isinstance(outcome.result, Extraction) else outcome.issues
            )
            repairable = any(
                issue.reason in {"invalid_child", "invalid_range", "invalid_child_schema"}
                for issue in child_issues
            )
            if owned.number == 1 and repairable and isinstance(outcome.result, Extraction):
                return Outcome(
                    attempt=owned,
                    state="invalid_output",
                    partial=outcome.result,
                    issues=outcome.issues or outcome.result.issues,
                )
            if owned.number == 2:
                prior = next(
                    (
                        o.partial
                        for o in journal.read_checkpoint(budget.path, budget.run.run_id).outcomes
                        if o.attempt.source == a.source
                        and not o.attempt.group_id
                        and o.attempt.number == 1
                    ),
                    None,
                )
                if prior:
                    candidates = list(prior.candidates)
                    ids = set(prior.finding_ids)
                    repaired_issues = []
                    repair_indices = {
                        issue.index
                        for issue in prior.issues
                        if issue.reason
                        in {"invalid_child", "invalid_range", "invalid_child_schema"}
                    }
                    if isinstance(output, FindingsResponse):
                        for index in sorted(repair_indices):
                            if index >= len(output.candidates):
                                continue
                            child = FindingsResponse(candidates=(output.candidates[index],))
                            correction = parse_findings(a, owned, child)
                            if isinstance(correction.result, Extraction):
                                repaired_issues.extend(correction.result.issues)
                                for fid, candidate in zip(
                                    correction.result.finding_ids,
                                    correction.result.candidates,
                                    strict=True,
                                ):
                                    if fid not in ids and len(candidates) < a.finding_limit:
                                        candidates.append(candidate)
                                        ids.add(fid)
                            else:
                                repaired_issues.extend(correction.issues)
                    merged = prior.model_copy(
                        update={
                            "candidates": tuple(candidates),
                            "issues": prior.issues + tuple(repaired_issues),
                        }
                    )
                    return Outcome(attempt=owned, state="completed", result=merged)
            return outcome

        while True:
            try:
                finish = dispatch_attempt(
                    budget, request, attempt, a.round_number, provider, assess
                )
                break
            except AdmissionDenied as exc:
                if exc.reason.reason == "unknown_outcome":
                    raise
                if exc.reason.reason == "wait_for_settlement":
                    budget.scheduler.wait_for_change()
                    continue
                issues = (Issue(index=number, reason=f"budget_blocked/{exc.reason.resource}"),)
                failure = "budget_blocked"
                break
        if failure == "budget_blocked":
            break
        if finish.state == "unknown":
            raise RuntimeError("unresolved extraction")
        if finish.state == "completed":
            return finish.outcome.result
        if finish.state != "invalid_output":
            failure = "unavailable"
            break
        if (
            attempt.physical_id
            in journal.read_checkpoint(budget.path, budget.run.run_id).budget.unmeasured
        ):
            break
    partial = next(
        (
            o.partial
            for o in journal.read_checkpoint(budget.path, budget.run.run_id).outcomes
            if o.attempt.source == a.source and not o.attempt.group_id and o.partial
        ),
        None,
    )
    if partial:
        journal.append(budget.path, budget.run, partial, budget.clock())
        return partial
    result = Extraction(
        source=a.source,
        assignment_sha256=fingerprint(a),
        candidates=(),
        failure=failure,
        issues=issues,
    )
    journal.append(budget.path, budget.run, result, budget.clock())
    return result
