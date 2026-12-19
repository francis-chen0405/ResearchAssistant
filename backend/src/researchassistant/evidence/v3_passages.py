"""Single-pass claim-directed window ranking over immutable phase-05 coordinates."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from researchassistant.common.retrieval import LocalSearch
from researchassistant.contracts.v3_actions import Passage, mapped_passages
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_passages import PassageQueries, WindowScore, weighted_score
from researchassistant.contracts.v3_retrieval import Match, RetrievalMode

# Each cue family votes once. A larger number of repeats has no effect.
CUES = tuple(
    re.compile(expr, re.I)
    for expr in (
        r"\d+(?:[.,]\d+)?\s*(?:%|percent|million|billion|hours?|kg|km|USD|years?)|[$€£]\d",
        r"\b(?:estimate[ds]?|results?|findings?|measured|observed|median|mean|rate|ratio)\b",
        r"\b(?:versus|vs|compared|difference|comparison|relative|baseline|control)\b",
        r"\b(?:method(?:ology|s)?|sample|randomized|adjusted|survey|cohort|design)\b",
        r"\b(?:limitations?|caveats?|however|uncertain|bias|excludes?|excluded|only|confounding)\b",
    )
)
MEASURE = re.compile(
    r"[$€£]\s*\d+(?:[.,]\d+)?|\b\d+(?:[.,]\d+)?\s*(?:%|(?:percent|hours?|kg|km|USD|years?)\b)",
    re.I,
)


@dataclass(frozen=True)
class Ranked:
    status: RetrievalMode
    band: str
    slots: int
    spans: tuple[Passage, ...]
    windows: tuple[WindowScore, ...]
    omissions: tuple[str, ...]


def _groups(
    snapshot: MappedSnapshot, spans: tuple[Passage, ...], omissions: set[str]
) -> list[tuple[int, int, bool]]:
    """Keep table context atomic. Never splice a lost page or cross a heading."""
    tables: dict[int, int] = {}
    unsafe: set[int] = set()
    for table in snapshot.mapping.tables:
        locations = [s for s in (table.title, *(c.span for c in table.cells), *table.notes) if s]
        if not locations:
            omissions.add("unmapped_table")
            continue
        a = bisect_right(spans, min(s.start for s in locations), key=lambda s: s.end)
        b = bisect_left(spans, max(s.end for s in locations), key=lambda s: s.start)
        if a < b:
            tables[a] = max(b, tables.get(a, 0))
        try:
            if table.issues or any(c.issues or not c.span for c in table.cells):
                raise ValueError("incomplete table")
            for cell in table.cells:
                if not cell.header and cell.column > 1 and re.search(r"\d", cell.value):
                    table.numeric_context(cell.row, cell.column)
        except ValueError:
            unsafe.add(a)
            omissions.add("ambiguous_table_values_withheld")
    groups = []
    i = 0
    while i < len(spans):
        if i in tables:
            end = tables[i]
            for key in sorted(tables):
                if i < key < end:
                    end = max(end, tables[key])
            if not any(i <= key < end for key in unsafe):
                groups.append((i, end, True))
        else:
            end = i + 1
            while end < len(spans) and end not in tables:
                a, b = spans[end - 1], spans[end]
                if (a.page, a.section) != (b.page, b.section) or b.start - a.end > 2:
                    break
                end += 1
            groups.append((i, end, False))
        i = end
    return groups


def _windows(
    snapshot: MappedSnapshot, spans: tuple[Passage, ...], omissions: set[str]
) -> list[tuple[int, ...]]:
    words = [len(s.text.split()) for s in spans]
    sizes = [len(s.text.encode()) + 1 for s in spans]
    windows = []
    for left, right, table in _groups(snapshot, spans, omissions):
        if table:
            if sum(sizes[left:right]) <= 4096 and sum(words[left:right]) <= 300:
                windows.append(tuple(range(left, right)))
            else:
                omissions.add("oversize_table_withheld")
            continue
        while left < right:
            end = left
            count = size = 0
            while end < right and count + words[end] <= 210 and size + sizes[end] <= 4096:
                count += words[end]
                size += sizes[end]
                end += 1
            if end == left:
                omissions.add("oversize_token_withheld")
                left += 1
                continue
            windows.append(tuple(range(left, end)))
            if end == right:
                break
            overlap = 0
            start = end
            while start > left + 1 and overlap + words[start - 1] <= 60:
                start -= 1
                overlap += words[start]
                if overlap >= 50:
                    break
            left = start
    return windows


def _best(row: tuple[Match, ...], indices: list[int], family: str) -> float | None:
    return max((v for i in indices if (v := getattr(row[i], family)) is not None), default=None)


def _band(value: int | None, complexity: int, distinct: int) -> tuple[str, int]:
    if value is not None and value < 40:
        band, lower, upper = "low", 1, 2
    elif value is None or value < 70:
        band, lower, upper = "normal", 3, 5
    elif value < 90 or complexity < 2:
        band, lower, upper = "high", 6, 8
    else:
        band, lower, upper = "exceptional", 9, 12
    return band, min(upper, lower + max(0, distinct - 1))


def rank_passages(
    snapshot: MappedSnapshot, claim: str, inputs: PassageQueries, search: LocalSearch
) -> Ranked:
    if digest(claim) != snapshot.mapping.policy.claim_sha256:
        raise ValueError("claim differs from mapped capture")
    snapshot = MappedSnapshot.model_validate(snapshot)
    omissions = set(snapshot.mapping.losses)
    if snapshot.mapping.omissions:
        omissions.add("capture_omissions")
    if inputs.preview is None:
        omissions.add("preview_unknown")
    spans = mapped_passages(snapshot, subdivide=True)
    candidates = _windows(snapshot, spans, omissions)
    unique: dict[str, tuple[int, ...]] = {}
    for ids in candidates:
        text = " ".join(spans[i].text for i in ids)
        if text in unique:
            omissions.add("duplicate_window")
        unique.setdefault(text, ids)
    base = (claim, *inputs.terms, *inputs.comparisons, *inputs.measurements)
    scores = search.score(tuple(unique), (*base, *inputs.gaps))
    primary = [i for i, q in enumerate(scores.queries) if q in base]
    gaps = [i for i, q in enumerate(scores.queries) if q in inputs.gaps]
    sections = set()
    measures = set()
    covered = set()
    ranked = []
    for (text, ids), row in zip(unique.items(), scores.rows, strict=True):
        kw = _best(row, primary, "keyword")
        sem = _best(row, primary, "semantic")
        gap_scores = {
            i: max(v for v in (row[i].semantic, row[i].keyword) if v is not None) for i in gaps
        }
        gap = max(gap_scores.values(), default=None)
        name = spans[ids[0]].section or ""
        flags = [bool(expr.search(text)) for expr in CUES]
        cues = sum(flags) / len(flags)
        section = (
            1.0
            if any(
                expr.search(name) and (i in (1, 3, 4) or expr.search(claim))
                for i, expr in enumerate(CUES)
            )
            else (
                0.75
                if re.search(r"\b(?:abstract|summary|conclusions?)\b", name, re.I)
                else 0.5
                if any(flags[3:])
                else 0.0
            )
        )
        score = weighted_score(sem, kw, gap, cues, section)
        relevant = bool(
            kw or (sem or 0) >= 0.8 or any(row[i].keyword or gap_scores[i] >= 0.8 for i in gaps)
        )
        if relevant:
            if name:
                sections.add(name.casefold())
            measures.update(MEASURE.findall(text))
            covered.update(i for i in gaps if row[i].keyword or gap_scores[i] >= 0.8)
        if not (relevant or flags[3] or flags[4] or snapshot.word_count <= 210):
            omissions.add("no_useful_match")
            continue
        ranked.append(
            WindowScore(
                sentence_ids=tuple(spans[i].sentence_id for i in ids),
                keyword=kw,
                semantic=sem,
                gap=gap,
                cues=cues,
                section=section,
                score=score,
            )
        )
    band, slots = _band(
        inputs.preview, max(len(sections), len(measures)), len(sections) + len(covered)
    )
    if snapshot.word_count <= 210 and sum(len(s.text.encode()) for s in spans) <= 4096 and ranked:
        # A short retained document travels intact as separate numbered segments.
        if not any(reason.endswith("_withheld") for reason in omissions):
            best = max(ranked, key=lambda r: r.score)
            ranked = [best.model_copy(update={"sentence_ids": tuple(s.sentence_id for s in spans)})]
    selected = []
    used: set[int] = set()
    for window in sorted(ranked, key=lambda w: (-w.score, w.sentence_ids)):
        fresh = tuple(i for i in window.sentence_ids if i not in used)
        if not fresh:
            omissions.add("overlap")
            continue
        if len(selected) == slots:
            omissions.add("band_limit")
            break
        used.update(fresh)
        selected.append(window.model_copy(update={"sentence_ids": fresh}))
    return Ranked(scores.status, band, slots, spans, tuple(selected), tuple(sorted(omissions)))
