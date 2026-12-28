"""Offline production coordinator event loop and durable restart boundaries."""

from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_v3_coordinator import capacity, next_round, session

from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.v3_director import Opportunities
from researchassistant.contracts.v3_transition import ActionDone, OpenRound, SearchAction
from researchassistant.providers.config import ExaConfig
from researchassistant.providers.exa import ExaSearchAdapter
from researchassistant.providers.llm import LLMStage
from researchassistant.research.v3_pages import PageResult
from researchassistant.storage.v3_checkpoint import Checkpoint


def _adapter(handler: Callable[[httpx.Request], httpx.Response]) -> ExaSearchAdapter:
    return ExaSearchAdapter(
        ExaConfig(api_key=SecretStr("fake")),
        client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.exa.ai"),
    )


def _opportunities(cp: Checkpoint) -> Opportunities:
    n = sum(isinstance(e, OpenRound) for e in cp.rounds)
    done = {e.action_id for e in cp.rounds if isinstance(e, ActionDone)}
    pending = tuple(str(a.action_id) for a in cp.history.actions if a.action_id not in done)
    return Opportunities(
        round_number=n or 1,
        started=bool(n),
        promising=0,
        # Require the first page to settle before this test's follow-up.
        productive=not pending,
        transition=bool(n and not pending),
        pending=pending,
    )


def test_page_frontier_resumes_without_retransport(tmp_path: Path) -> None:
    path, rid = tmp_path / "frontier.db", uuid4()
    calls: list[str] = []

    def search(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "costDollars": {"total": 0.007},
                "results": [{"url": "https://example.org/study", "title": "Study"}],
            },
        )

    with session(path, rid) as (owner, roles):
        owner.director.opportunities = _opportunities

        def interrupt(action: SearchAction, result: PageResult) -> ActionDone:
            assert action.action == result.action
            raise RuntimeError("interrupted between page and frontier settlement")

        with pytest.raises(RuntimeError, match="interrupted between"):
            owner.drive(
                lambda cp: capacity(
                    owner.budget, len([e for e in cp.rounds if isinstance(e, OpenRound)]) + 1
                ),
                {DiscoveryProvider.EXA: _adapter(search)},
                interrupt,
            )
        assert len(calls) == 1
        assert roles.calls == {LLMStage.PLANNER: 1}
        assert not any(isinstance(e, ActionDone) for e in owner.director.checkpoint().rounds)

    with session(path, rid) as (owner, roles):
        owner.director.opportunities = _opportunities
        handled = []

        def complete(action: SearchAction, result: PageResult) -> ActionDone:
            assert action.action == result.action
            handled.append(action.action.round_number)
            return ActionDone(action_id=action.action.action_id, outcome="empty")

        final = owner.drive(
            lambda cp: capacity(
                owner.budget, len([e for e in cp.rounds if isinstance(e, OpenRound)]) + 1
            ),
            {DiscoveryProvider.EXA: _adapter(search)},
            complete,
        )
        assert final is not None and final.reason == "six_rounds"
        assert handled == list(range(1, 7))
        assert len(calls) == 6  # the first physical request was replayed, not sent again
        assert roles.calls == {LLMStage.GAP_ANALYSIS: 5, LLMStage.SEARCH_AGENT: 5}
        cp = owner.director.checkpoint()
        assert not cp.budget.holds and not cp.budget.unresolved
        assert not cp.release


def test_protected_page_does_not_require_funding_another_round(tmp_path: Path) -> None:
    with session(tmp_path / "funded.db", uuid4()) as (owner, _):
        first = next_round(owner, 1)
        owner.director.opportunities = lambda cp: _opportunities(cp).model_copy(
            update={"affordable": False}
        )
        calls = []

        def search(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.007},
                    "results": [{"url": "https://example.org/study", "title": "Study"}],
                },
            )

        assert (
            owner.page(first.searches[0], _adapter(search)).result().action
            == first.searches[0].action
        )
        assert len(calls) == 1
