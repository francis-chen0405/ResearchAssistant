"""Resolve inclusive choices only against exact contiguous retained occurrences."""

import re

from researchassistant.contracts.v3_actions import Assignment, mapped_passages
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_evidence import Candidate, QuoteChoice, Role
from researchassistant.contracts.v3_findings import Location, Range
from researchassistant.evidence.evidence_core import (
    END_MARKER,
    START_MARKER,
    TRUNCATED_END_MARKER,
    ParsedQuoteBlock,
    validate_quote_substance,
)


class Occurrences:
    def __init__(self, assignment: Assignment) -> None:
        self.assignment = Assignment.model_validate(assignment)
        snapshot = assignment.snapshot
        if not isinstance(snapshot, MappedSnapshot) or not assignment.retrieval:
            raise ValueError("mapped_selection_required")
        self.snapshot = snapshot
        self.all = mapped_passages(snapshot, subdivide=True)
        self.selected = {s.sentence_id: s for s in assignment.selected}

    def bind(self, role: Role, choice: Range) -> QuoteChoice:
        i, j = choice.sentence_id, choice.end_id
        if i > j or j > len(self.all) or j - i >= 16:
            raise ValueError("invalid_range")
        parts = self.all[i - 1 : j]
        if any(self.selected.get(s.sentence_id) != s for s in parts):
            raise ValueError("outside_selection")
        first, last = parts[0], parts[-1]
        start, end = first.start, last.end
        snap = self.snapshot
        text = snap.normalized_text[start:end]
        block = snap.verify_span(start, end, text)
        if len(text.encode()) > 4096:
            raise ValueError("oversized_quote")
        before = START_MARKER if not start else "Block boundary"
        after = (
            (TRUNCATED_END_MARKER if snap.truncated else END_MARKER)
            if end == len(snap.normalized_text)
            else "Block boundary"
        )
        if i > 1 and self.all[i - 2].start >= block.start:
            before = self.all[i - 2].text
        elif block.page and block.page > 1 and block.page - 1 not in snap.mapping.extracted_pages:
            before = "Omitted page"
        if j < len(self.all) and self.all[j].end <= block.end:
            after = self.all[j].text
        elif (
            block.page
            and block.page < snap.mapping.total_pages
            and (block.page + 1 not in snap.mapping.extracted_pages)
        ):
            after = "Omitted page"
        tables = []
        labels = []
        if re.search(r"\d", text):
            for table in snap.mapping.tables:
                if table.page != block.page:
                    continue
                for c in table.cells:
                    if c.header or not re.search(r"\d", c.value):
                        continue
                    if not c.span:
                        if c.value in text:
                            raise ValueError("unmapped_cell")
                        continue
                    if c.span.start < end and start < c.span.end:
                        if not start <= c.span.start < c.span.end <= end:
                            raise ValueError("partial_cell")
                        tables.append(table.numeric_context(c.row, c.column))
                        for span in (table.title, *table.notes):
                            if span:
                                labels.append(
                                    (
                                        span.start,
                                        span.end,
                                        snap.normalized_text[span.start : span.end],
                                    )
                                )
            if block.kind == "cell" and not tables:
                raise ValueError("unmapped_cell")
        if sum(len(label) for _, _, label in labels) > 4096 or len(tables) > 8:
            raise ValueError("oversized_table_context")
        return QuoteChoice(
            role=role,
            sentence_id=i,
            location=Location(
                end_id=j,
                start=start,
                end=end,
                text=text,
                page=block.page,
                section=block.section,
                parent_ids=tuple(s.original_sentence_id for s in parts),
                before=before,
                after=after,
                tables=tuple(tables),
                table_labels=tuple(dict.fromkeys(labels)),
            ),
        )

    def verify(self, c: Candidate) -> None:
        if (
            not c.key
            or c.material
            and not (any(q.role == "contextual" for q in c.quotes) or c.contextual_in_primary)
        ):
            raise ValueError("missing_qualification")
        if c.contextual_in_primary:
            q = c.contextual_in_primary
            primary = next(p for p in c.quotes if p.role == "primary")
            if (
                not q.location
                or not primary.location
                or q
                != self.bind(
                    "contextual",
                    Range(sentence_id=q.sentence_id, end_id=q.location.end_id),
                )
                or not primary.location.start
                <= q.location.start
                < q.location.end
                <= primary.location.end
                or any(p.role == "contextual" for p in c.quotes)
            ):
                raise ValueError("unsafe_occurrence")
        previous = -1
        for q in c.quotes:
            loc = q.location
            if (
                not loc
                or loc.start < previous
                or q != self.bind(q.role, Range(sentence_id=q.sentence_id, end_id=loc.end_id))
            ):
                raise ValueError("unsafe_occurrence")
            previous = loc.end
        for p in c.pointers:
            span = self.selected.get(p.sentence_id)
            if not span or p.literal not in span.text:
                raise ValueError("unbound_attribution")
        validate_quote_substance(
            ParsedQuoteBlock(
                preceding_context=c.quotes[0].location.before,
                segments=[q.location.text for q in c.quotes],
                following_context=c.quotes[-1].location.after,
            ),
            (),
        )
