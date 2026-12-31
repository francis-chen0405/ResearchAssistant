"""Application-owned V3 gaps, decisions, assignments and immutable passage selection."""

from __future__ import annotations

import re
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.common.utils import count_words
from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.research_coverage import V2ClaimCoverageDimension
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_capture import CAPTURE_VERSION, MappedSnapshot
from researchassistant.contracts.v3_common import (
    Digest,
    Round,
    Text,
    V3Model,
    V3RunRef,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_passages import PassageReceipt


class Gap(V3Model):
    run: V3RunRef
    direction: ResearchDirection
    dimension: V2ClaimCoverageDimension
    unsupported_component: Text = Field(max_length=500)

    @property
    def gap_id(self) -> str:
        return fingerprint(self)


class MaterialChange(V3Model):
    run: V3RunRef
    revision: int = Field(gt=0)
    kind: Literal["new_finding", "gap_narrowed", "score_improved", "qualification"]
    evidence_id: Digest
    gap_id: Digest | None = None


class Proposal(V3Model):
    """Only these references and rationale come from the Director."""

    gap_ids: tuple[Digest, ...]
    rationale: Text


class Action(V3Model):
    run: V3RunRef
    action_id: UUID
    kind: Literal["search", "citation", "trace", "recovery"]
    round_number: Round
    direction: ResearchDirection
    parent_id: UUID | None = None
    input_sha256: Digest
    proposal: Proposal
    authorized_by: Literal["planner", "director", "rules"]
    reason: Literal["initial", "material_gap", "stronger_evidence", "linked_work", "access"]

    @model_validator(mode="after")
    def authority(self) -> Self:
        if len(set(self.proposal.gap_ids)) != len(self.proposal.gap_ids):
            raise ValueError("duplicate targeted gap")
        if self.kind == "search":
            expected = "planner" if self.round_number == 1 else "director"
            if self.authorized_by != expected or self.parent_id is not None:
                raise ValueError("ordinary search lacks the required authorization")
        elif self.parent_id is None or self.authorized_by == "planner":
            raise ValueError("expansion needs a parent and rules or Director authorization")
        return self


class ActionHistory(V3Model):
    run: V3RunRef
    gaps: tuple[Gap, ...] = ()
    actions: tuple[Action, ...] = ()

    @model_validator(mode="after")
    def references(self) -> Self:
        known = {gap.gap_id: gap.direction for gap in self.gaps}
        if len(known) != len(self.gaps) or any(g.run != self.run for g in self.gaps):
            raise ValueError("foreign or duplicate gap")
        parents: dict[UUID, Action] = {}
        for action in self.actions:
            if action.run != self.run or action.action_id in parents:
                raise ValueError("foreign or reused action key")
            if any(known.get(g) != action.direction for g in action.proposal.gap_ids):
                raise ValueError("gap was not supplied in this direction")
            if action.parent_id is not None:
                parent = parents.get(action.parent_id)
                if not parent or (parent.round_number, parent.direction) != (
                    action.round_number,
                    action.direction,
                ):
                    raise ValueError("expansion must retain its parent's round and lane")
            parents[action.action_id] = action
        return self


class SourceRef(V3Model):
    run: V3RunRef
    source_id: UUID
    work_id: Text
    snapshot_id: UUID
    snapshot_sha256: Digest


class Passage(V3Model):
    """One continuous selected span. Offsets are absolute, end exclusive."""

    sentence_id: int = Field(gt=0)
    original_sentence_id: int | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: Text
    page: int | None = Field(default=None, gt=0)
    section: Text | None = None


class Assignment(V3Model):
    source: SourceRef
    round_number: Round
    direction: ResearchDirection
    origin_ids: tuple[UUID, ...] = Field(min_length=1)
    snapshot: MappedSnapshot | SourceSnapshot
    selected: tuple[Passage, ...] = Field(min_length=1)
    finding_limit: Literal[3, 5, 8]
    retrieval: PassageReceipt | None = Field(default=None, exclude_if=lambda v: v is None)
    admission_policy: Literal["front_matter_v1", "context_v2"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def owned_input(self) -> Self:
        snapshot = self.snapshot
        if (
            snapshot.run_id != self.source.run.run_id
            or snapshot.snapshot_id != self.source.snapshot_id
            or snapshot.snapshot_sha256 != self.source.snapshot_sha256
            or digest(snapshot.normalized_text) != snapshot.snapshot_sha256
            or (
                not isinstance(snapshot, MappedSnapshot)
                and (
                    snapshot.normalization_version == CAPTURE_VERSION
                    or count_words(snapshot.normalized_text) != snapshot.word_count
                )
            )
        ):
            raise ValueError("assignment snapshot ownership or hash mismatch")
        if len(set(self.origin_ids)) != len(self.origin_ids):
            raise ValueError("duplicate source origin")
        if isinstance(snapshot, MappedSnapshot):
            if snapshot.mapping.policy.claim_sha256 != self.source.run.claim_sha256:
                raise ValueError("capture claim mismatch")
            expected = {
                p.sentence_id: p
                for p in mapped_passages(snapshot, subdivide=self.retrieval is not None)
            }
            if self.retrieval:
                r = self.retrieval
                ids = [i for w in r.windows for i in w.sentence_ids]
                if (
                    len(r.windows) > r.slots
                    or sorted(ids) != [p.sentence_id for p in self.selected]
                    or self.finding_limit
                    != {"low": 3, "normal": 3, "high": 5, "exceptional": 8}[r.band]
                ):
                    raise ValueError("retrieval receipt and supplied input differ")
            if any(expected.get(p.sentence_id) != p for p in self.selected):
                raise ValueError("unmapped sentence, page or section")
        elif self.retrieval:
            raise ValueError("retrieval requires mapped capture")
        last_id = last_end = 0
        for span in self.selected:
            if (
                span.sentence_id <= last_id
                or span.start < last_end
                or span.end > len(snapshot.normalized_text)
                or span.text != snapshot.normalized_text[span.start : span.end]
            ):
                raise ValueError("selected passage order, offsets or text mismatch")
            last_id, last_end = span.sentence_id, span.end
        return self

    def check_origins(self, history: ActionHistory) -> None:
        actions = {a.action_id: a for a in history.actions}
        if self.source.run != history.run or not set(self.origin_ids) <= actions.keys():
            raise ValueError("unowned source origin")
        first = actions[self.origin_ids[0]]
        if (first.round_number, first.direction) != (self.round_number, self.direction):
            raise ValueError("assigned source differs from its discovery origin")


def mapped_passages(snapshot: MappedSnapshot, *, subdivide: bool = False) -> tuple[Passage, ...]:
    """Deterministic one-based anchors regenerated only from frozen capture bytes."""
    from researchassistant.evidence.evidence_core import fresh_sentence_spans

    spans: list[Passage] = []
    text = snapshot.normalized_text
    original = 0
    for block in snapshot.mapping.blocks:
        for sentence in fresh_sentence_spans(text[block.start : block.end]):
            original += 1
            start = block.start + sentence.start_char
            end = block.start + sentence.end_char
            parts = _pieces(text, start, end) if subdivide else [(start, end)]
            for left, right in parts:
                spans.append(
                    Passage(
                        sentence_id=len(spans) + 1,
                        original_sentence_id=original if subdivide else None,
                        start=left,
                        end=right,
                        text=text[left:right],
                        page=block.page,
                        section=block.section,
                    )
                )
    return tuple(spans)


def _pieces(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split only at intact word boundaries. Keep oversized tokens for explicit withholding."""
    if (
        end - start <= 2048
        and len(text[start:end].encode()) <= 2048
        and len(text[start:end].split()) <= 200
    ):
        return [(start, end)]
    parts = []
    left = start
    last = start
    words = 0
    for word in re.compile(r"\S+").finditer(text, start, end):
        if words and (
            words >= 50 or word.end() - left > 2048 or len(text[left : word.end()].encode()) > 2048
        ):
            parts.append((left, last))
            words = 0
            left = word.start()
        words += 1
        last = word.end()
    if words:
        parts.append((left, last))
    return parts
