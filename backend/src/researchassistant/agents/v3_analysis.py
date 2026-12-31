"""Stable Analyst group inputs and independently validated responses."""

import json
import re
from collections import Counter
from dataclasses import dataclass
from uuid import uuid5

from pydantic import BaseModel, ValidationError

from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.v3_actions import Assignment, Passage, SourceRef
from researchassistant.contracts.v3_analysis import (
    AnalysisInput,
    AnalysisResponse,
    Judgment,
)
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_evidence import (
    AnalysisGroup,
    Assessment,
    Attempt,
    Candidate,
    Extraction,
    Outcome,
    Settlement,
    Withheld,
)
from researchassistant.contracts.v3_findings import Issue
from researchassistant.providers.llm import (
    GenerationSettings,
    LLMRequest,
    LLMStage,
    load_prompt_file,
)
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import Work
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_checkpoint import GroupSchedule


def analyst_request(budget: RunBudget, source: SourceRef, data: AnalysisInput) -> LLMRequest:
    stage = LLMStage.ANALYST
    name = (
        "v3_analysis_v4.md"
        if any(p.name == "v3_analysis_v4.md" for p in budget.run.settings.prompts)
        else "v3_analysis_v3.md"
        if any(p.name == "v3_analysis_v3.md" for p in budget.run.settings.prompts)
        else (
            "v3_analysis_v2.md"
            if any(p.name == "v3_analysis_v2.md" for p in budget.run.settings.prompts)
            else "v3_analysis_v1.md"
        )
    )
    prompt = load_prompt_file(prompt_resource(name), expected_stage=stage)
    return LLMRequest(
        run_id=budget.run.run_id,
        source_id=source.source_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=prompt.text + "\n" + data.model_dump_json(),
        input_artifact=data,
        input_artifact_ids=(source.snapshot_id,),
        requested_output_type=AnalysisResponse,
        model_alias=budget.routing.preflight().for_stage(stage).logical_alias,
        generation=GenerationSettings(temperature=None),
        source_token_cap=60000,
        source_physical_call_cap=3,
    )


def analyst_template(budget: RunBudget, source: SourceRef, round_number: int) -> Work:
    # Minimum route and schema hold. Group conversion checks the complete serialized payload.
    data = AnalysisInput(
        exact_claim=budget.run.raw_claim,
        source_url="unassigned",
        author=None,
        published=None,
        gaps=(),
        findings=(),
    )
    request = analyst_request(budget, source, data)

    return budget.model_work(request, owner=source.source_id, round_number=round_number)


@dataclass(frozen=True)
class GroupTask:
    assignment: Assignment
    extraction: Extraction
    group: AnalysisGroup
    attempt: Attempt
    request: LLMRequest
    index: int


def _nearby_passages(a: Assignment, findings: tuple[Candidate, ...]) -> tuple[Passage, ...]:
    """Supply separate original context beyond the quote's own before/after."""
    if not a.retrieval or a.retrieval.policy != "researchassistant-v3-passages-v2":
        return ()
    quotes = [q for c in findings for q in c.quotes]
    covered = {i for q in quotes for i in range(q.sentence_id, q.location.end_id + 1)}
    supplied = {v for q in quotes for v in (q.location.before, q.location.after)}
    same_window = {
        i
        for w in a.retrieval.windows
        if covered.intersection(w.sentence_ids)
        for i in w.sentence_ids
    }
    same_window -= covered
    eligible = [p for p in a.selected if p.sentence_id in same_window and p.text not in supplied]
    result = []
    remaining = 2048
    for p in sorted(
        eligible,
        key=lambda p: (
            not re.search(
                r"\b(?:notes?|limitations?|only|unless|excludes?|defined|definitions?|however)\b",
                p.text,
                re.I,
            ),
            min(abs(p.sentence_id - i) for i in covered),
        ),
    ):
        size = len(p.model_dump_json().encode())
        if size <= remaining:
            result.append(p)
            remaining -= size
        if len(result) == 6:
            break
    return tuple(sorted(result, key=lambda p: p.sentence_id))


def prepare_groups(budget: RunBudget, a: Assignment, e: Extraction) -> tuple[GroupTask, ...]:
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    if a not in state.assignments or e not in state.extractions or e.source != a.source:
        raise ValueError("unowned extraction")
    e.check_input(a)
    if not e.groups:
        return ()
    ids = {
        gid
        for action in state.history.actions
        if action.action_id in a.origin_ids
        for gid in action.proposal.gap_ids
    }
    gaps = tuple((g.gap_id, g.unsupported_component) for g in state.history.gaps if g.gap_id in ids)
    by_id = dict(zip(e.finding_ids, e.candidates, strict=True))
    methods = tuple(
        dict.fromkeys(
            p.text
            for p in a.selected
            if len(p.text) <= 512
            and re.search(r"\b(methods?|methodology|design|funding)\b", p.section or "", re.I)
        )
    )[:3]
    tasks = []
    work = []
    for i, g in enumerate(e.groups):
        data = AnalysisInput(
            exact_claim=budget.run.raw_claim,
            source_url=a.snapshot.source_url,
            author=a.snapshot.mapping.author,
            published=a.snapshot.mapping.published,
            gaps=gaps,
            methods=methods,
            nearby_passages=_nearby_passages(a, tuple(by_id[fid] for fid in g.members)),
            findings=tuple((fid, by_id[fid]) for fid in g.members),
        )
        request = analyst_request(budget, a.source, data)
        w = budget.model_work(
            request,
            owner=a.source.source_id,
            round_number=a.round_number,
            index=i,
            size=len(g.members),
        )
        attempt = Attempt(
            source=a.source,
            group_id=g.group_id,
            input_sha256=fingerprint(g),
            number=1,
            physical_id=uuid5(a.source.source_id, g.group_id),
        )
        work.append(w)
        tasks.append(GroupTask(a, e, g, attempt, request, i))
    schedule = GroupSchedule(
        groups=e.groups, work=tuple(work), attempts=tuple(t.attempt for t in tasks)
    )
    journal.append(budget.path, budget.run, schedule, budget.clock())
    return tuple(t for t in tasks if t.group.group_id in state.live.analysis_pending)


def assess_group(task: GroupTask, output: BaseModel) -> Outcome:
    from researchassistant.evidence.v3_admission import (
        FindingPolicy,
        normalize_limitations,
    )

    if not isinstance(output, AnalysisResponse):
        return Outcome(attempt=task.attempt, state="invalid_output")
    ids = []
    issues = []
    parsed = {}
    malformed = set()
    invalid_reasons = {}
    gaps = {gid for gid, _ in task.request.input_artifact.gaps}
    for i, raw in enumerate(output.assessments):
        data = json.loads(raw)
        fid = data.get("finding_id") if isinstance(data, dict) else None
        if not isinstance(fid, str) or fid not in task.group.members:
            issues.append(Issue(index=i, reason="foreign_or_missing_id"))
            continue
        ids.append(fid)
        try:
            value = Judgment.model_validate_json(raw)
            if (
                len(set(value.addressed_gap_ids)) != len(value.addressed_gap_ids)
                or not set(value.addressed_gap_ids) <= gaps
            ):
                raise ValueError("unsupplied gap")
            candidate = task.extraction.candidates[task.extraction.finding_ids.index(fid)]
            assessment = Assessment.model_validate_json(value.model_dump_json()).model_copy(
                update={"verification": None}
            )
            if task.request.prompt.version in {
                "researchassistant-v3-analysis-v3",
                "researchassistant-v3-analysis-v4",
            }:
                assessment = assessment.model_copy(
                    update={
                        "verification": "v2",
                        "limitations": normalize_limitations(candidate, assessment.limitations),
                    }
                )
            if (
                task.assignment.admission_policy == "context_v2"
                and assessment.review
                and (candidate.material or assessment.review.claim_fit < 4)
                and assessment.relationship in {"supports", "challenges"}
            ):
                assessment = assessment.model_copy(update={"relationship": "qualifies"})
            parsed[fid] = assessment
        except ValidationError:
            malformed.add(fid)
            invalid_reasons[fid] = "invalid_assessment"
            issues.append(Issue(index=i, reason="invalid_assessment"))
        except ValueError:
            invalid_reasons[fid] = "unsupplied_gap"
            issues.append(Issue(index=i, reason="unsupplied_gap"))
    counts = Counter(ids)
    items = []
    policy = FindingPolicy(task.assignment, task.extraction)
    for fid in task.group.members:
        if counts[fid] == 1 and fid in parsed:
            items.append(policy.decide(parsed[fid]))
        else:
            reason = (
                "duplicate_id"
                if counts[fid] > 1
                else (
                    invalid_reasons.get(fid, "invalid_assessment")
                    if counts[fid]
                    else "missing_assessment"
                )
            )
            items.append(Withheld(finding_id=fid, state="rejected", reason=reason))
    settlement = Settlement(group=task.group, items=tuple(items), issues=tuple(issues))
    if (
        task.request.prompt.version
        in {"researchassistant-v3-analysis-v3", "researchassistant-v3-analysis-v4"}
        and task.attempt.number == 1
        and any(counts[fid] == 1 for fid in malformed)
    ):
        return Outcome(
            attempt=task.attempt,
            state="invalid_output",
            partial_settlement=settlement,
            issues=tuple(issues),
        )
    return Outcome(
        attempt=task.attempt,
        state="completed",
        result=settlement,
    )
