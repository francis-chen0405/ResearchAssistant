"""Offline checks for the shared discovery shortlist and work aliases."""

from uuid import UUID

from test_metadata_ranking import _item
from test_query_compiler import _query, _v3_query

from researchassistant.agents.v2_discovery import _scout_ids, cluster_discovery_items
from researchassistant.agents.v3_discovery import _cluster_targets, _fuse
from researchassistant.contracts.discovery_v2 import V2MetadataDiscoveryPolicy
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.query_compiler import compile_query, validate_compiled_action
from researchassistant.contracts.research_discovery import NormalizedDiscoveryItem
from researchassistant.research.metadata_ranking import rank_metadata


def test_joint_shortlist_uses_later_results_and_is_order_independent() -> None:
    first = tuple(
        _item(i, provider=DiscoveryProvider.EXA, title="General transportation discussion")
        for i in range(5)
    )
    others = tuple(
        _item(
            i,
            provider=(
                DiscoveryProvider.OPENALEX,
                DiscoveryProvider.PUBMED,
                DiscoveryProvider.BRAVE,
                DiscoveryProvider.SERPER_SCHOLAR,
            )[i % 4],
            title="General transportation discussion",
        )
        for i in range(5, 59)
    )
    strong = others[-1].model_copy(
        update={
            "title": "Camera enforcement reduces traffic injuries randomized controlled trial",
            "abstract": "Camera enforcement reduces traffic injuries in a controlled trial.",
            "provider_rank": 8,
        }
    )
    pool = (*first, *others[:-1], strong)

    def shortlist(items: tuple[NormalizedDiscoveryItem, ...]) -> tuple[UUID, ...]:
        ranks = rank_metadata(
            items,
            exact_claim="Camera enforcement reduces traffic injuries",
            policy=V2MetadataDiscoveryPolicy(),
        )
        return _scout_ids(_fuse(ranks, items), 5, True)

    assert shortlist(pool) == shortlist(tuple(reversed(pool)))
    assert strong.item_id in shortlist(pool)


def test_shared_doi_preserves_locations_and_one_work_vote() -> None:
    a = _item(0, doi="10.1234/example", provider=DiscoveryProvider.EXA)
    b = _item(1, doi="10.1234/example", provider=DiscoveryProvider.OPENALEX)
    clusters = cluster_discovery_items(
        (a, b), include_provider_locations=True, require_identity=True, strong_bibliographic=True
    )
    assert len(clusters) == 1
    targets = dict(_cluster_targets((a, b), clusters))
    assert targets[a.item_id] == targets[b.item_id]
    assert len([x for x in targets[a.item_id].aliases if x.startswith("url:")]) == 2
    ranks = rank_metadata(
        (a, b),
        exact_claim="General article",
        policy=V2MetadataDiscoveryPolicy(),
        clustered_work_keys={a.item_id: "same", b.item_id: "same"},
    )
    assert len(_scout_ids(_fuse(ranks, (a, b)), 5, True)) == 1


def test_exa_publication_and_scholar_query_identity() -> None:
    exa = compile_query(
        _query(DiscoveryProvider.EXA, (("traffic injuries", ()),), purpose="methods")
    )
    assert {p.name: p.value for p in exa.parameters}["category"] == "publication"
    validate_compiled_action(exa)
    scholar = compile_query(_query(DiscoveryProvider.SERPER_SCHOLAR, (("traffic injuries", ()),)))
    assert {p.name for p in scholar.parameters} == {"q"}
    validate_compiled_action(scholar)


def test_lexical_queries_are_concise_and_doi_is_addressed_directly() -> None:
    doi = compile_query(_query(DiscoveryProvider.PUBMED, (("10.1234/example", ()),)))
    assert {p.name: p.value for p in doi.parameters}["term"] == "10.1234/example[doi]"
    long = compile_query(
        _query(
            DiscoveryProvider.PUBMED,
            (("the effects of traffic camera enforcement on urban road safety", ()),),
        )
    )
    assert long.query_text == '("effects traffic camera urban road safety"[tiab])'
    v5 = compile_query(
        _v3_query(
            DiscoveryProvider.PUBMED,
            (("the effects of traffic camera enforcement on urban road safety", ()),),
        ),
        _compiler_version="source-query-compiler-v5",
    )
    for word in ("traffic", "camera", "enforcement", "urban", "road", "safety"):
        assert f'"{word}"[tiab]' in v5.query_text
    assert " OR " not in v5.query_text
    validate_compiled_action(v5)
    validate_compiled_action(doi)
    validate_compiled_action(long)
