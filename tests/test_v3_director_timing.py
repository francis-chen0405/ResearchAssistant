from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_budget import owner
from test_v3_director import Slow, gap
from test_v3_handoffs import NOW

from researchassistant.agents.v3_director import Director, trigger
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_director import Opportunities, ReviewIntent


def test_first_five_after_early_review_obeys_cooldown(tmp_path: Path) -> None:
    current = Opportunities(round_number=1, started=True, productive=True, promising=1)
    with owner(tmp_path / "milestone.db") as budget:
        provider = Slow(budget, gap(budget))
        provider.resume.set()
        director = Director(budget, provider, lambda _: current)
        try:
            assert director.update().result(5).authorization
            intent = next(e for e in director.checkpoint().reviews if isinstance(e, ReviewIntent))
            ids = tuple(uuid4() for _ in range(5))
            routine = current.model_copy(update={"promising": 5})
            early = intent.model_copy(
                update={"sources": ids[:4], "opportunity": fingerprint(routine)}
            )
            assert (
                trigger(NOW + timedelta(seconds=19), routine, ids, early.material, early, NOW, True)
                is None
            )
            assert (
                trigger(NOW + timedelta(seconds=20), routine, ids, early.material, early, NOW, True)
                == "five"
            )
        finally:
            director.close()


@pytest.mark.parametrize("change", ["closed", "disabled", "budget", "material"])
def test_queued_director_does_not_send_stale_review(
    tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.agents import v3_director as module
    from researchassistant.contracts.v3_common import digest

    with owner(tmp_path / "queued.db") as budget:
        g = gap(budget)
        current = Opportunities(round_number=1, started=True, productive=True, promising=1)
        provider = Slow(budget, g)
        director = Director(budget, provider, lambda _: current)
        try:
            with ExitStack() as slots:
                for i in range(10):
                    slots.enter_context(budget.scheduler.model_slot("analyst", str(i)))
                job = director.update()
                with budget.scheduler.condition:
                    assert budget.scheduler.condition.wait_for(
                        lambda: budget.scheduler.model_waiting("research_director") == 1,
                        timeout=5,
                    )
                if change == "closed":
                    current = current.model_copy(update={"closed": (g.gap_id,)})
                elif change == "disabled":
                    current = current.model_copy(update={"productive": False})
                elif change == "budget":
                    current = current.model_copy(update={"affordable": False})
                else:
                    monkeypatch.setattr(module, "material_key", lambda _: digest("new evidence"))
            result = job.result(5)
            assert result.rejected == ("budget" if change == "budget" else "stale")
            assert provider.sends == 0
            assert not director.checkpoint().budget.starts
        finally:
            director.close()


def test_followup_waits_for_pending_evidence(tmp_path: Path) -> None:
    from test_v3_coordinator import capacity, next_round, session

    with session(tmp_path / "pending.db", uuid4()) as (owner, _):
        next_round(owner, 1)
        current = Opportunities(
            round_number=1, started=True, productive=True, promising=0, pending=("source/pending",)
        )
        owner.director.opportunities = lambda _: current
        review = owner.advance(capacity(owner.budget, 2))
        assert review and review.result(5).authorization
        assert owner.advance(lambda _: pytest.fail("premature capacity calculation")) is None
        current = current.model_copy(update={"pending": (), "transition": True})
        followup = owner.advance(capacity(owner.budget, 2))
        assert followup and followup.result(5).number == 2


def test_expired_queued_search_reassesses_with_existing_evidence(tmp_path: Path) -> None:
    from test_v3_coordinator import admit, capacity, next_round, session

    from researchassistant.contracts.v3_director import Invalidation, ReviewResult
    from researchassistant.contracts.v3_transition import OpenRound, Stopping
    from researchassistant.providers.llm import LLMStage

    with session(tmp_path / "expired.db", uuid4()) as (owner, roles):
        opened = next_round(owner, 1)
        admit(owner, opened)
        gap(owner.budget)  # A second question remains open when the first closes.
        before = owner.director.checkpoint()
        assert before.completed_sources and before.settlements
        current = Opportunities(
            round_number=1, started=True, productive=True, promising=0, transition=True
        )
        owner.director.opportunities = lambda _: current
        path = capacity(owner.budget, 2)
        review = owner.advance(path)
        result = review.result(5)
        assert isinstance(result, ReviewResult) and result.authorization
        closed = result.authorization.decision.priorities[0].gap_id
        with ExitStack() as slots:
            for i in range(10):
                slots.enter_context(owner.budget.scheduler.model_slot("analyst", str(i)))
            job = owner.advance(path)
            assert job
            with owner.budget.scheduler.condition:
                assert owner.budget.scheduler.condition.wait_for(
                    lambda: owner.budget.scheduler.model_waiting("search_agent") == 1,
                    timeout=5,
                )
            current = current.model_copy(update={"closed": (closed,)})
        assert job.result(5) is None
        cp = owner.director.checkpoint()
        assert cp.completed_sources == before.completed_sources
        assert any(isinstance(e, Invalidation) for e in cp.reviews)
        assert not any(isinstance(e, Stopping) for e in cp.rounds)
        assert sum(isinstance(e, OpenRound) for e in cp.rounds) == 1
        assert roles.calls[LLMStage.SEARCH_AGENT] == 0

        # The changed frontier can trigger a fresh review, but it cannot
        # reuse the expired authorization or include its newly closed gap.
        again = owner.advance(path)
        assert again
        refreshed = again.result(5)
        assert isinstance(refreshed, ReviewResult) and refreshed.authorization
        assert refreshed.authorization.review_id != result.authorization.review_id
        assert closed not in {p.gap_id for p in refreshed.authorization.decision.priorities}
        assert roles.calls[LLMStage.SEARCH_AGENT] == 0

        opened = owner.advance(path).result(5)
        assert opened.review_id == refreshed.authorization.review_id
        assert roles.calls[LLMStage.SEARCH_AGENT] == 1


def test_expiry_after_page_reservation_keeps_owners_distinct(tmp_path: Path) -> None:
    from test_v3_coordinator import capacity, next_round, opportunities, session

    from researchassistant.contracts.v3_transition import ActionDone
    from researchassistant.research.v3_capacity import authorized_path_hold
    from researchassistant.storage.v3_checkpoint import Checkpoint

    with session(tmp_path / "reserved.db", uuid4()) as (owner, _):
        first = next_round(owner, 1)
        owner.complete(ActionDone(action_id=first.searches[0].action.action_id, outcome="empty"))
        path = capacity(owner.budget, 2)
        gap(owner.budget)
        auth = owner.advance(path).result(5).authorization
        stale = set()

        def frontier(cp: Checkpoint) -> Opportunities:
            hold = authorized_path_hold(cp, 2)
            if hold and not stale and not any(q.work.stage == "search_agent" for q in hold.quotes):
                stale.add(hold.plan_id)
            closed = (auth.decision.priorities[0].gap_id,) if stale else ()
            return opportunities(cp).model_copy(update={"closed": closed})

        owner.director.opportunities = frontier
        assert owner.advance(path).result(5) is None and stale
        updated = owner.advance(path).result(5).authorization
        opened = owner.advance(path).result(5)
        assert opened.plan_id not in stale and opened.review_id == updated.review_id
        assert not any(
            s.action.proposal.gap_ids[0] in frontier(owner.director.checkpoint()).closed
            for s in opened.searches
        )
