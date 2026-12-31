from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from researchassistant.contracts.v3_discovery import QueryContext
from researchassistant.contracts.v3_passages import PassageQueries


def test_query_context_keeps_generated_guidance_and_identities() -> None:
    query_id, conceptual_id = uuid4(), uuid4()
    context = QueryContext(
        query_id=query_id,
        conceptual_query_id=conceptual_id,
        terms=("exposure", "treatment"),
        comparisons=("controlled trial",),
        measurements=("mortality",),
    )
    assert QueryContext.model_validate_json(context.model_dump_json()) == context
    with pytest.raises(ValidationError):
        QueryContext(
            query_id=query_id,
            conceptual_query_id=conceptual_id,
            terms=("x" * 81,),
            comparisons=(),
            measurements=(),
        )


def test_historical_passage_queries_keep_original_serialized_shape() -> None:
    old = PassageQueries(terms=("term",))
    assert "query_ids" not in old.model_dump()
    assert "conceptual_query_ids" not in old.model_dump()
    query_id, conceptual_id = uuid4(), uuid4()
    new = PassageQueries(
        terms=("term",), query_ids=(query_id,), conceptual_query_ids=(conceptual_id,)
    )
    assert PassageQueries.model_validate_json(new.model_dump_json()) == new


def test_real_v5_bound_and_confirmed_empty_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import test_v3_coordinator as fixtures
    from pydantic import SecretStr

    from researchassistant.contracts.query_compiler import V3_QUERY_COMPILER_ID
    from researchassistant.contracts.search import SearchFailureCode
    from researchassistant.contracts.v3_transition import ActionDone, SearchIntentRecord
    from researchassistant.providers.config import ExaConfig
    from researchassistant.providers.exa import ExaSearchAdapter
    from researchassistant.providers.search import SearchProviderError
    from researchassistant.research.v3_capacity import scout_minimum

    settings = fixtures.settings()
    compiler = settings.compiler.model_copy(
        update={"name": V3_QUERY_COMPILER_ID, "version": V3_QUERY_COMPILER_ID}
    )
    monkeypatch.setattr(
        fixtures, "settings", lambda: settings.model_copy(update={"compiler": compiler})
    )
    with fixtures.session(tmp_path / "empty.db", uuid4()) as (owner, roles):
        template = scout_minimum(owner.budget, owner.director.checkpoint(), 1)
        assert template.size == 1 and template.bound.input_tokens > 1000
        first = fixtures.next_round(owner, 1).searches[0]
        calls = []

        def respond(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json={"costDollars": {"total": 0.007}, "results": []})

        with httpx.Client(
            transport=httpx.MockTransport(respond), base_url="https://api.exa.ai"
        ) as client:
            adapter = ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
            with pytest.raises(SearchProviderError) as caught:
                owner.page(first, adapter).result()
            assert caught.value.code == SearchFailureCode.EMPTY_RESULTS
        owner.complete(ActionDone(action_id=first.action.action_id, outcome="empty"))
        fixtures.next_round(owner, 2)
        brief = next(
            e.brief for e in owner.director.checkpoint().rounds if isinstance(e, SearchIntentRecord)
        )
        assert brief.confirmed_empty == (f"exa: {first.compiled.query_text}",)
        assert len(calls) == 1
