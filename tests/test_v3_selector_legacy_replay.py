"""A saved selector continues to use its original Scout frontier."""

from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_budget import Adapter, owner, pair

from researchassistant.agents import v3_selection
from researchassistant.contracts.research_discovery import ScoutCandidate
from researchassistant.contracts.research_selection import (
    V2SourceSelectionModelOutput,
    V2SourceSelectionRecommendation,
)
from researchassistant.providers.llm import LLMRequest


def test_saved_retrieve_only_selector_replays_with_maybe_frontier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with owner(tmp_path / "legacy-selector.db") as budget:
        direction = budget.run.settings.directions.enabled_directions[0]
        candidates = tuple(
            ScoutCandidate(
                item_id=uuid4(), direction=direction, source_url=f"https://example.org/{i}"
            )
            for i in range(3)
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
        monkeypatch.setattr(
            v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups))
        )
        args = dict(action_id=uuid4(), round_number=6, gaps=(), provider=provider)
        original = v3_selection.prioritize_frontier(
            budget, **args, candidates=candidates[:2], steps=steps[:2]
        )
        replay = v3_selection.prioritize_frontier(
            budget,
            **args,
            candidates=candidates,
            steps=steps,
            legacy_ids=tuple(c.item_id for c in candidates[:2]),
        )
        assert replay == original == (candidates[1].item_id, candidates[0].item_id)
        assert provider.sends == 1

        # A fresh selector uses all candidates and retains that input on replay.
        args["action_id"] = uuid4()
        expanded = v3_selection.prioritize_frontier(
            budget,
            **args,
            candidates=candidates,
            steps=steps,
            legacy_ids=tuple(c.item_id for c in candidates[:2]),
        )
        assert expanded == (candidates[1].item_id, candidates[0].item_id, candidates[2].item_id)
        assert (
            v3_selection.prioritize_frontier(budget, **args, candidates=candidates, steps=steps)
            == expanded
        )
        assert provider.sends == 2
