"""A deterministic finding gate shared by settlement, inspection and release."""

import re
from uuid import uuid5

from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_evidence import (
    Admission,
    Assessment,
    Candidate,
    Extraction,
    Withheld,
)
from researchassistant.evidence.evidence_analysis import (
    interpret_score_pair,
    statement_has_required_qualification,
)
from researchassistant.evidence.v3_quotes import Occurrences

# Deliberately literal. Never normalize a sign, convert units, calculate a
# percentage, borrow a denominator from another quote or expand an abbreviation.
_AMOUNT = r"(?:[+−-]\s*)?(?:(?:USD|EUR|GBP|CAD|AUD|JPY|[$€£¥])\s*)?[+−-]?\d[\d,]*(?:\.\d+)?"
_UNIT = (
    r"(?:%|(?:percent(?:age points?)?|million|billion|thousand|USD|EUR|GBP|CAD|AUD|JPY|"
    r"kg|g|km|mg|cm|mm|m²|m³|km²|miles?|acres?|hectares?|dollars?|pounds?|hours?|days?|months?|years?|"
    r"workers?|people|patients?|participants?|sites?|units?|liters?|kWh)\b)"
)
_NUMBER = re.compile(
    rf"{_AMOUNT}(?:\s*(?:–|—|-|to)\s*{_AMOUNT})?(?:\s*{_UNIT}){{0,3}}"
    r"(?:\s*(?:/|\bper\b|\bout of\b)\s*(?:\d[\d,]*\s*)?[\w²³-]+)?"
    r"(?:\s+(?:annually|weekly|daily|monthly|yearly))?",
    re.I,
)
_PERIOD = re.compile(r"\b(?:annual(?:ly)?|weekly|lifetime|daily|monthly|quarterly|yearly)\b", re.I)
_CAUSE = re.compile(
    r"\b(?:caus(?:e[ds]?|ing)|leads? to|led to|resulted in|because of|prevents?)\b",
    re.I,
)
_DENIED_CONCLUSION = re.compile(
    r"\b(?:do|does|did) not (?:establish|demonstrate|prove|show|imply|confirm)\b"
    r"(?:(?!\b(?:and|but|however|yet|nevertheless)\b)[^.!?;]){0,160}",
    re.I,
)
_DENIED_EVIDENCE = re.compile(
    r"\bnot (?:evidence|proof) that\b"
    r"(?:(?!\b(?:and|but|however|yet|nevertheless)\b)[^.!?;]){0,160}",
    re.I,
)
_EXPLICIT_PROJECTION = re.compile(
    r"\b(?:projected (?:effects|outcomes|results|deaths|impacts)|"
    r"(?:study|model|simulation) projects|"
    r"(?:for|in|under) (?:a|the|this) (?:modeled|modelled|simulated|hypothetical) scenario)\b",
    re.I,
)
_PROJECT = re.compile(r"\b(?:project\w*|forecast\w*|estimated|expected|predicted)\b", re.I)
_REPORT = re.compile(r"\b(?:reports?|reported|according to|attributed to)\b", re.I)
_CAUSAL_DENIAL = re.compile(
    r"\b(?:does not|do not|did not|cannot|can not|could not|doesn't|didn't)\s+"
    r"(?:establish|demonstrate|prove|show|imply|infer|cause)|"
    r"\b(?:no|insufficient|limited)\s+(?:evidence (?:of|for|that)|causal evidence)|"
    r"\b(?:not|non)[ -]causal\b|\b(?:association|correlation) (?:does not|cannot)\b",
    re.I,
)
_NAMED_REPORT = re.compile(
    r"\b(?:[Aa]ccording to|[Aa]ttributed to)\s+([A-Z][a-z]+)\b|"
    r"\b([A-Z][a-z]+)(?: et al\.)?\s+(?:reports?|reported)\b"
)
_UNIVERSAL_SCOPE = re.compile(
    r"\b(?:all (?:people|populations|countries|settings|contexts)|everyone|everywhere|"
    r"universally|always|without exception)\b",
    re.I,
)
_SCOPE_LIMIT = re.compile(
    r"\b(?:only (?:in|among|for|within|applies|included)|limited to|restricted to|"
    r"cannot be generali[sz]ed|not generali[sz]able|single (?:site|population|country))\b",
    re.I,
)


def contextual_text(c: Candidate) -> str | None:
    quote = c.contextual_in_primary or next((q for q in c.quotes if q.role == "contextual"), None)
    return quote.location.text if quote and quote.location else None


def normalize_limitations(c: Candidate, limitations: tuple[str, ...]) -> tuple[str, ...]:
    """Unwrap only an intact quotation with a recognized, non-semantic label."""
    quote = contextual_text(c)
    if not quote:
        return limitations
    wrappers = (("", ""), ('"', '"'), ("“", "”"), ("'", "'"), ("‘", "’"))
    labels = (
        "",
        "Context: ",
        "Limitation: ",
        "Limitations: ",
        "Caveat: ",
        "Contextual quote: ",
    )
    allowed = {label + left + quote + right for label in labels for left, right in wrappers}
    return tuple(quote if entry.strip() in allowed else entry for entry in limitations)


def numbers(text: str) -> tuple[str, ...]:
    return tuple(m.group().rstrip(",") for m in _NUMBER.finditer(text))


def unsafe(
    c: Candidate,
    a: Assessment,
    *,
    source_author: str | None = None,
    document_titles: frozenset[str] = frozenset(),
) -> str | None:
    review = a.review
    if not review or review.basis not in {"outcome", "attributed"}:
        return "ineligible_basis"
    if a.axes.evidence_quality < 2:
        return "low_quality"
    if review.claim_fit < 2:
        return "low_fit"
    if (review.claim_fit == 2 or c.material or a.relationship in {"qualifies", "unresolved"}) and (
        not (
            statement_has_required_qualification(a.statement)
            or _EXPLICIT_PROJECTION.search(a.statement)
        )
    ):
        return "qualification_required"
    if c.material:
        if a.verification == "v2":
            quote = contextual_text(c)
            if not quote or quote not in a.limitations:
                return "missing_qualification"
        elif not any(q.role == "contextual" and q.location.text in a.limitations for q in c.quotes):
            return "missing_qualification"
    primary = next(q.location.text for q in c.quotes if q.role == "primary")
    external_pointers = any(
        p.kind != "title" or p.literal not in document_titles for p in c.pointers
    )
    if (external_pointers or review.basis == "attributed" or _REPORT.search(primary)) and (
        review.basis != "attributed"
        or not _REPORT.search(a.statement)
        or re.search(r"\b(?:verified|confirmed original)\b", a.statement, re.I)
    ):
        return "unverified_attribution"
    # A denial of a causal conclusion is not itself a causal assertion.
    asserted_statement = _DENIED_CONCLUSION.sub("", a.statement)
    if document_titles:
        asserted_statement = _DENIED_EVIDENCE.sub("", asserted_statement)
    if _CAUSE.search(asserted_statement) and (c.key.kind != "causal" or not _CAUSE.search(primary)):
        return "unsupported_causation"
    if a.verification == "v2":
        if _CAUSE.search(asserted_statement) and _CAUSAL_DENIAL.search(primary):
            return "unsupported_causation"
        scope_text = primary + " " + (contextual_text(c) or "")
        if _SCOPE_LIMIT.search(scope_text) and any(
            not re.search(r"\b(?:not|never)\s+$", a.statement[: match.start()], re.I)
            for match in _UNIVERSAL_SCOPE.finditer(a.statement)
        ):
            return "scope_mismatch"
        attribution_text = " ".join(
            (
                primary,
                *(q.location.text for q in c.quotes),
                *(p.literal for p in c.pointers),
                source_author or "",
            )
        )
        if any(
            not re.search(rf"\b{re.escape(first or second)}\b", attribution_text, re.I)
            for first, second in _NAMED_REPORT.findall(a.statement)
            if (first or second).casefold() not in {"the", "this", "study", "research", "authors"}
        ):
            return "unverified_attribution"
    if (c.key.kind == "projected" or _PROJECT.search(primary)) and not _PROJECT.search(a.statement):
        return "projection_lost"
    if (
        re.search(
            r"\b(?:no evidence|lack of evidence|insufficient evidence)\b",
            a.statement,
            re.I,
        )
        and a.relationship == "challenges"
    ):
        return "absence_only"
    if re.search(r"\b(?:we hypothesize|our hypothesis|we predict that)\b", primary, re.I) or any(
        re.fullmatch(r"(?:references|bibliography|works cited)", q.location.section or "", re.I)
        for q in c.quotes
        if q.role == "primary"
    ):
        return "ineligible_basis"
    literals = [q.location.text for q in c.quotes if q.role != "contextual"]
    claimed = numbers(a.statement)
    for quote in c.quotes:
        for context in quote.location.tables:
            if not set(numbers(context.value.value)).intersection(claimed):
                continue
            # A table interpretation must name the actual row and the exact column
            # labels. A detached number cannot advertise an invented association.
            labels = [context.row_label.value, *(h.value for h in context.headers)]
            if any(label.casefold() not in a.statement.casefold() for label in labels):
                return "table_association"
            if any(note not in a.limitations for _, _, note in quote.location.table_labels):
                return "table_qualification"
            literals.extend(labels)
    values = {n for text in literals for n in numbers(text)}
    if any(n not in values for n in claimed):
        return "numeric_mismatch"
    if not set(_PERIOD.findall(a.statement.lower())) <= {
        p for text in literals for p in _PERIOD.findall(text.lower())
    }:
        return "period_mismatch"
    return None


class FindingPolicy:
    def __init__(self, assignment: Assignment, extraction: Extraction) -> None:
        self.view = Occurrences(assignment)
        extraction.check_input(assignment)
        self.candidates = dict(zip(extraction.finding_ids, extraction.candidates, strict=True))
        self.owner = extraction.assignment_sha256

    def document_titles(self, candidate: Candidate) -> frozenset[str]:
        if self.view.assignment.admission_policy != "front_matter_v1":
            return frozenset()
        primary = next(q.location for q in candidate.quotes if q.role == "primary")
        snapshot = self.view.snapshot
        titles = set()
        for pointer in candidate.pointers:
            if pointer.kind != "title":
                continue
            passage = self.view.selected.get(pointer.sentence_id)
            if not passage:
                continue
            block = snapshot.mapping.region(passage.start, passage.end)
            if block.kind != "heading" or block.start >= 4096 or block.end >= primary.start:
                continue
            heading = snapshot.normalized_text[block.start : block.end].strip()
            heading = re.sub(r"^Title:\s*", "", heading, flags=re.I)
            if heading.casefold() == pointer.literal.strip().casefold():
                titles.add(pointer.literal)
        return frozenset(titles)

    def decide(self, assessment: Assessment) -> Admission | Withheld:
        a = Assessment.model_validate(assessment)
        fid = a.finding_id
        c = self.candidates.get(fid)
        if not c:
            return Withheld(state="rejected", finding_id=fid, reason="foreign_finding")
        try:
            self.view.verify(c)
            reason = unsafe(
                c,
                a,
                source_author=self.view.snapshot.mapping.author,
                document_titles=self.document_titles(c),
            )
        except ValueError:
            reason = "unsafe_occurrence"
        if reason:
            return Withheld(state="rejected", finding_id=fid, reason=reason, assessment=a)
        pair = interpret_score_pair(a.axes.evidence_quality, a.review.claim_fit)
        binding = digest(f"v3-admission-v1/{self.owner}/{fingerprint(c)}/{fingerprint(a)}")
        return Admission(
            state="admitted",
            assessment=a,
            placement=pair.placement.value,
            ledger_id=uuid5(self.view.assignment.source.source_id, fid),
            binding=binding,
        )

    def revalidate(self, item: Admission) -> Admission | Withheld:
        try:
            result = self.decide(item.assessment)
            if result == item or isinstance(result, Withheld):
                return result
        except ValueError:
            pass
        return Withheld(state="rejected", finding_id=item.finding_id, reason="binding_mismatch")
