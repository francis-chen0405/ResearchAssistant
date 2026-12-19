"""Local, bounded reference nomination. Inputs are already captured source data."""

from researchassistant.common.retrieval import LocalSearch, RetrievalUnavailable
from researchassistant.contracts.v3_actions import Assignment, Gap
from researchassistant.contracts.v3_evidence import Admission, Candidate, Extraction
from researchassistant.contracts.v3_references import MappedReference, Reference, Signals
from researchassistant.contracts.v3_structure import Link


def map_references(
    references: tuple[Reference, ...],
    finding: Candidate,
    links: tuple[Link, ...] = (),
) -> tuple[MappedReference, ...]:
    """Map exact extractor pointers and captured links to the first 100 entries.

    Pointer text must have survived extraction validation. Ambiguous markers remain
    explicitly uncertain and are not treated as identity resolution.
    """
    entries = references[:100]
    result: list[MappedReference] = []
    for pointer in finding.pointers:
        literal = pointer.literal.strip().casefold()
        matched = []
        for ref in entries:
            values = {
                "footnote": (ref.marker,),
                "doi": (ref.doi,),
                "link": (ref.url,),
                "title": (ref.title,),
            }[pointer.kind]
            if any(value and value.strip().casefold() == literal for value in values):
                matched.append(ref)
        for ref in matched:
            context = next(
                (
                    q.location.text
                    for q in finding.quotes
                    if q.sentence_id == pointer.sentence_id and q.location
                ),
                "",
            )
            result.append(
                MappedReference(
                    reference=ref,
                    sentence_id=pointer.sentence_id,
                    pointer=pointer.literal,
                    context=context,
                    uncertain=len(matched) != 1,
                )
            )
    # Links must overlap an explicitly mapped quotation; they cannot be mined from
    # unrelated saved captures or used as an instruction to access the network.
    for quote in finding.quotes:
        if quote.location is None:
            continue
        for link in links:
            if link.start < quote.location.start or link.end > quote.location.end:
                continue
            matched = [r for r in entries if r.url and r.url == link.destination]
            for ref in matched:
                item = MappedReference(
                    reference=ref,
                    sentence_id=quote.sentence_id,
                    pointer=link.destination,
                    context=quote.location.text,
                    uncertain=len(matched) != 1,
                )
                if item not in result:
                    result.append(item)
    return tuple(result)


def qualifies(
    admissions: tuple[Admission, ...],
    *,
    actionable: bool,
    identifiable_references: bool,
    relevant_attribution: bool = False,
    gap_match: bool = False,
    director_request: bool = False,
) -> bool:
    """Only one admitted finding may supply both quality and relevance."""
    if not actionable:
        return False
    return (
        any(
            a.assessment.axes.evidence_quality >= 4 and a.assessment.axes.relevance >= 4
            for a in admissions
        )
        or (identifiable_references and any(a.assessment.axes.entailment >= 4 for a in admissions))
        or relevant_attribution
        or gap_match
        or director_request
    )


def rank_score(signals: Signals) -> float | None:
    """Renormalize available local 0–1 signals; missing is not zero."""
    pairs = tuple(
        zip(
            (
                signals.relevance,
                signals.importance,
                signals.gap,
                signals.credibility,
                signals.novelty,
            ),
            (35, 25, 20, 15, 5),
            strict=True,
        )
    )
    if any(value is not None and not 0 <= value <= 1 for value, _ in pairs):
        raise ValueError("ranking signals must be finite values between zero and one")
    present = [(value, weight) for value, weight in pairs if value is not None]
    return (
        sum(value * weight for value, weight in present) / sum(weight for _, weight in present)
        if present
        else None
    )


def rank_key(
    reference: Reference, signals: Signals, *, specific_context: bool
) -> tuple[object, ...]:
    score = rank_score(signals)
    return (
        reference.relation == "related",
        score is None,
        -(score or 0),
        not specific_context,
        reference.identity,
    )


def local_candidates(
    assignment: Assignment,
    extraction: Extraction | None,
    claim: str,
    gaps: tuple[Gap, ...],
    *,
    search: LocalSearch | None = None,
) -> tuple[MappedReference, ...]:
    """Screen selected mapped text and locally captured reference blocks only.

    A numbered entry becomes actionable only if it contains an exact DOI or URL.
    Text and anchors remain untrusted discovery leads, never evidence.
    """
    import re

    text = assignment.snapshot.normalized_text
    mapping = getattr(assignment.snapshot, "mapping", None)
    entries: list[Reference] = []
    screened = 0
    bibliography = []
    if mapping is not None:
        for block in mapping.blocks:
            if screened >= 100:
                break
            section = (block.section or "").casefold()
            if block.kind != "footnote" and not re.search(
                r"\b(references|bibliography|works cited|notes)\b", section
            ):
                continue
            bibliography.append((block.start, block.end))
            content = text[block.start : block.end]
            offsets = block.start
            for line in content.splitlines(keepends=True):
                start = offsets
                offsets += len(line)
                if screened >= 100:
                    break
                marker = re.match(r"\s*(?:\[(\d+)\]|(\d+)[.)])\s*", line)
                doi = re.search(r"\b10\.\d{4,9}/[-._;()/:a-z0-9]+", line, re.I)
                url = re.search(r"https?://[^\s<>]+", line, re.I)
                destinations = tuple(
                    dict.fromkeys(
                        link.destination
                        for link in mapping.links
                        if start <= link.start
                        and link.end <= offsets
                        and link.destination.startswith(("https://", "http://"))
                    )
                )
                if not marker and not doi and not url and not destinations:
                    continue
                screened += 1
                value = doi.group(0).rstrip(".,;") if doi else None
                address = url.group(0).rstrip(".,;") if url else None
                if not address and not value and len(destinations) == 1:
                    address = destinations[0]
                identity = f"doi:{value.casefold()}" if value else address
                if identity:
                    entries.append(
                        Reference(
                            identity=identity,
                            marker=(marker.group(1) or marker.group(2)) if marker else None,
                            doi=value,
                            url=address,
                        )
                    )
    candidates: list[MappedReference] = []
    for span in assignment.selected:
        if any(lo <= span.start < hi for lo, hi in bibliography):
            continue
        context = span.text
        references = entries
        for match in re.finditer(
            r"\b10\.\d{4,9}/[-._;()/:a-z0-9]+|https?://[^\s<>]+", context, re.I
        ):
            if screened >= 100:
                break
            screened += 1
            literal = match.group(0).rstrip(".,;")
            doi = literal if literal.startswith("10.") else None
            ref = Reference(
                identity=f"doi:{doi.casefold()}" if doi else literal,
                doi=doi,
                url=None if doi else literal,
            )
            candidates.append(
                MappedReference(
                    reference=ref,
                    sentence_id=span.sentence_id,
                    pointer=literal,
                    context=context,
                    uncertain=False,
                )
            )
        if mapping is not None:
            for link in mapping.links:
                if screened >= 100:
                    break
                if (
                    span.start <= link.start
                    and link.end <= span.end
                    and link.destination.startswith(("http://", "https://"))
                ):
                    screened += 1
                    ref = Reference(identity=link.destination, url=link.destination)
                    candidates.append(
                        MappedReference(
                            reference=ref,
                            sentence_id=span.sentence_id,
                            pointer=link.label,
                            context=context,
                            uncertain=False,
                        )
                    )
        markers = [(m.group(1), m.group()) for m in re.finditer(r"\[(\d+)\]", context)]
        if mapping is not None:
            for link in mapping.links:
                if (
                    span.start <= link.start
                    and link.end <= span.end
                    and link.destination.startswith("#")
                ):
                    number = re.fullmatch(
                        r"#(?:fn|ref|note|footnote)[-_]?(\d+)", link.destination, re.I
                    )
                    if number and link.label.strip("[] ") == number[1]:
                        markers.append((number[1], link.label))
        for number, literal in markers:
            matching = [r for r in references if r.marker == number]
            for ref in matching:
                candidates.append(
                    MappedReference(
                        reference=ref,
                        sentence_id=span.sentence_id,
                        pointer=literal,
                        context=context,
                        uncertain=len(matching) != 1,
                    )
                )
    if extraction is not None:
        for finding in extraction.candidates:
            candidates.extend(
                map_references(tuple(entries), finding, mapping.links if mapping else ())
            )

    def terms(value: str) -> set[str]:
        return {w for w in re.findall(r"\w+", value.casefold()) if len(w) > 3}

    def overlap(query: str, context: str) -> float | None:
        words = terms(query)
        return len(words & terms(context)) / len(words) if words else None

    # A reference may appear in several passages. Retain exact, distinct contexts.
    selected = {p.sentence_id: p.text for p in assignment.selected}
    candidates = list(
        dict.fromkeys(
            item.model_copy(update={"context": selected[item.sentence_id]})
            for item in candidates
            if item.sentence_id in selected
        )
    )
    scores = None
    if search and candidates:
        try:
            scores = search.score(tuple(i.context[:2048] for i in candidates), (claim[:4096],))
        except (RetrievalUnavailable, ValueError):
            pass
    ordered: list[MappedReference] = []
    for index, item in enumerate(candidates):
        relevant = overlap(claim, item.context)
        if scores:
            match = scores.rows[index][0]
            signals = [v for v in (match.keyword, match.semantic, relevant) if v is not None]
            relevant = sum(signals) / len(signals)
        gap_scores = [overlap(g.unsupported_component, item.context) for g in gaps]
        gap_scores = [x for x in gap_scores if x is not None]
        attributed = bool(
            re.search(
                r"\b(?:according to|study by|(?:study|report|researchers|survey) "
                r"(?:reported|found|estimated|measured|observed))\b",
                item.context,
                re.I,
            )
        ) and bool(relevant)
        signals = Signals(
            credibility=1.0 if item.reference.doi and item.reference.title else None,
            relevance=relevant,
            importance=1.0 if item.pointer in item.context else None,
            gap=max(gap_scores) if gap_scores else None,
        )
        ordered.append(item.model_copy(update={"signals": signals, "attributed": attributed}))
    return tuple(
        sorted(
            ordered,
            key=lambda item: rank_key(
                item.reference, item.signals, specific_context=bool(item.context)
            ),
        )
    )
