"""Source selection protects previous ownership and avoids reassessment."""

from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_budget import owner, pair, work
from test_v3_handoffs import NOW, sample

from researchassistant.agents.v3_selection import select_v3_sources
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.storage.v3_transactions import append


def test_frontier_selection_only_when_competing_and_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from test_v3_budget import Adapter

    from researchassistant.agents import v3_selection
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )

    with owner(tmp_path / "frontier.db") as budget:
        direction = budget.run.settings.directions.enabled_directions[0]
        candidates = tuple(
            ScoutCandidate(
                item_id=uuid4(), direction=direction, source_url=f"https://example.org/{i}"
            )
            for i in range(2)
        )

        class Selector(Adapter):
            def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
                self.sends += 1
                return V2SourceSelectionModelOutput(
                    recommendations=(
                        V2SourceSelectionRecommendation(
                            source_id=candidates[1].item_id, rationale="More direct"
                        ),
                    )
                )

        provider = Selector(budget)
        steps = tuple(pair(budget) for _ in candidates)
        action = uuid4()
        args = dict(
            action_id=action,
            round_number=6,
            candidates=candidates,
            gaps=(),
            steps=steps,
            provider=provider,
        )
        original_capacity = v3_selection.frontier_capacity
        monkeypatch.setattr(v3_selection, "frontier_capacity", lambda b, groups: len(groups))
        assert v3_selection.prioritize_frontier(budget, **args) == tuple(
            c.item_id for c in candidates
        )
        assert provider.sends == 0
        monkeypatch.setattr(
            v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups))
        )
        expected = (candidates[1].item_id, candidates[0].item_id)
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert provider.sends == 1
        monkeypatch.setattr(v3_selection, "frontier_capacity", original_capacity)


def test_all_fit_hold_then_refill_skips_owned_and_mirror(tmp_path: Path) -> None:
    with owner(tmp_path / "selection.db") as budget:
        history, first, _ = sample(budget.run)
        _, mirror, _ = sample(budget.run)
        # Reuse the same action origins while keeping a separate source identity.
        mirror = mirror.model_copy(update={"origin_ids": first.origin_ids})
        for event in (*history.gaps, *history.actions, first, mirror):
            append(budget.path, budget.run, event, NOW)
        p1 = pair(budget, first.source.source_id)
        p2 = pair(budget, mirror.source.source_id)
        selector = work(budget, LLMStage.SOURCE_SELECTION)
        plan_id = uuid4()
        batch = select_v3_sources(
            budget, plan_id=plan_id, ordered=((first, *p1), (mirror, *p2)), selector=selector
        )
        assert batch.eligible == (first.source.source_id,)
        assert batch.mirrors == (mirror.source.source_id,)
        assert batch.decision.hold
        assert tuple(q.work for q in batch.decision.hold.quotes) == p1
        replay = select_v3_sources(
            budget, plan_id=plan_id, ordered=((first, *p1), (mirror, *p2)), selector=selector
        )
        assert replay.decision.replayed and replay.decision.hold == batch.decision.hold
        refill = select_v3_sources(
            budget, plan_id=uuid4(), ordered=((first, *p1), (mirror, *p2)), selector=selector
        )
        assert refill.already_owned == (first.source.source_id,)
        assert refill.mirrors == (mirror.source.source_id,)
        assert refill.decision.hold is None


def test_rejects_changed_assignment_and_round(tmp_path: Path) -> None:
    with owner(tmp_path / "selection.db") as budget:
        history, assignment, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions, assignment):
            append(budget.path, budget.run, event, NOW)
        extraction, analyst = pair(budget, assignment.source.source_id)
        selector = work(budget, LLMStage.SOURCE_SELECTION)
        changed = assignment.model_copy(update={"finding_limit": 3})
        with pytest.raises(ValueError, match="saved assignment"):
            select_v3_sources(
                budget,
                plan_id=uuid4(),
                ordered=((changed, extraction, analyst),),
                selector=selector,
            )
        wrong = extraction.model_copy(update={"round_number": 1})
        with pytest.raises(ValueError, match="work does not belong"):
            select_v3_sources(
                budget, plan_id=uuid4(), ordered=((assignment, wrong, analyst),), selector=selector
            )
