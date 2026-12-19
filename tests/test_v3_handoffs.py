"""Synthetic V3 ownership and identity examples used by restart tests."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_v3_execution_settings import settings

from researchassistant.common.utils import count_words
from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.research_coverage import V2ClaimCoverageDimension
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_policy import V2PipelineIdentity
from researchassistant.contracts.v3_actions import (
    Action,
    ActionHistory,
    Assignment,
    Gap,
    Passage,
    Proposal,
    SourceRef,
)
from researchassistant.contracts.v3_common import IncompatibleRun, digest, fingerprint
from researchassistant.contracts.v3_evidence import (
    Admission,
    AnalysisGroup,
    Assessment,
    Axes,
    Candidate,
    Extraction,
    QuoteChoice,
    Settlement,
)
from researchassistant.contracts.v3_run import V3Run, identity_adapter
from researchassistant.research.v2_orchestrator import _execution_identity

NOW = datetime(2026, 12, 13, tzinfo=UTC)


def run() -> V3Run:
    value = _execution_identity(uuid4(), "Exact Claim", None, settings=settings())
    assert isinstance(value, V3Run)
    return value


def sample(value: V3Run) -> tuple[ActionHistory, Assignment, Extraction]:
    direction = ResearchDirection.SUPPORT
    gap = Gap(
        run=value.ref,
        direction=direction,
        dimension=V2ClaimCoverageDimension.EFFECT_OR_ASSOCIATION,
        unsupported_component="effect",
    )
    search = Action(
        run=value.ref,
        action_id=uuid4(),
        kind="search",
        round_number=6,
        direction=direction,
        input_sha256=digest("input"),
        authorized_by="director",
        reason="material_gap",
        proposal=Proposal(gap_ids=(gap.gap_id,), rationale="why"),
    )
    graph = search.model_copy(
        update=dict(
            action_id=uuid4(),
            kind="citation",
            parent_id=search.action_id,
            authorized_by="rules",
            reason="linked_work",
        )
    )
    history = ActionHistory(run=value.ref, gaps=(gap,), actions=(search, graph))
    spans = []
    text = ""
    for i in range(1, 25):
        sentence = f"Study observation {i}."
        start = len(text)
        text += sentence
        spans.append(Passage(sentence_id=i, text=sentence, start=start, end=len(text), page=i))
        text += " "
    text = text.rstrip()
    snapshot = SourceSnapshot(
        run_id=value.run_id,
        snapshot_id=uuid4(),
        retrieval_attempt_id=uuid4(),
        source_url="https://example.org/test",
        retrieved_at=NOW,
        created_at=NOW,
        normalized_text=text,
        snapshot_sha256=digest(text),
        word_count=count_words(text),
        truncated=False,
    )
    source = SourceRef(
        run=value.ref,
        source_id=uuid4(),
        work_id="study",
        snapshot_id=snapshot.snapshot_id,
        snapshot_sha256=snapshot.snapshot_sha256,
    )
    assignment = Assignment(
        source=source,
        direction=direction,
        origin_ids=(search.action_id, graph.action_id),
        round_number=6,
        snapshot=snapshot,
        selected=tuple(spans),
        finding_limit=8,
    )
    extraction = Extraction(
        source=source,
        assignment_sha256=fingerprint(assignment),
        candidates=tuple(
            Candidate(
                proposition=f"Fact {i}",
                quotes=tuple(
                    QuoteChoice(role=role, sentence_id=3 * i + j)
                    for j, role in enumerate(("primary", "supporting", "contextual"), 1)
                ),
            )
            for i in range(8)
        ),
    )
    return history, assignment, extraction


def settle(group: AnalysisGroup) -> Settlement:
    axes = Axes(entailment=3, evidence_quality=4, relevance=4, directness=5, quotation_usefulness=3)
    return Settlement(
        group=group,
        items=tuple(
            Admission(
                state="admitted",
                ledger_id=uuid4(),
                assessment=Assessment(
                    finding_id=member,
                    statement=f"Observation {member[:6]}",
                    relationship="supports" if i % 2 else "challenges",
                    limitations=(),
                    axes=axes,
                ),
            )
            for i, member in enumerate(group.members)
        ),
    )


def test_handoffs_and_exact_identity() -> None:
    value = run()
    restored = identity_adapter.validate_json(value.model_dump_json())
    assert restored == value and fingerprint(value) == fingerprint(restored)
    assert (
        _execution_identity(value.run_id, value.raw_claim, restored, settings=value.settings)
        == value
    )
    for saved in (V2PipelineIdentity(), value.model_copy(update={"executable": "prior"})):
        with pytest.raises(IncompatibleRun):
            _execution_identity(value.run_id, value.raw_claim, saved, settings=value.settings)
    with pytest.raises(IncompatibleRun):
        _execution_identity(value.run_id, value.raw_claim, restored)
    with pytest.raises(IncompatibleRun):
        _execution_identity(
            value.run_id, value.raw_claim.lower(), restored, settings=value.settings
        )
    history, assigned, extracted = sample(value)
    assert history.actions[-1].round_number == 6
    assigned.check_origins(history)
    extracted.check_input(assigned)
    assert len(extracted.groups) == 2
    for item in (assigned, history, extracted, *map(settle, extracted.groups)):
        assert type(item).model_validate_json(item.model_dump_json()) == item


def test_reject_foreign_identifiers_and_roles() -> None:
    history, assigned, extracted = sample(run())
    search, graph = history.actions
    with pytest.raises(ValidationError, match="reused action"):
        ActionHistory(
            run=history.run,
            gaps=history.gaps,
            actions=(search, graph, graph.model_copy(update={"input_sha256": digest("change")})),
        )
    with pytest.raises(ValidationError, match="not supplied"):
        ActionHistory(run=history.run, actions=(search,))
    with pytest.raises(ValidationError, match="parent"):
        ActionHistory(
            run=history.run,
            gaps=history.gaps,
            actions=(search, graph.model_copy(update={"round_number": 5})),
        )
    with pytest.raises(ValidationError, match="snapshot"):
        Assignment.model_validate(
            assigned.model_copy(
                update={"source": assigned.source.model_copy(update={"snapshot_id": uuid4()})}
            )
        )
    with pytest.raises(ValidationError, match="duplicate group"):
        AnalysisGroup(source=assigned.source, members=(extracted.finding_ids[0],) * 2)
    with pytest.raises(ValidationError, match="quote roles"):
        Candidate(proposition="claim", quotes=(extracted.candidates[0].quotes[0],) * 2)
    with pytest.raises(ValueError, match="outside supplied"):
        Extraction(
            source=assigned.source,
            assignment_sha256=fingerprint(assigned),
            candidates=(
                Candidate(
                    proposition="claim", quotes=(QuoteChoice(role="primary", sentence_id=25),)
                ),
            ),
        ).check_input(assigned)
