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


def condition_in_statement(context: str, statement: str) -> bool:
    """Match ordered source content, allowing a different introductory wrapper.

    Keep negation, comparisons, scope, units and numeric punctuation intact.
    A bare qualification marker never suffices. When the condition is embedded
    in the result, the leading or trailing clause can move as a unit.
    """

    def tokens(text: str) -> list[str]:
        return re.findall(r"\w+|[^\w\s]", text.casefold().strip().rstrip(".;!?"))

    actual = tokens(statement)

    def contains(span: str) -> bool:
        required = tokens(span)
        return bool(required) and any(
            actual[i : i + len(required)] == required
            for i in range(len(actual) - len(required) + 1)
        )

    if contains(context):
        return True
    # Never discard another sentence or split a decimal while isolating a clause.
    if re.search(r"[.!?]\s+\S", context.strip()):
        return False
    match = re.search(
        r"\b(?:if|unless|only|assuming|assumes?|provided|conditional|under|when|while)\b",
        context,
        re.I,
    )
    if not match:
        return False
    clause = context[match.start() :]
    if not match.start():
        clause = re.split(r",\s+", clause, maxsplit=1)[0]
    # A condition attached to a result must not authorize a different result.
    result = ""
    if not match.start() and "," in context:
        result = context.split(",", 1)[1].strip().rstrip(".;!?")
    elif match.start() and match.group().casefold() in {"if", "provided", "assuming"}:
        result = context[: match.start()].strip().rstrip(", ")
    if result and not contains(result):
        return False
    if contains(clause):
        return True
    # Compare a rephrased conditional by its ordered predicate. Keep exclusive
    # and negative operators distinct and never ignore a changed comparison.
    predicate = re.fullmatch(r"(?:if|provided|assuming)\s+(?:that\s+)?(.+)", clause.strip(), re.I)
    if not predicate:
        return False
    for other in re.finditer(
        r"\b(?:if|provided|assuming)\s+(?:that\s+)?([^,;!?]+)", statement, re.I
    ):
        if tokens(predicate[1]) == tokens(other[1].split(". ", 1)[0]):
            return True
    return False


def numbers(text: str) -> tuple[str, ...]:
    return tuple(m.group().rstrip(",") for m in _NUMBER.finditer(text))


def swapped_number_associations(source: str, statement: str) -> bool:
    """Detect a direct exchange of labels adjacent to two literal values."""
    if len(numbers(statement)) < 2:
        return False

    def anchors(text: str) -> dict[str, set[str]]:
        result = {}
        values = numbers(text)
        if len(values) == 2 and re.search(r"\brespectively\b", text, re.I):
            labels = re.split(r"\s+and\s+", text.partition(values[0])[0].casefold())
            if len(labels) == 2:
                return {
                    value: set(re.findall(r"[a-z]+", label))
                    for value, label in zip(values, labels, strict=True)
                }
        clauses = re.split(r"\s+(?:and|but|while|versus|vs\.?)\s+|[,;]\s+", text.casefold())
        for clause in clauses:
            values = numbers(clause)
            if len(values) == 1:
                result[values[0]] = set(re.findall(r"[a-z]+", clause))
        return result

    original, claimed = anchors(source), anchors(statement)
    shared = original.keys() & claimed.keys()
    return any(
        (original[first] - original[second]) & (claimed[second] - claimed[first])
        and (original[second] - original[first]) & (claimed[first] - claimed[second])
        for first in shared
        for second in shared
        if first != second
    )


def reversed_causation(source: str, statement: str) -> bool:
    """Compare distinct terms on either side of an explicit causal relation."""
    original, claimed = _CAUSE.search(source), _CAUSE.search(statement)
    if not original or not claimed:
        return False

    def sides(text: str, match: re.Match[str]) -> tuple[set[str], set[str]]:
        left = set(re.findall(r"\w+", text[: match.start()].casefold()))
        right = set(re.findall(r"\w+", text[match.end() :].casefold()))
        if match.group().casefold() == "because of":
            return right - left, left - right
        return left - right, right - left

    cause, effect = sides(source, original)
    stated_cause, stated_effect = sides(statement, claimed)
    return bool(cause & stated_effect and effect & stated_cause)


def _reported_speakers(text: str) -> set[str]:
    """Keep full names when supplied, allowing a report to use a surname."""
    names = re.findall(
        r"\b(?:[Aa]ccording to|[Aa]ttributed to)\s+(?:Dr\.\s+)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b"
        r"|\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)(?: et al\.)?\s+(?:reports?|reported)\b",
        text,
    )
    return {
        first or last
        for first, last in names
        if (first or last).casefold() not in {"the", "this", "study", "research", "authors"}
    }


_NAME_PART = r"(?:[A-ZÀ-ÖØ-Þ][^\W\d_]*|[A-Z]\.)"
_PERSON = rf"{_NAME_PART}(?:\s+{_NAME_PART})+"
_SPEAKING = (
    r"(?:reports?|reported|says?|said|forecast(?:s|ed)?|predict(?:s|ed)?|projects?|projected|"
    r"estimates?|estimated|describes?|described|argues?|argued|warns?|warned|writes?|wrote|"
    r"explains?|explained)"
)


def _expert_speakers(text: str) -> set[str]:
    # Names alone do not establish who made a claim. Bind a person to an
    # explicit speaking verb or a possessive forecast in the actual quotation.
    return {
        m.group("name")
        for m in re.finditer(
            rf"(?<!\w)(?P<name>{_PERSON})(?:\s+{_SPEAKING}\b|[’']s\s+(?:forecast|prediction|estimate|projection)\b)",
            text,
        )
    }


def _retains_name(name: str, statement: str) -> bool:
    surname = re.escape(name.split()[-1])
    matches = re.findall(rf"(?<!\w)(?:{_NAME_PART}\s+)*{surname}(?!\w)", statement)
    return bool(matches) and all(m in (name, name.split()[-1]) for m in matches)


def polarity_mismatch(source: str, statement: str) -> bool:
    """Catch literal negation reversals of the same simple outcome assertion."""
    forms = {
        "reduce": "reduce",
        "reduces": "reduce",
        "reduced": "reduce",
        "increase": "increase",
        "increases": "increase",
        "increased": "increase",
        "decrease": "decrease",
        "decreases": "decrease",
        "decreased": "decrease",
        "improve": "improve",
        "improves": "improve",
        "improved": "improve",
    }

    def assertions(text: str) -> set[tuple[tuple[str, ...], bool]]:
        found = set()
        for clause in re.split(r"[.!?;,:]|\b(?:but|however|although|whereas)\b", text.casefold()):
            words = re.findall(r"[^\W_]+", clause)
            if not any(word in forms for word in words):
                continue
            negative = "not" in words
            normalized = tuple(
                forms.get(word, word) for word in words if word not in {"not", "did", "does", "do"}
            )
            found.add((normalized, negative))
        return found

    left, right = assertions(source), assertions(statement)
    if any((words, not negative) in right for words, negative in left):
        return True
    directions = {"increase": 1, "decrease": -1, "reduce": -1}
    for original, original_negative in left:
        for claimed, claimed_negative in right:
            if original_negative or claimed_negative or len(original) != len(claimed):
                continue
            differences = [(a, b) for a, b in zip(original, claimed, strict=True) if a != b]
            if len(differences) == 1:
                a, b = differences[0]
                if a in directions and b in directions and directions[a] != directions[b]:
                    return True
    return False


def unsafe(
    c: Candidate,
    a: Assessment,
    *,
    source_author: str | None = None,
    document_titles: frozenset[str] = frozenset(),
    context_policy: bool = False,
) -> str | None:
    review = a.review
    if not review or review.basis not in (
        {"outcome", "attributed", "expert"} if context_policy else {"outcome", "attributed"}
    ):
        return "ineligible_basis"
    if a.axes.evidence_quality < 2:
        return "low_quality"
    if review.claim_fit < 2:
        return "low_fit"
    if (
        context_policy
        and (c.material or review.claim_fit < 4)
        and a.relationship in {"supports", "challenges"}
    ):
        return "qualification_required"
    if (
        not context_policy
        and (review.claim_fit == 2 or c.material or a.relationship in {"qualifies", "unresolved"})
        and (
            not (
                statement_has_required_qualification(a.statement)
                or _EXPLICIT_PROJECTION.search(a.statement)
            )
        )
    ):
        return "qualification_required"
    if c.material:
        if context_policy:
            quote = contextual_text(c)
            if not quote or not condition_in_statement(quote, a.statement):
                return "missing_qualification"
        elif a.verification == "v2":
            quote = contextual_text(c)
            if not quote or quote not in a.limitations:
                return "missing_qualification"
        elif not any(q.role == "contextual" and q.location.text in a.limitations for q in c.quotes):
            return "missing_qualification"
    primary = next(q.location.text for q in c.quotes if q.role == "primary")
    if context_policy and review.basis == "expert":
        # The assessment must retain a named speaker found in the source itself.
        names = _expert_speakers(primary)
        if source_author and re.search(r"\b(?:I|we|my|our)\b", primary):
            names.add(source_author)
        # A forecast belonging to another named person cannot be reassigned to
        # the person who merely described it.
        if len(names) > 1 and re.search(
            r"[’']s\s+(?:forecast|prediction|estimate|projection)\b", primary, re.I
        ):
            owners = {
                m.group("name")
                for m in re.finditer(
                    rf"(?<!\w)(?P<name>{_PERSON})[’']s\s+(?:forecast|prediction|estimate|projection)\b",
                    primary,
                )
            }
            if not any(_retains_name(name, a.statement) for name in owners):
                return "unverified_attribution"
        if not names or not any(_retains_name(name, a.statement) for name in names):
            return "unverified_attribution"
    if context_policy and re.search(r"\bhypothetical\b", primary, re.I):
        if not re.search(r"\b(?:model(?:ed|led)|simulat(?:ed|ion))\b", primary, re.I):
            return "ineligible_basis"
        if a.relationship in {"supports", "challenges"}:
            return "qualification_required"
    if context_policy:
        for category in (r"hypothetical", r"simulated", r"model(?:ed|led)"):
            if re.search(rf"\b{category}\b", primary, re.I) and not re.search(
                rf"\b{category}\b", a.statement, re.I
            ):
                return "projection_lost"
    external_pointers = any(
        p.kind != "title" or p.literal not in document_titles for p in c.pointers
    )
    if (
        external_pointers
        or review.basis == "attributed"
        or (_REPORT.search(primary) and not (context_policy and review.basis == "expert"))
    ) and (
        review.basis != "attributed"
        or not _REPORT.search(a.statement)
        or re.search(r"\b(?:verified|confirmed original)\b", a.statement, re.I)
    ):
        return "unverified_attribution"
    if context_policy and review.basis == "attributed":
        speakers = _reported_speakers(primary)
        if speakers and (
            not all(_retains_name(name, a.statement) for name in speakers)
            or not _reported_speakers(a.statement)
            <= {part for name in speakers for part in (name, name.split()[-1])}
        ):
            return "unverified_attribution"
    if context_policy and polarity_mismatch(primary, a.statement):
        return "unsupported_polarity"
    # A denial of a causal conclusion is not itself a causal assertion.
    asserted_statement = _DENIED_CONCLUSION.sub("", a.statement)
    if document_titles:
        asserted_statement = _DENIED_EVIDENCE.sub("", asserted_statement)
    if _CAUSE.search(asserted_statement) and (c.key.kind != "causal" or not _CAUSE.search(primary)):
        return "unsupported_causation"
    if context_policy and reversed_causation(primary, asserted_statement):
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
        # A scenario can be expressed entirely in the conditional. Require
        # the actual result and verified condition, never a bare modal word.
        if not (
            context_policy
            and c.material
            and not _PROJECT.search(primary)
            and " ".join(primary.split()).casefold() in " ".join(a.statement.split()).casefold()
        ):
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
    if context_policy and c.material:
        literals.append(contextual_text(c) or "")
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
    if context_policy and swapped_number_associations(primary, a.statement):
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
        if self.view.assignment.admission_policy not in {
            "front_matter_v1",
            "context_v2",
        }:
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
                context_policy=self.view.assignment.admission_policy == "context_v2",
            )
        except ValueError:
            reason = "unsafe_occurrence"
        if reason:
            return Withheld(state="rejected", finding_id=fid, reason=reason, assessment=a)
        if self.view.assignment.admission_policy == "context_v2" and c.material:
            quote = contextual_text(c)
            if quote and quote not in a.limitations:
                a = a.model_copy(update={"limitations": (*a.limitations, quote)})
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
