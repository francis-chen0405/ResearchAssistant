"""Conservative identity resolution and original-source presentation helpers.

These helpers do not fetch, verify quotations, or establish equivalence. Callers
must supply independently admitted findings and explicit attribution evidence.
"""

import re
from dataclasses import dataclass

from researchassistant.contracts.discovery_v2 import normalize_doi
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_pursuit import Pursuit
from researchassistant.evidence.v3_ranking import VerifiedFinding


@dataclass(frozen=True)
class Bibliography:
    record_id: str
    doi: str | None = None
    title: str | None = None
    first_author: str | None = None
    year: int | None = None


def _key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def _title(value: str | None) -> str:
    return " ".join(re.findall(r"\w+", (value or "").casefold()))


def resolve_exact(target: Bibliography, records: tuple[Bibliography, ...]) -> Bibliography | None:
    """Resolve one unique record without fuzzy matching or conflicting metadata."""
    try:
        target_doi = normalize_doi(target.doi) if target.doi else None
    except ValueError:
        return None
    matches = []
    for record in records:
        try:
            doi = normalize_doi(record.doi) if record.doi else None
        except ValueError:
            continue
        if target_doi and doi and target_doi != doi:
            continue
        fields = (
            (target.title, record.title, _title),
            (target.first_author, record.first_author, _key),
        )
        if any(a and b and normalize(a) != normalize(b) for a, b, normalize in fields):
            continue
        if target.year and record.year and target.year != record.year:
            continue
        by_doi = bool(target_doi and doi == target_doi)
        by_title = bool(
            target.title
            and record.title
            and target.first_author
            and record.first_author
            and target.year
            and record.year
            and _title(target.title)
            and _title(target.title) == _title(record.title)
            and _key(target.first_author) == _key(record.first_author)
            and target.year == record.year
        )
        if by_doi or by_title:
            matches.append(record)
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class OriginalDisplay:
    reporting: VerifiedFinding
    original: VerifiedFinding
    preferred: VerifiedFinding
    discrepancies: tuple[str, ...]
    incomplete: tuple[str, ...]


def _facts(row: VerifiedFinding) -> dict[str, str]:
    """Extract literal facts from the mapped primary quotation and result key."""
    primary = next(q for q in row.candidate.quotes if q.role == "primary")
    if primary.location is None:
        return {}
    text = primary.location.text.casefold()
    facts: dict[str, str] = {}
    number = re.search(r"(?<![\w.])[+−-]?\d+(?:[,.]\d+)*(?!\w)", text)
    if number:
        facts["value"] = number.group().replace(",", "")
    denominator = re.search(r"\b(?:per|out of)\s+(\d[\d,]*(?:\.\d+)?)\b", text)
    if denominator:
        facts["denominator"] = denominator.group(1).replace(",", "")
    unit = re.search(r"(?:%|\b(?:percent|dollars?|usd|euros?|people|persons|patients)\b)", text)
    if unit:
        facts["unit"] = unit.group().replace("percent", "%")
    key = row.candidate.key
    if key:
        facts["scope"] = _key(key.scope + " " + key.period + " " + key.kind)
    return facts


def compare_original(
    reporting: VerifiedFinding,
    original: VerifiedFinding,
    *,
    equivalently_verified: bool,
    attribution_matches: bool | None = None,
) -> OriginalDisplay:
    """Compare literal mapped values and retain both independently admitted findings.

    Equivalence requires a separate explicit attribution decision. Missing fields
    remain unknown. This comparison does not establish semantic equivalence.
    """
    if reporting.source.run != original.source.run:
        raise ValueError("original and reporting findings must belong to the same run")
    left, right = _facts(reporting), _facts(original)
    if attribution_matches is not None:
        left["attribution"] = "expected"
        right["attribution"] = "expected" if attribution_matches else "conflict"
    fields = ("value", "unit", "scope", "denominator", "attribution")
    differences = tuple(f for f in fields if f in left and f in right and left[f] != right[f])
    incomplete = tuple(f for f in fields if f not in left or f not in right)
    # Attribution cannot be independently inferred from the quoted text here.
    # Require matching mapped values and scopes in addition to the caller's
    # equivalence decision, while retaining missing optional fields as unknown.
    comparable = all(f in left and f in right for f in ("value", "scope"))
    comparable = comparable and left.keys() == right.keys()
    preferred = original if equivalently_verified and comparable and not differences else reporting
    return OriginalDisplay(reporting, original, preferred, differences, incomplete)


def original_pairs(
    evidence: tuple[VerifiedFinding, ...],
    assignments: tuple[Assignment, ...],
    pursuits: tuple[Pursuit, ...],
) -> tuple[OriginalDisplay, ...]:
    """Pair only identified reported measurements with a unique admitted original."""
    results = []
    seen = set()
    for link in pursuits:
        if link.relation != "original" or link.status not in {"accepted", "duplicate"}:
            continue
        origins = {p.action.action_id for p in pursuits if p.work_id == link.work_id and p.action}
        sources = {
            a.source
            for a in assignments
            if a.source != link.parent
            and (
                a.source.work_id == link.work_id
                or a.origin_ids[0] in origins
                or link.target.location
                in (a.snapshot.original_url, a.snapshot.source_url, a.snapshot.canonical_url)
            )
        }
        for reporting in evidence:
            key = reporting.candidate.key
            if reporting.source != link.parent or not key:
                continue
            if link.sentence_id and not any(
                q.sentence_id
                <= link.sentence_id
                <= (q.location.end_id if q.location else q.sentence_id)
                for q in reporting.candidate.quotes
            ):
                continue
            if not link.sentence_id and not any(
                p.literal in {link.target.title, link.target.doi, link.target.url}
                for p in reporting.candidate.pointers
            ):
                continue
            matches = [
                o
                for o in evidence
                if o.source in sources
                and o.candidate.key
                and _key(o.candidate.key.measurement) == _key(key.measurement)
            ]
            if len(matches) != 1:
                continue
            original = matches[0]
            pair = (reporting.item.finding_id, original.item.finding_id)
            if pair in seen:
                continue
            seen.add(pair)
            referenced = {
                p.literal.casefold()
                for p in reporting.candidate.pointers
                if p.kind == "doi" and p.sentence_id == link.sentence_id
            }
            attribution = (
                (link.target.doi in referenced) if referenced and link.target.doi else None
            )
            # Equal claim relationships and result keys are necessary but do not establish
            # equivalence. Prefer only an identical proposition independently admitted twice.
            equivalent = (
                key == original.candidate.key
                and reporting.item.assessment.relationship == original.item.assessment.relationship
                and _key(reporting.candidate.proposition) == _key(original.candidate.proposition)
            )
            results.append(
                compare_original(
                    reporting,
                    original,
                    equivalently_verified=equivalent,
                    attribution_matches=attribution,
                )
            )
    return tuple(results)
