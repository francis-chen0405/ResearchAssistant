"""Offline collection-window and physical replay regression."""

from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_coordinator import Roles, capacity, opportunities, settings
from test_v3_handoffs import NOW

from researchassistant.common.retrieval import retrieval_settings
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_settings import V3Setting
from researchassistant.contracts.v3_transition import ActionDone, OpenRound, SearchAction
from researchassistant.providers.config import ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.research.v2_orchestrator import _v3_budget_scope, _v3_round_scope
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.research.v3_pages import PageResult


@contextmanager
def collection_session(
    path: Path,
    run_id: UUID,
    *,
    claim_fit: bool = False,
    parallel: bool = False,
    capture_limit: int | None = None,
) -> Iterator[RoundCoordinator]:
    config = settings()
    if capture_limit is not None:
        limits = tuple(
            b.model_copy(update={"max_requests": capture_limit})
            for b in config.budgets.acquisition_budgets
        )
        config = config.model_copy(
            update={"budgets": config.budgets.model_copy(update={"acquisition_budgets": limits})}
        )
    permission = next(p for p in config.providers if p.provider == "exa").model_copy(
        update={"mode": "provider_default", "request_limit": 12}
    )
    budget = next(p for p in config.budgets.provider_budgets if p.provider == "exa").model_copy(
        update={"max_requests": 12}
    )
    config = config.model_copy(
        update={
            "providers": (permission,),
            "directions": ResearchDirections(),
            "local_retrieval": retrieval_settings(False),
            "expansion_permissions": config.expansion_permissions.model_copy(
                update={"citation_providers": ()}
            ),
            "budgets": config.budgets.model_copy(update={"provider_budgets": (budget,)}),
            "ranking": (
                V3Setting(name="discovery.collection_v1", value=True),
                V3Setting(name="discovery.exa.normalized_v1", value=True),
                *((V3Setting(name="scout.claim_fit_v1", value=True),) if claim_fit else ()),
                *((V3Setting(name="source.parallel_v1", value=True),) if parallel else ()),
            ),
        }
    )
    routing = V2RoutingConfig.from_environment(
        {"LUNA_API_KEY": "fake"},
        repository_revision="fixture",
        stage_models=V3StageModelSelections(),
    )
    with _v3_budget_scope(path, run_id, "Exact Claim", config, lambda: NOW, routing) as budget:
        roles = Roles(budget)
        with _v3_round_scope(
            budget, planner=roles, director=roles, search=roles, opportunities=opportunities
        ) as owner:
            yield owner


def test_collection_freezes_planned_order_and_late_pages_on_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, run_id = tmp_path / "collection.db", uuid4()
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": "https://example.org/" + str(len(calls)), "title": "Study"}],
            },
        )

    adapter = ExaSearchAdapter(
        ExaConfig(api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(respond), base_url="https://api.exa.ai"),
    )
    with collection_session(path, run_id) as owner:
        c = capacity(owner.budget, 1).model_copy(update={"available": 60})
        opened = owner.advance(c).result()
        assert len(opened.searches) == 2
        for search in reversed(opened.searches):
            owner.page(search, adapter).result()
        late = opened.searches[1].action.action_id
        original = owner.pages[late]
        owner.pages[late] = Future()
        monkeypatch.setattr(
            "researchassistant.research.v3_coordinator.DISCOVERY_COLLECTION_SECONDS", 0
        )
        assert owner._collect_ready(opened.searches, {}, {})[1]
        window = owner.director.checkpoint().windows[0]
        assert window.included == (opened.searches[0].action.action_id,)
        assert window.late == (late,)
        owner.pages[late] = original
        windows = {(1, window.direction): window}
        _, changed = owner._collect_ready(opened.searches, windows, {})
        assert changed  # The late page is closed without entering the shortlist.
        group, changed = owner._collect_ready(opened.searches[:1], windows, {})
        assert not changed and tuple(s.action.action_id for s, _ in group) == window.included
    with collection_session(path, run_id) as owner:
        opened = next(e for e in owner.director.checkpoint().rounds if hasattr(e, "searches"))
        window = owner.director.checkpoint().windows[0]
        for search in opened.searches:
            if search.action.action_id in window.included:
                owner.page(search, adapter).result()
        assert len(calls) == 2


def test_joint_scout_replays_the_same_pool_without_new_requests(tmp_path: Path) -> None:
    path, run_id = tmp_path / "joint.db", uuid4()
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": f"https://example.org/{len(calls)}", "title": "Study"}],
            },
        )

    adapter = ExaSearchAdapter(
        ExaConfig(api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(respond), base_url="https://api.exa.ai"),
    )
    plans = []
    for _ in range(2):
        with collection_session(path, run_id) as owner:
            opened = next(
                (e for e in owner.director.checkpoint().rounds if hasattr(e, "searches")), None
            )
            if opened is None:
                opened = owner.advance(
                    capacity(owner.budget, 1).model_copy(update={"available": 60})
                ).result()
            for search in reversed(opened.searches):
                owner.page(search, adapter).result()
            if not owner.director.checkpoint().windows:
                assert owner._collect_ready(opened.searches, {}, {})[1]
            window = owner.director.checkpoint().windows[0]
            group, changed = owner._collect_ready(
                opened.searches, {(1, window.direction): window}, {}
            )
            assert not changed and len(group) == 2
            work = owner.prepare_scout_pages(group, capacity=60)
            plans.append(work.plan)
            assert {
                c.query_id for req in work.requests for c in req.input_artifact.query_context
            } == {search.action.action_id for search, _ in group}
            from researchassistant.storage.v3_metrics import discovery_provider_metrics

            counts = discovery_provider_metrics(owner.director.checkpoint())
            assert counts[0].provider == "exa" and counts[0].unique_works == 2
    assert plans[0] == plans[1]
    assert len(plans[0].metadata) == 2
    assert len(calls) == 2


def test_linked_work_cannot_exceed_shared_usable_target(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from researchassistant.research.v3_source_flow import SourceFlow

    direction = ResearchDirections().enabled_directions[0]
    action = SimpleNamespace(action_id=uuid4(), round_number=1, direction=direction)
    pursuit = SimpleNamespace(status="accepted", action=action, target=None)
    state = SimpleNamespace(
        pursuits=(pursuit,),
        history=SimpleNamespace(actions=(action,)),
        rounds=(),
        assignments=tuple(
            SimpleNamespace(
                round_number=1, direction=direction, source=SimpleNamespace(source_id=uuid4())
            )
            for _ in range(5)
        ),
    )
    monkeypatch.setattr(
        "researchassistant.research.v3_source_flow.journal.read_checkpoint", lambda *_: state
    )
    finished = []
    flow = SourceFlow.__new__(SourceFlow)
    flow.owner = SimpleNamespace(
        budget=SimpleNamespace(
            path="unused",
            run=SimpleNamespace(
                run_id=uuid4(),
                settings=SimpleNamespace(
                    thresholds=(
                        SimpleNamespace(name="policy.sources_per_direction_per_round", value=5),
                    )
                ),
            ),
        ),
        complete=finished.append,
    )
    flow._existing_source = lambda _: None
    assert flow.process_link(pursuit) == ()
    assert finished[0].outcome == "quota"


def test_driver_completes_joint_collection_atomically(tmp_path: Path) -> None:
    calls, groups = [], []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": f"https://example.org/{len(calls)}", "title": "Study"}],
            },
        )

    adapter = ExaSearchAdapter(
        ExaConfig(api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(respond), base_url="https://api.exa.ai"),
    )
    with collection_session(tmp_path / "driver.db", uuid4()) as owner:

        def process(pages: tuple[tuple[SearchAction, PageResult], ...]) -> ActionDone:
            groups.append(pages)
            owner.prepare_scout_pages(pages, capacity=60)
            owner.stop("no_path", "Fixture complete")
            return ActionDone(action_id=pages[0][0].action.action_id, outcome="empty")

        def legacy(*_: object) -> ActionDone:
            raise AssertionError("joint collection expected")

        result = owner.drive(
            lambda cp: capacity(
                owner.budget, sum(isinstance(e, OpenRound) for e in cp.rounds) + 1
            ).model_copy(update={"available": 60}),
            {DiscoveryProvider.EXA: adapter},
            legacy,
            process_pages=process,
        )
        assert result is not None
        assert len(groups) == 1 and len(groups[0]) == 2
        assert len(calls) == 2
        assert sum(isinstance(e, ActionDone) for e in owner.director.checkpoint().rounds) == 2
