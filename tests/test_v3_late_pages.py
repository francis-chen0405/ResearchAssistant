"""Six-round query identities retain strict historical decoding."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from researchassistant.agents.v2_discovery import V2DiscoveryResponse, normalize_discovery_responses
from researchassistant.contracts.discovery_v2 import (
    V2ConceptGroup,
    V2ConceptualQuery,
    V3CompiledQueryAction,
    V3ConceptualQuery,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.query_compiler import compile_query
from researchassistant.contracts.research_directions import ResearchDirection, ResearchDirections
from researchassistant.contracts.search import SearchRequest, SearchResult, V3SearchRequest
from researchassistant.contracts.v3_discovery import V3PageQuery


@pytest.mark.parametrize("round_number", [5, 6])
def test_late_round_compiles_and_round_trips(round_number: int) -> None:
    run = uuid4()
    values = dict(
        run_id=run,
        artifact_id=discovery_id(run, "V3ConceptualQuery", "q"),
        identity_key="q",
        required_concepts=(V2ConceptGroup(concept="public health"),),
        purpose="broad",
        direction=ResearchDirection.SUPPORT,
        provider=DiscoveryProvider.EXA,
        round_number=round_number,
    )
    with pytest.raises(ValidationError):
        V2ConceptualQuery(**values)
    concept = V3ConceptualQuery(**values)
    action = compile_query(concept)
    assert isinstance(action, V3CompiledQueryAction)
    request = V3SearchRequest(
        run_id=run,
        provider=DiscoveryProvider.EXA,
        query_text=action.query_text,
        limit=5,
        compiled_query=action,
    )
    with pytest.raises(ValidationError):
        SearchRequest.model_validate_json(request.model_dump_json())
    restored = V3SearchRequest.model_validate_json(request.model_dump_json())
    assert restored == request
    query = V3PageQuery(query_id=uuid4(), compiled_query=action)
    assert query.round_number == round_number
    assert query.query_text == request.query_text

    response = V2DiscoveryResponse(
        query=query,
        results=(SearchResult(original_url="https://example.org/paper", title="Paper"),),
    )
    (item,) = normalize_discovery_responses(
        run_id=run,
        directions=ResearchDirections(),
        responses=(response,),
        discovered_at=datetime.now(UTC),
    )
    assert item.round_number == round_number
    assert item.provenance_chain[0].query_id == query.query_id
