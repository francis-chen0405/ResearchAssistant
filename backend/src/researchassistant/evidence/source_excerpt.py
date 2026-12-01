"""Bounded exact sentence views over an immutable source snapshot."""

from __future__ import annotations

import re
from collections import Counter
from math import log1p

from researchassistant.evidence.evidence_core import fresh_sentence_spans

EXTRACTION_EXCERPT_BYTES = 8_000
_FOCUS_CONTEXT_SENTENCES = 12
_RESULT = re.compile(
    r"\b(?:overall (?:injury |adjusted )?(?:incidence|risk|rate|result)|"
    r"our (?:results|findings|analysis)|we (?:found|observed|estimated)|"
    r"annual maintenance costs?|present.value maintenance)\b",
    re.I,
)
_CAVEAT = re.compile(
    r"\b(?:lack of exposure data|(?:no|without|lack(?:ing)?) exposure (?:data|time)|"
    r"(?:cannot|unable to|limits? the ability to) (?:calculate|estimate|control)|"
    r"confound(?:ers|ing)|underreporting|evidence quality (?:low|very low)|"
    r"considerable heterogeneity|(?:observational|retrospective) (?:design|study))\b",
    re.I,
)


_CLAIM_STOP = frozenset(
    "a an the and or of to in on for with by is are was were be been that this it as at from "
    "does do can may will would should did not no more less than has have had allows allow "
    "better worse higher lower increases increase decreases decrease compared versus".split()
)


def _claim_terms(text: str) -> frozenset[str]:
    terms: set[str] = set()
    for word in re.findall(r"[^\W_]+", text.casefold()):
        if word in _CLAIM_STOP or len(word) < 3:
            continue
        if word == "times":
            terms.add("multiple")
            continue
        for suffix in ("ing", "able", "ies", "s"):
            if len(word) > len(suffix) + 3 and word.endswith(suffix):
                word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
                break
        # Reports often express a time outcome in units rather than the word "time".
        if word in {"hour", "minute", "duration", "time"}:
            word = "time"
        terms.add(word)
    return frozenset(terms)


def _claim_sentence_indices(text: str, exact_claim: str) -> tuple[int, ...]:
    """Rank exact local windows by claim overlap, without preferring a result's sign."""
    claim = _claim_terms(exact_claim[:8000])
    if not claim:
        return ()
    spans = fresh_sentence_spans(text)
    terms = [_claim_terms(span.text) for span in spans]
    frequencies = Counter(term for sentence in terms for term in sentence & claim)
    predicate = re.search(
        r"\b(?:allows?|enables?|increases?|decreases?|reduces?|improves?|prevents?|"
        r"causes?|affects?|(?:is|are)\s+(?:more|less))\s+(.+?)(?:\s+than\b|$)",
        exact_claim[:8000],
        re.I,
    )
    outcome = _claim_terms(predicate[1]) & claim if predicate else frozenset()
    observed_outcome = frozenset(term for term in outcome if frequencies[term])
    weights = {term: log1p(len(spans) / (1 + frequencies[term])) for term in claim}
    for term in observed_outcome:
        weights[term] *= 3
    ranked: list[tuple[float, int]] = []
    for index, sentence in enumerate(terms):
        if not sentence & claim:
            continue
        if observed_outcome and not sentence & observed_outcome:
            continue
        nearby = terms[max(0, index - 2) : index + 3]
        matched = claim & frozenset().union(*nearby)
        if len(matched) < min(2, len(claim)):
            continue
        score = sum(weights[term] for term in matched)
        score += sum(weights[term] for term in sentence & claim) * 0.25
        if re.search(r"\d", spans[index].text):
            score *= 1.1
        ranked.append((score, index))
    selected: list[int] = []
    for _score, index in sorted(ranked, key=lambda item: (-item[0], item[1])):
        if all(abs(index - earlier) > 4 for earlier in selected):
            selected.append(index)
        if len(selected) == 6:
            break
    return tuple(selected)


def source_context_excerpts(text: str, *, exact_claim: str = "") -> tuple[str, ...]:
    """Expose bounded exact results/caveats, never invented quote context."""
    spans = fresh_sentence_spans(text)
    excerpts: list[str] = []
    for index in _claim_sentence_indices(text, exact_claim)[:2]:
        start = spans[max(0, index - 2)].start_char
        end = spans[min(len(spans) - 1, index + 3)].end_char
        if end - start <= 1800:
            excerpts.append(text[start:end])
    for cue in (_CAVEAT, _RESULT):
        count = 0
        for index, span in enumerate(spans):
            if not cue.search(span.text):
                continue
            # PDF line breaks can split one caveat into several sentence spans.
            end = span.end_char
            for neighbor in spans[index + 1 : index + 4]:
                if neighbor.end_char - span.start_char > 1800:
                    break
                end = neighbor.end_char
            excerpt = text[span.start_char : end]
            if len(excerpt) <= 1800 and excerpt not in excerpts:
                excerpts.append(excerpt)
                count += 1
            if count == (2 if exact_claim else 3):
                break
    return tuple(excerpts[:6])


def extraction_source_view(
    text: str,
    focus_passages: tuple[str, ...] = (),
    *,
    exact_claim: str = "",
    max_bytes: int = EXTRACTION_EXCERPT_BYTES,
) -> tuple[str, frozenset[int]]:
    """Keep original sentence IDs, a local focus window, and an opening view within a byte bound."""
    if max_bytes < 1:
        raise ValueError("source excerpt byte limit must be positive")
    spans = fresh_sentence_spans(text)
    if not spans:
        raise ValueError("snapshot has no selectable sentences")
    lines = {i: f"[{i}] {span.text}" for i, span in enumerate(spans, 1)}
    priorities: list[int] = []
    claim_indices = _claim_sentence_indices(text, exact_claim)
    priorities.extend(index + 1 for index in claim_indices)
    # Probe keyword hits can be introductory citations. Reserve room for the
    # document's own results and methodological caveats before local padding.
    important = [
        i
        for i, span in enumerate(spans, 1)
        if (_RESULT.search(span.text) or _CAVEAT.search(span.text))
        and len(lines[i].encode("utf-8")) <= max_bytes // 3
    ]
    priorities.extend(important[:8])
    for index in claim_indices:
        priorities.extend(range(max(1, index - 2), min(len(spans), index + 4) + 1))
    # Favor exact Probe passages over unrelated navigation and reference lists.
    for passage in focus_passages:
        start = text.find(passage)
        if start < 0:
            continue
        end = start + len(passage)
        matching = [
            i for i, span in enumerate(spans, 1) if span.start_char < end and span.end_char > start
        ]
        priorities.extend(matching)
        for i in matching:
            # Table column headings often sit several extracted lines above the value row.
            # Keep a bounded local window so the extractor can see those exact source labels.
            priorities.extend(
                range(
                    max(1, i - _FOCUS_CONTEXT_SENTENCES),
                    min(len(spans), i + _FOCUS_CONTEXT_SENTENCES) + 1,
                )
            )
    priorities.extend(range(1, min(len(spans), 12) + 1))
    priorities.extend(range(1, len(spans) + 1))
    selected: set[int] = set()
    used = 0
    for i in priorities:
        if i in selected:
            continue
        size = len(lines[i].encode("utf-8")) + (1 if selected else 0)
        if used + size <= max_bytes:
            selected.add(i)
            used += size
    if not selected:
        raise ValueError("no complete source sentence fits the extraction excerpt limit")
    return "\n".join(lines[i] for i in sorted(selected)), frozenset(selected)
