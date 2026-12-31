"""Passage guidance follows the item in its frozen discovery collection."""

from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from researchassistant.contracts.v3_discovery import QueryContext
from researchassistant.research import v3_source_flow


def test_source_preparation_uses_matching_discovery_item_and_allows_missing_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, other, unrelated = uuid4(), uuid4(), uuid4()
    item, other_item, foreign_item = uuid4(), uuid4(), uuid4()
    concept, other_concept = uuid4(), uuid4()
    context = QueryContext(
        query_id=other,
        conceptual_query_id=concept,
        terms=("exposure", "treatment"),
        comparisons=("controlled trial",),
        measurements=("mortality",),
    )
    other_context = QueryContext(
        query_id=owner,
        conceptual_query_id=other_concept,
        terms=("unrelated term",),
        comparisons=(),
        measurements=(),
    )
    plan = NS(
        owner=owner,
        query_context=((item, context), (other_item, other_context)),
        targets=((item, NS(aliases=("work-a",))), (other_item, NS(aliases=("work-b",)))),
    )
    foreign = NS(
        owner=unrelated,
        query_context=((foreign_item, other_context.model_copy(update={"query_id": unrelated})),),
        targets=((foreign_item, NS(aliases=("work-a",))),),
    )
    state = NS(discovery=(plan, foreign))
    run = NS(run_id=uuid4(), ref=object(), raw_claim="literal claim", settings=NS(directions=()))
    budget = NS(run=run, path="unused")
    flow = v3_source_flow.SourceFlow(NS(budget=budget), None, None, None, None)
    action = NS(action_id=owner, direction="support", round_number=1)
    snapshot = NS(snapshot_id=uuid4(), snapshot_sha256="snapshot")
    result = NS(capture=NS(snapshot=snapshot))
    monkeypatch.setattr(v3_source_flow.journal, "read_checkpoint", lambda *_: state)
    monkeypatch.setattr(v3_source_flow, "SourceRef", lambda **kw: NS(**kw))
    monkeypatch.setattr(v3_source_flow, "V2PreviewRequest", lambda **kw: kw)
    monkeypatch.setattr(v3_source_flow, "discovery_id", lambda *_: uuid4())
    monkeypatch.setattr(v3_source_flow, "build_claim_preview", lambda *_: None)
    monkeypatch.setattr(v3_source_flow, "analyst_template", lambda *_: None)
    monkeypatch.setattr(v3_source_flow, "prepare_source", lambda *args, **kw: (args, kw))

    args, kwargs = flow._prepare(action, "work-a", result)
    assert args[2] == (owner,)
    assert kwargs["terms"] == ("exposure", "treatment")
    assert kwargs["comparisons"] == ("controlled trial",)
    assert kwargs["measurements"] == ("mortality",)
    assert kwargs["query_ids"] == (other,)
    assert kwargs["conceptual_query_ids"] == (concept,)

    # Parallel captures can instead be owned by the actual originating action.
    action.action_id = other
    _, parallel = flow._prepare(action, "work-a", result)
    assert parallel["terms"] == ("exposure", "treatment")
    assert parallel["query_ids"] == (other,)

    # A linked source or historical plan may have no saved query context.
    _, missing = flow._prepare(action, "unrecorded-work", result)
    assert all(
        missing[name] == ()
        for name in ("terms", "comparisons", "measurements", "query_ids", "conceptual_query_ids")
    )


def test_joint_plan_context_follows_real_originating_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from pydantic import SecretStr
    from test_v3_coordinator import capacity
    from test_v3_discovery_collection import collection_session

    from researchassistant.providers.config import ExaConfig
    from researchassistant.providers.exa import ExaSearchAdapter

    count = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": f"https://example.org/{count}", "title": "Study"}],
            },
        )

    with collection_session(tmp_path / "origins.db", uuid4(), parallel=True) as owner:
        opened = owner.advance(
            capacity(owner.budget, 1).model_copy(update={"available": 60})
        ).result()
        with httpx.Client(
            transport=httpx.MockTransport(respond), base_url="https://api.exa.ai"
        ) as client:
            adapter = ExaSearchAdapter(ExaConfig(api_key=SecretStr("fake")), client=client)
            for search in reversed(opened.searches):
                owner.page(search, adapter).result()
        assert owner._collect_ready(opened.searches, {}, {})[1]
        window = owner.director.checkpoint().windows[0]
        group, changed = owner._collect_ready(opened.searches, {(1, window.direction): window}, {})
        assert not changed and len(group) == 2
        work = owner.prepare_scout_pages(group, capacity=60)
        first_action = group[0][0].action
        later_action = group[1][0].action
        assert work.plan.owner == first_action.action_id
        # _page_query uses the action ID as query_id; Phase 03 freezes it per item.
        item, context = next(
            (item, context)
            for item, context in work.plan.query_context
            if context.query_id == later_action.action_id
        )
        work_id = dict(work.plan.targets)[item].aliases[0]
        assert context.conceptual_query_id == group[1][0].compiled.conceptual_query.artifact_id

        snapshot = NS(snapshot_id=uuid4(), snapshot_sha256="snapshot")
        result = NS(capture=NS(snapshot=snapshot))
        flow = v3_source_flow.SourceFlow(owner, None, None, None, None)
        monkeypatch.setattr(v3_source_flow, "SourceRef", lambda **kw: NS(**kw))
        monkeypatch.setattr(v3_source_flow, "V2PreviewRequest", lambda **kw: kw)
        monkeypatch.setattr(v3_source_flow, "build_claim_preview", lambda *_: None)
        monkeypatch.setattr(v3_source_flow, "analyst_template", lambda *_: None)
        monkeypatch.setattr(v3_source_flow, "prepare_source", lambda *args, **kw: (args, kw))

        # Both early and ordinary captures use quote.owner as the action here.
        args, guidance = flow._prepare(later_action, work_id, result)
        assert args[2] == (later_action.action_id,)
        assert guidance["terms"] == context.terms
        assert guidance["measurements"] == context.measurements
        assert guidance["comparisons"] == context.comparisons
        assert guidance["query_ids"] == (later_action.action_id,)
        assert guidance["conceptual_query_ids"] == (context.conceptual_query_id,)
