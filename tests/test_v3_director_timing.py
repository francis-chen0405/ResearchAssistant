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
