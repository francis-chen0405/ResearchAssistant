"""Deterministic provider syntax; concepts are data, never executable operators."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal
from urllib.parse import urlencode

from researchassistant.contracts.discovery_capabilities import get_query_capabilities
from researchassistant.contracts.discovery_v2 import (
    SearchMode,
    V2CompiledQueryAction,
    V2ConceptualQuery,
    V2DiscoveryPolicy,
    V2MetadataDiscoveryPolicy,
    V2SanitizedParameter,
    V3CompiledQueryAction,
    V3ConceptualQuery,
    discovery_hash,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider

QUERY_COMPILER_ID = "source-query-compiler-v4"
V3_QUERY_COMPILER_ID = "source-query-compiler-v5"
RANKED_QUERY_COMPILER_IDS = frozenset({"source-query-compiler-v3", QUERY_COMPILER_ID})
MAX_QUERY_BYTES = 3000
MAX_ENCODED_PARAMETERS = 7500


def _term(value: str) -> str:
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("query concepts cannot contain control or formatting characters")
    if any(char in value for char in ('"', "\\", "[", "]", "{", "}", "<", ">", "|", ":", "(", ")")):
        raise ValueError("query concepts cannot contain executable syntax or reserved characters")
    normalized = " ".join(unicodedata.normalize("NFC", value).split())
    if not normalized or len(normalized) > 180 or len(normalized.split()) > 14:
        raise ValueError("query concept must be a concise bounded phrase")
    if normalized.upper() in {"AND", "OR", "NOT", "ANDNOT"}:
        raise ValueError("a Boolean operator cannot be a concept")
    return normalized


def _phrase(value: str, field: str = "") -> str:
    term = _term(value)
    return f'{field}"{term}"'


def _lexical_atom(value: str, field: str = "", suffix: str = "") -> str:
    """Quote compact phrases; keep every meaningful word of longer concepts searchable."""
    words = [
        word for word in _term(value).split() if word.upper() not in {"AND", "OR", "NOT", "ANDNOT"}
    ]
    if not words:
        raise ValueError("query concept requires searchable words")
    if len(words) <= 4 and len(words) == len(value.split()):
        return f'{field}"{" ".join(words)}"{suffix}'
    # Drop grammatical filler only, never splice unrelated words into a quoted phrase.
    content = [w for w in words if w.casefold() not in {"the", "of", "a", "an", "in", "to"}]
    return "(" + " AND ".join(f'{field}"{word}"{suffix}' for word in content or words) + ")"


def _lexical_groups(groups: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """Keep lexical queries bounded to a few concise concepts and aliases."""
    result = []
    for group in groups[:3]:
        terms = []
        for term in group[:4]:
            words = term.split()
            if len(words) > 6:
                words = [
                    w for w in words if w.casefold() not in {"the", "of", "in", "and", "to", "a"}
                ]
                if len(words) > 6:
                    # Retain trailing qualifiers that distinguish otherwise similar lanes.
                    words = words[:3] + words[-3:]
            shortened = " ".join(words)
            if shortened and shortened.casefold() not in {t.casefold() for t in terms}:
                terms.append(shortened)
        if terms:
            result.append(tuple(terms))
    return result


def conceptual_signature(query: V2ConceptualQuery, mode: SearchMode) -> tuple[object, ...]:
    """Compare executable concepts/mode, ignoring diagnostic and unused metadata."""
    groups = [
        tuple(sorted(_term(term).casefold() for term in (group.concept, *group.synonyms)))
        for group in query.required_concepts
    ]
    if query.purpose == "methods" and query.methods:
        groups.append(tuple(sorted(_term(x).casefold() for x in query.methods)))
    elif query.purpose == "outcomes" and query.outcomes:
        groups.append(tuple(sorted(_term(x).casefold() for x in query.outcomes)))
    elif query.purpose == "gap" and (query.methods or query.outcomes):
        groups.append(
            tuple(sorted({_term(x).casefold() for x in (*query.methods, *query.outcomes)}))
        )
    return (mode, tuple(sorted(groups)))


def compile_query(
    conceptual: V2ConceptualQuery,
    *,
    mode: SearchMode | None = None,
    requested_depth: int = 5,
    policy: V2DiscoveryPolicy | None = None,
    _legacy_syntax: bool = False,
    _single_phrase_syntax: bool = False,
    _compiler_version: Literal[
        "source-query-compiler-v3",
        "source-query-compiler-v4",
        "source-query-compiler-v5",
    ] = QUERY_COMPILER_ID,
) -> V2CompiledQueryAction:
    """Compile a bounded metadata operation, with no implicit mode fallback."""
    if _compiler_version == V3_QUERY_COMPILER_ID and not isinstance(conceptual, V3ConceptualQuery):
        raise ValueError("V3 compilation requires a V3 conceptual query")
    capabilities = get_query_capabilities(conceptual.provider)
    resolved_mode: SearchMode = (
        mode
        if mode is not None
        else "provider_default"
        if conceptual.provider is DiscoveryProvider.EXA
        else "lexical"
    )
    capabilities.require_search(resolved_mode, executable=True)
    resolved_policy = policy or V2MetadataDiscoveryPolicy()
    if isinstance(requested_depth, bool) or not 1 <= requested_depth <= 50:
        raise ValueError("requested query depth must be in 1..50")
    from researchassistant.contracts.discovery_capabilities import (
        effective_metadata_depth,
    )

    depth = effective_metadata_depth(
        requested_depth=requested_depth,
        policy=resolved_policy,
        capabilities=capabilities,
        remaining_requests=resolved_policy.max_pages_per_operation,
        mode=resolved_mode,
    )
    if conceptual.provider is DiscoveryProvider.OPENALEX and resolved_mode == "semantic":
        depth = min(depth, 50)
    groups: list[tuple[str, ...]] = []
    for group in conceptual.required_concepts:
        terms = tuple(_term(x) for x in (group.concept, *group.synonyms))
        if len(terms) > 4:
            raise ValueError("query compiler permits at most three justified aliases per concept")
        if len(terms[0]) <= 4 and terms[0].isupper() and len(terms) == 1:
            raise ValueError("ambiguous acronym-only concept requires a full phrase")
        if len({term.casefold() for term in terms}) != len(terms):
            raise ValueError("normalized aliases must be unique")
        groups.append(terms)
    methods = tuple(_term(x) for x in conceptual.methods)
    outcomes = tuple(_term(x) for x in conceptual.outcomes)
    context_groups: list[tuple[str, tuple[str, ...]]] = []
    # Optional context narrows explicit methods/outcomes and gap lanes; broad lanes retain recall.
    if conceptual.purpose == "methods" and methods:
        context_groups.append(("method", methods))
        groups.append(methods)
    elif conceptual.purpose == "outcomes" and outcomes:
        context_groups.append(("outcome", outcomes))
        groups.append(outcomes)
    elif conceptual.purpose == "gap" and (methods or outcomes):
        alternatives = tuple(dict.fromkeys((*methods, *outcomes)))
        if methods and outcomes:
            label = "method or outcome"
        elif methods:
            label = "method"
        else:
            label = "outcome"
        context_groups.append((label, alternatives))
        groups.append(alternatives)
    provider = conceptual.provider
    known_doi = (
        groups[0][0]
        if _compiler_version in {"source-query-compiler-v4", "source-query-compiler-v5"}
        and len(groups) == 1
        and len(groups[0]) == 1
        and re.fullmatch(r"10\.\d{4,9}/[^\s?#]+", groups[0][0])
        else None
    )
    if (
        _compiler_version in {"source-query-compiler-v4", "source-query-compiler-v5"}
        and provider is not DiscoveryProvider.EXA
        and resolved_mode != "semantic"
    ):
        if _compiler_version == "source-query-compiler-v4":
            groups = _lexical_groups(groups)
        else:
            groups = groups[:3]
    atom = _lexical_atom if _compiler_version == "source-query-compiler-v5" else _phrase
    parameters: dict[str, str | int | bool]
    if provider is DiscoveryProvider.EXA or resolved_mode == "semantic":
        parts = [
            f"{terms[0]}" + (f" (also called {', '.join(terms[1:])})" if len(terms) > 1 else "")
            for terms in groups
        ]
        required_count = len(conceptual.required_concepts)
        optional_parts = [
            f"{label} evidence involving {' or '.join(terms)}" for label, terms in context_groups
        ]
        parts = parts[:required_count] + optional_parts
        if _compiler_version == V3_QUERY_COMPILER_ID and len(parts) > 1:
            # Neutral phrasing leaves the relationship and direction to the supplied terms.
            text = " and ".join(parts[:2])
            if len(parts) > 2:
                text += " in the context of " + ", ".join(parts[2:])
        else:
            text = known_doi or "; ".join(parts)
        if provider is DiscoveryProvider.EXA:
            if (
                _compiler_version == QUERY_COMPILER_ID
                and conceptual.identity_key.startswith("round-1/")
                and not conceptual.identity_key.endswith("/direct_evidence")
                and not known_doi
            ):
                text = f"Institutional reports and alternative terminology concerning {text}"
            parameters = {
                "query": text,
                "type": "auto",
                "numResults": min(depth, capabilities.max_metadata_per_page),
            }
            # Methods searches seek original studies. Broad and outcome searches
            # remain unrestricted so reports and alternative terminology survive.
            publication = (
                conceptual.identity_key.endswith("/direct_evidence")
                if conceptual.identity_key.startswith("round-1/")
                else conceptual.purpose == "methods"
            )
            if publication and _compiler_version in {
                "source-query-compiler-v4",
                "source-query-compiler-v5",
            }:
                parameters["category"] = "publication"
        else:
            parameters = {
                "search.semantic": text,
                "per_page": min(depth, capabilities.max_metadata_per_page),
            }
    elif provider is DiscoveryProvider.ARXIV:
        if (
            conceptual.round_number == 1
            and not _legacy_syntax
            and _compiler_version != V3_QUERY_COMPILER_ID
        ):
            groups = groups[:1]
        text = (
            f"doi:{known_doi}"
            if known_doi
            else " AND ".join(
                "("
                + " OR ".join(atom(term, field) for term in terms for field in ("ti:", "abs:"))
                + ")"
                for terms in groups
            )
        )
        parameters = {
            "search_query": text,
            "start": 0,
            "max_results": min(depth, capabilities.max_metadata_per_page),
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
    elif provider is DiscoveryProvider.PUBMED:
        text = (
            f"{known_doi}[doi]"
            if known_doi
            else " AND ".join(
                "("
                + " OR ".join(
                    (
                        atom(term, suffix="[tiab]")
                        if _compiler_version == "source-query-compiler-v5"
                        else _phrase(term) + "[tiab]"
                    )
                    for term in terms
                )
                + ")"
                for terms in groups
            )
        )
        parameters = {
            "term": text,
            "db": "pubmed",
            "retmax": min(depth, capabilities.max_metadata_per_page),
            "retmode": "json",
            "sort": "relevance",
        }
    elif provider is DiscoveryProvider.OPENALEX:
        text = " AND ".join(
            "(" + " OR ".join(atom(term) for term in terms) + ")" for terms in groups
        )
        parameters = {
            "search": text,
            "per_page": min(depth, capabilities.max_metadata_per_page),
        }
    elif provider is DiscoveryProvider.SERPER_SCHOLAR:
        text = " ".join(
            "(" + " OR ".join(atom(term) for term in terms) + ")"
            if len(terms) > 1
            else atom(terms[0])
            for terms in groups
        )
        parameters = {"q": text}
    elif provider in {DiscoveryProvider.BRAVE, DiscoveryProvider.SERPER} and not _legacy_syntax:
        if _single_phrase_syntax:
            text = " ".join(
                word
                for word in groups[0][0].split()
                if word.upper() not in {"AND", "OR", "NOT", "ANDNOT"}
            )
            if len(groups) > 1:
                text += " " + _phrase(groups[1][0])
        else:
            text = " ".join(
                word
                for terms in groups[:3]
                for word in terms[0].split()
                if word.upper() not in {"AND", "OR", "NOT", "ANDNOT"}
                and not word.startswith(("+", "-"))
            )
            if not text:
                raise ValueError("web query requires plain search terms")
        count_parameter = "count" if provider is DiscoveryProvider.BRAVE else "num"
        parameters = {
            "q": text,
            count_parameter: min(depth, capabilities.max_metadata_per_page),
        }
    elif provider is DiscoveryProvider.BRAVE:
        # Use primary phrases within Brave's 600-character and 75-word bounds.
        phrases: list[str] = []
        for terms in groups:
            remaining_words = 75 - sum(len(phrase.split()) for phrase in phrases)
            remaining_chars = 600 - len(" ".join(phrases)) - bool(phrases) - 2
            remaining_groups = len(groups) - len(phrases)
            words = terms[0].split()[: remaining_words // remaining_groups]
            char_share = (remaining_chars - 3 * (remaining_groups - 1)) // remaining_groups
            while words and len(" ".join(words)) > char_share:
                words.pop()
            if not words:
                raise ValueError("Brave query concept exceeds provider input limit")
            phrases.append(_phrase(" ".join(words)))
        text = " ".join(phrases)
        parameters = {
            "q": text,
            "count": min(depth, capabilities.max_metadata_per_page),
        }
    elif provider in {DiscoveryProvider.SERPSEARCH, DiscoveryProvider.SERPER}:
        text = " ".join(
            "(" + " OR ".join(atom(term) for term in terms) + ")"
            if len(terms) > 1
            else atom(terms[0])
            for terms in groups
        )
        parameters = (
            {"q": text, "num": min(depth, capabilities.max_metadata_per_page)}
            if provider is DiscoveryProvider.SERPER
            else {"query": text, "page": 1, "exact_match": True}
        )
    else:
        raise ValueError(f"unsupported query compiler provider: {provider}")
    if (
        _compiler_version == "source-query-compiler-v5"
        and provider is DiscoveryProvider.BRAVE
        and (len(text) > 600 or len(text.split()) > 75)
    ):
        raise ValueError("Brave query exceeds provider input limit")
    if resolved_mode == "semantic" and len(text) > 2000:
        raise ValueError("semantic query exceeds documented input limit")
    encoded_limit = 3000 if provider is DiscoveryProvider.OPENALEX else MAX_ENCODED_PARAMETERS
    if (
        len(text.encode("utf-8")) > MAX_QUERY_BYTES
        or len(urlencode(parameters).encode("ascii")) > encoded_limit
    ):
        raise ValueError("compiled query or encoded parameter length exceeds request policy")
    identity = discovery_hash(
        (
            str(conceptual.artifact_id),
            resolved_mode,
            text,
            tuple(parameters.items()),
            requested_depth,
            resolved_policy.model_dump_json(),
        )
    )
    key = f"compiled/{identity}"
    action_class = (
        V3CompiledQueryAction
        if isinstance(conceptual, V3ConceptualQuery)
        else V2CompiledQueryAction
    )
    payload = dict(
        run_id=conceptual.run_id,
        artifact_id=discovery_id(conceptual.run_id, action_class.__name__, key),
        identity_key=key,
        conceptual_query=conceptual,
        query_text=text,
        parameters=tuple(V2SanitizedParameter(name=k, value=v) for k, v in parameters.items()),
        mode=resolved_mode,
        requested_depth=requested_depth,
        effective_depth=depth,
        compiler_identity=_compiler_version,
        policy=resolved_policy,
        capabilities=capabilities,
    )
    # Hash exactly the canonical persisted action, before validated construction.
    provisional = action_class.model_construct(**payload, fingerprint="0" * 64)
    payload["fingerprint"] = discovery_hash(provisional.model_dump_without_fingerprint())
    return action_class(**payload)


def validate_compiled_action(action: V2CompiledQueryAction) -> None:
    """Reject forged/stale settings, parameters, syntax, or executable identities."""
    version = (
        action.compiler_identity
        if action.compiler_identity in ("source-query-compiler-v3", "source-query-compiler-v5")
        else QUERY_COMPILER_ID
    )
    expected = compile_query(
        action.conceptual_query,
        mode=action.mode,
        requested_depth=action.requested_depth,
        policy=action.policy,
        _compiler_version=version,
    )
    if (
        action != expected
        and action.compiler_identity != V3_QUERY_COMPILER_ID
        and action.conceptual_query.provider
        in {
            DiscoveryProvider.BRAVE,
            DiscoveryProvider.SERPER,
            DiscoveryProvider.ARXIV,
            DiscoveryProvider.EXA,
        }
    ):
        expected = compile_query(
            action.conceptual_query,
            mode=action.mode,
            requested_depth=action.requested_depth,
            policy=action.policy,
            _legacy_syntax=True,
            _compiler_version=version,
        )
    if (
        action != expected
        and action.compiler_identity != V3_QUERY_COMPILER_ID
        and action.conceptual_query.provider
        in {
            DiscoveryProvider.BRAVE,
            DiscoveryProvider.SERPER,
        }
    ):
        expected = compile_query(
            action.conceptual_query,
            mode=action.mode,
            requested_depth=action.requested_depth,
            policy=action.policy,
            _single_phrase_syntax=True,
            _compiler_version=version,
        )
    if action != expected:
        raise ValueError("compiled query differs from deterministic compiler output")
