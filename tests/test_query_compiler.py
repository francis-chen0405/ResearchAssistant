from __future__ import annotations

from uuid import uuid4

import pytest

from researchassistant.contracts.discovery_v2 import (
    V2ConceptGroup,
    V2ConceptualQuery,
    V2DiscoveryPolicy,
    V3ConceptualQuery,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.research.query_compiler import compile_query, conceptual_signature


def _query(
    provider: DiscoveryProvider,
    concepts: tuple[tuple[str, tuple[str, ...]], ...],
    *,
    purpose: str = "broad",
    methods: tuple[str, ...] = (),
    outcomes: tuple[str, ...] = (),
) -> V2ConceptualQuery:
    run_id = uuid4()
    identity_key = f"query-{uuid4().hex}"
    return V2ConceptualQuery(
        run_id=run_id,
        artifact_id=discovery_id(run_id, "V2ConceptualQuery", identity_key),
        identity_key=identity_key,
        required_concepts=tuple(
            V2ConceptGroup(concept=concept, synonyms=aliases) for concept, aliases in concepts
        ),
        methods=methods,
        outcomes=outcomes,
        purpose=purpose,
        direction=ResearchDirection.SUPPORT,
        provider=provider,
        round_number=1,
        target_gap_ids=("gap-1",) if purpose == "gap" else (),
    )


@pytest.mark.parametrize(
    ("provider", "mode", "concepts", "parameter"),
    [
        (
            DiscoveryProvider.OPENALEX,
            "lexical",
            (("crime prevention", ("violence reduction",)),),
            "search",
        ),
        (
            DiscoveryProvider.OPENALEX,
            "semantic",
            (("crime prevention", ("violence reduction",)),),
            "search.semantic",
        ),
        (
            DiscoveryProvider.ARXIV,
            "lexical",
            (("fairness auditing", ("algorithmic audits",)),),
            "search_query",
        ),
        (DiscoveryProvider.PUBMED, "lexical", (("maternal health", ("pregnancy care",)),), "term"),
        (
            DiscoveryProvider.EXA,
            "provider_default",
            (("school discipline", ("student punishment",)),),
            "query",
        ),
        (
            DiscoveryProvider.SERPSEARCH,
            "lexical",
            (("housing discrimination", ("rental bias",)),),
            "query",
        ),
    ],
)
def test_compiles_supported_provider_modes_to_application_owned_parameters(
    provider: DiscoveryProvider,
    mode: str,
    concepts: tuple[tuple[str, tuple[str, ...]], ...],
    parameter: str,
) -> None:
    action = compile_query(_query(provider, concepts), mode=mode)

    assert action.mode == mode
    assert action.effective_depth == 5
    assert {item.name for item in action.parameters} >= {parameter}
    assert action.query_text
    assert action.capabilities.provider == provider


def test_semantic_openalex_mode_has_a_bounded_depth_and_distinct_parameter() -> None:
    action = compile_query(
        _query(DiscoveryProvider.OPENALEX, (("crime prevention", ()),)),
        mode="semantic",
        requested_depth=50,
        policy=V2DiscoveryPolicy(metadata_depth=50),
    )

    assert action.effective_depth == 50
    assert (
        dict((item.name, item.value) for item in action.parameters)["search.semantic"]
        == action.query_text
    )


@pytest.mark.parametrize(
    ("provider", "mode", "purpose", "methods", "outcomes", "expected"),
    [
        (
            DiscoveryProvider.EXA,
            "provider_default",
            "gap",
            ("randomized trial",),
            ("student attendance",),
            "method or outcome evidence involving randomized trial or student attendance",
        ),
        (
            DiscoveryProvider.OPENALEX,
            "semantic",
            "outcomes",
            (),
            ("mortality", "attendance"),
            "outcome evidence involving mortality or attendance",
        ),
    ],
)
def test_natural_language_modes_preserve_method_and_outcome_roles(
    provider: DiscoveryProvider,
    mode: str,
    purpose: str,
    methods: tuple[str, ...],
    outcomes: tuple[str, ...],
    expected: str,
) -> None:
    action = compile_query(
        _query(
            provider,
            (("school attendance boundaries", ()),),
            purpose=purpose,
            methods=methods,
            outcomes=outcomes,
        ),
        mode=mode,
    )

    assert expected in action.query_text
    assert "also called" not in action.query_text


def test_unicode_phrase_punctuation_is_normalized_and_quoted_as_data() -> None:
    action = compile_query(_query(DiscoveryProvider.PUBMED, (("children’s health—equity", ()),)))

    assert '"children’s health—equity"[tiab]' in action.query_text


@pytest.mark.parametrize(
    "term",
    [
        '"crime" OR prevention',
        "prevention) OR (all:fraud",
        "AND",
        "crime\u202e prevention",
        "x" * 181,
    ],
)
def test_rejects_executable_or_unbounded_concept_text(term: str) -> None:
    query = _query(DiscoveryProvider.ARXIV, ((term, ()),))

    with pytest.raises(ValueError):
        compile_query(query)


def test_rejects_unsupported_provider_mode_before_query_creation() -> None:
    query = _query(DiscoveryProvider.PUBMED, (("maternal health", ()),))

    with pytest.raises(ValueError, match="unsupported search mode"):
        compile_query(query, mode="semantic")
    with pytest.raises(ValueError, match="unsupported search mode"):
        compile_query(query, mode="")


def test_material_signature_ignores_alias_order_but_keeps_substantive_changes() -> None:
    first = _query(
        DiscoveryProvider.OPENALEX,
        (("crime prevention", ("violence reduction", "public safety")),),
    )
    reordered = _query(
        DiscoveryProvider.OPENALEX,
        (("crime prevention", ("public safety", "violence reduction")),),
    )
    changed = _query(
        DiscoveryProvider.OPENALEX,
        (("crime prevention", ("victim services",)),),
    )

    assert conceptual_signature(first, "lexical") == conceptual_signature(reordered, "lexical")
    assert conceptual_signature(first, "lexical") != conceptual_signature(changed, "lexical")


@pytest.mark.parametrize("provider", [DiscoveryProvider.BRAVE, DiscoveryProvider.SERPER])
def test_general_web_queries_use_plain_subject_outcome_and_context(
    provider: DiscoveryProvider,
) -> None:
    query = _query(
        provider,
        (
            ("automated license plate readers", ("ALPR",)),
            ("economic disadvantage", ("poverty",)),
            ("vehicle and traffic enforcement", ()),
            ("surveillance equity", ()),
            ("socioeconomic discrimination", ()),
        ),
        purpose="gap",
        outcomes=("enforcement outcomes",),
    )
    action = compile_query(query)
    assert (
        action.query_text
        == "automated license plate readers economic disadvantage vehicle traffic enforcement"
    )
    assert next(item.value for item in action.parameters if item.name == "q") == action.query_text


def test_arxiv_initial_query_keeps_topic_aliases_without_secondary_constraints() -> None:
    query = _query(
        DiscoveryProvider.ARXIV,
        (("license plate recognition", ("ALPR",)), ("neighborhood poverty", ())),
    )
    action = compile_query(query)
    assert 'ti:"license plate recognition"' in action.query_text
    assert 'abs:"ALPR"' in action.query_text
    assert "poverty" not in action.query_text


@pytest.mark.parametrize("provider", [DiscoveryProvider.BRAVE, DiscoveryProvider.SERPER])
def test_camera_placement_query_reaches_web_provider_unquoted(provider: DiscoveryProvider) -> None:
    query = _query(
        provider,
        (
            ("automated license plate reader", ("ALPR",)),
            ("camera placement", ()),
            ("neighborhood poverty", ()),
        ),
    )
    action = compile_query(query)
    assert next(item.value for item in action.parameters if item.name == "q") == (
        "automated license plate reader camera placement neighborhood poverty"
    )


def _v3_query(
    provider: DiscoveryProvider, concepts: tuple[tuple[str, tuple[str, ...]], ...]
) -> V3ConceptualQuery:

    base = _query(provider, concepts)
    return V3ConceptualQuery(
        **{
            **base.model_dump(),
            "artifact_id": discovery_id(base.run_id, "V3ConceptualQuery", base.identity_key),
        }
    )


@pytest.mark.parametrize(
    "provider",
    [
        DiscoveryProvider.OPENALEX,
        DiscoveryProvider.PUBMED,
        DiscoveryProvider.ARXIV,
        DiscoveryProvider.BRAVE,
    ],
)
def test_v5_long_concept_retains_middle_subject_in_executable_query(
    provider: DiscoveryProvider,
) -> None:
    query = _v3_query(
        provider,
        (("measuring public perceptions of bus safety among low income urban transit riders", ()),),
    )
    action = compile_query(query, _compiler_version="source-query-compiler-v5")
    assert "bus" in action.query_text
    assert "safety" in action.query_text
    assert (
        '"measuring public perceptions of bus safety among low income urban transit riders"'
        not in action.query_text
    )
    assert action.compiler_identity == "source-query-compiler-v5"
    assert compile_query(query).compiler_identity == "source-query-compiler-v4"


def test_v5_bus_actual_and_perceived_queries_remain_distinct_and_replayable() -> None:
    from researchassistant.contracts.query_compiler import validate_compiled_action

    actual = _v3_query(
        DiscoveryProvider.OPENALEX, (("real-time bus arrivals", ()), ("actual waiting time", ()))
    )
    perceived = _v3_query(
        DiscoveryProvider.OPENALEX, (("real-time bus arrivals", ()), ("perceived waiting time", ()))
    )
    actions = [
        compile_query(q, _compiler_version="source-query-compiler-v5") for q in (actual, perceived)
    ]
    assert actions[0].query_text != actions[1].query_text
    assert actions[0].artifact_id != actions[1].artifact_id
    for action in actions:
        validate_compiled_action(action)
        assert '"real-time bus arrivals"' in action.query_text


def test_v5_semantic_query_keeps_natural_phrasing() -> None:
    phrase = "measuring public perceptions of bus safety among low income urban transit riders"
    action = compile_query(
        _v3_query(DiscoveryProvider.OPENALEX, ((phrase, ()),)),
        mode="semantic",
        _compiler_version="source-query-compiler-v5",
    )
    assert action.query_text == phrase


def test_v5_compiles_and_replays_v3_sixth_round() -> None:
    from researchassistant.contracts.discovery_v2 import V3CompiledQueryAction, V3ConceptualQuery
    from researchassistant.contracts.query_compiler import validate_compiled_action

    base = _query(
        DiscoveryProvider.OPENALEX, (("real-time bus arrivals", ()), ("perceived waiting time", ()))
    )
    data = base.model_dump()
    data.update(
        round_number=6,
        artifact_id=discovery_id(base.run_id, "V3ConceptualQuery", base.identity_key),
    )
    query = V3ConceptualQuery(**data)
    action = compile_query(query, _compiler_version="source-query-compiler-v5")
    assert isinstance(action, V3CompiledQueryAction)
    validate_compiled_action(action)


def test_arxiv_first_search_keeps_measured_outcome() -> None:
    query = _v3_query(DiscoveryProvider.ARXIV, (("bus arrivals", ()), ("actual waiting time", ())))
    action = compile_query(query, _compiler_version="source-query-compiler-v5")
    assert 'abs:"actual waiting time"' in action.query_text
    assert 'ti:"bus arrivals"' in action.query_text
