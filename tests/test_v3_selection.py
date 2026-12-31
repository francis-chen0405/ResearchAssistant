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


def test_claim_fit_order_preserves_sparse_and_distinct_leads() -> None:
    from researchassistant.agents.v3_selection import _claim_fit_order, early_read_eligible
    from researchassistant.contracts.research_directions import ResearchDirection
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.v3_discovery import V3ScoutItem

    candidates = tuple(
        ScoutCandidate(item_id=uuid4(), direction=direction, source_url=f"https://example.org/{i}")
        for i, direction in enumerate(
            (
                ResearchDirection.SUPPORT,
                ResearchDirection.SUPPORT,
                ResearchDirection.SUPPORT,
                ResearchDirection.CHALLENGE,
                ResearchDirection.SUPPORT,
            )
        )
    )

    def assessment(index: int, estimate: str) -> V3ScoutItem:
        return V3ScoutItem(
            item_id=candidates[index].item_id,
            decision="retrieve",
            rationale="Claim fit",
            estimate=estimate,
            reference_field="snippet",
            reference_text="A study",
        )

    assessments = {
        candidates[i].item_id: assessment(i, estimate)
        for i, estimate in (
            (0, "narrower_support"),
            (1, "likely_direct_support"),
            (3, "contrary"),
            (4, "likely_direct_support"),
        )
    }
    ordered = _claim_fit_order(candidates, assessments)
    assert ordered == tuple(candidates[i].item_id for i in (1, 3, 4, 0, 2))
    assert _claim_fit_order(candidates, assessments, reviewed=True) == ordered
    direct = candidates[1].model_copy(update={"title": "A study", "snippet": "A study"})
    assert early_read_eligible(direct, assessments[direct.item_id], already_owned=False)
    assert not early_read_eligible(direct, assessments[direct.item_id], already_owned=True)
    assert not early_read_eligible(candidates[1], assessments[direct.item_id], already_owned=False)
    assert not early_read_eligible(
        candidates[0], assessments[candidates[0].item_id], already_owned=False
    )


def test_one_slot_does_not_invert_direct_claim_fit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_v3_budget
    from test_v3_budget import Adapter

    from researchassistant.agents import v3_selection
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )
    from researchassistant.contracts.v3_discovery import V3ScoutItem
    from researchassistant.contracts.v3_settings import V3Setting, V3Settings

    original_settings = test_v3_budget.settings

    def claim_fit_settings() -> V3Settings:
        settings = original_settings()
        return settings.model_copy(
            update={
                "ranking": (V3Setting(name="scout.claim_fit_v1", value=True),),
            }
        )

    monkeypatch.setattr(test_v3_budget, "settings", claim_fit_settings)
    with owner(tmp_path / "one-slot.db") as budget:
        direction = budget.run.settings.directions.enabled_directions[0]
        candidates = tuple(
            ScoutCandidate(
                item_id=uuid4(),
                direction=direction,
                title="A study",
                snippet=("A study found no effect." if i == 0 else "A study found an effect."),
                source_url=f"https://example.org/{i}",
            )
            for i in range(2)
        )
        assessments = {
            candidate.item_id: V3ScoutItem(
                item_id=candidate.item_id,
                decision="retrieve",
                rationale="Claim fit",
                estimate=estimate,
                reference_field="snippet",
                reference_text=candidate.snippet,
            )
            for candidate, estimate in zip(
                candidates, ("contrary", "likely_direct_support"), strict=True
            )
        }

        class Selector(Adapter):
            def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
                self.sends += 1
                return V2SourceSelectionModelOutput(
                    recommendations=(
                        V2SourceSelectionRecommendation(
                            source_id=candidates[0].item_id, rationale="More diverse"
                        ),
                    )
                )

        provider = Selector(budget)
        monkeypatch.setattr(
            v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups))
        )
        order = v3_selection.prioritize_frontier(
            budget,
            action_id=uuid4(),
            round_number=6,
            candidates=candidates,
            gaps=(),
            steps=tuple(pair(budget) for _ in candidates),
            provider=provider,
            assessments=assessments,
        )
        assert order == (candidates[1].item_id, candidates[0].item_id)
        assert provider.sends == 1


def test_oversized_selector_uses_complete_claim_fit_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_v3_budget
    from test_v3_budget import Adapter, snapshot

    from researchassistant.agents import v3_selection
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.v3_discovery import V3ScoutItem
    from researchassistant.contracts.v3_settings import V3Setting, V3Settings

    original_settings = test_v3_budget.settings

    def small_selector_settings() -> V3Settings:
        settings = original_settings()
        return settings.model_copy(
            update={
                "ranking": (V3Setting(name="scout.claim_fit_v1", value=True),),
                "round_limits": settings.round_limits.model_copy(
                    update={"selection_input_tokens": 1}
                ),
            }
        )

    monkeypatch.setattr(test_v3_budget, "settings", small_selector_settings)
    with owner(tmp_path / "oversized.db") as budget:
        direction = budget.run.settings.directions.enabled_directions[0]
        candidates = tuple(
            ScoutCandidate(
                item_id=uuid4(), direction=direction, source_url=f"https://example.org/{i}"
            )
            for i in range(3)
        )
        assessments = {
            candidates[1].item_id: V3ScoutItem(
                item_id=candidates[1].item_id,
                decision="retrieve",
                rationale="Direct",
                estimate="likely_direct_support",
                reference_field="snippet",
                reference_text="Study",
            )
        }
        provider = Adapter(budget)
        args = dict(
            action_id=uuid4(),
            round_number=6,
            candidates=candidates,
            gaps=(),
            steps=tuple(pair(budget) for _ in candidates),
            provider=provider,
            assessments=assessments,
        )
        expected = (candidates[1].item_id, candidates[0].item_id, candidates[2].item_id)
        before = snapshot(budget)
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert snapshot(budget) == before
        assert provider.sends == 0


def test_oversized_selector_sends_fitting_prefix_and_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_v3_budget
    from test_v3_budget import Adapter

    from researchassistant.agents import v3_selection
    from researchassistant.common.resources import prompt_resource
    from researchassistant.contracts.research_discovery import ScoutCandidate
    from researchassistant.contracts.research_selection import (
        V2SourceSelectionModelOutput,
        V2SourceSelectionRecommendation,
    )
    from researchassistant.contracts.v3_settings import V3Settings
    from researchassistant.providers.llm import (
        GenerationSettings,
        load_prompt_file,
        render_stage_prompt,
    )

    original_settings = test_v3_budget.settings
    direction = original_settings().directions.enabled_directions[0]
    candidates = tuple(
        ScoutCandidate(
            item_id=uuid4(),
            direction=direction,
            source_url=f"https://example.org/{i}",
            abstract="A" * 500,
        )
        for i in range(4)
    )
    # Measure the same complete rendered request used by selection, then freeze
    # a limit that admits two whole records but excludes all four.
    with owner(tmp_path / "measure.db") as budget:
        stage = LLMStage.SOURCE_SELECTION
        prompt = load_prompt_file(
            prompt_resource("v3_source_selection_v1.md"), expected_stage=stage
        )
        data = v3_selection.FrontierInput(
            claim=budget.run.raw_claim, candidates=candidates[:2], gaps=()
        )
        request = LLMRequest(
            run_id=budget.run.run_id,
            stage=stage,
            prompt=prompt,
            rendered_prompt=render_stage_prompt(prompt, data, V2SourceSelectionModelOutput),
            input_artifact=data,
            input_artifact_ids=tuple(c.item_id for c in candidates[:2]),
            requested_output_type=V2SourceSelectionModelOutput,
            model_alias=budget.routing.preflight().for_stage(stage).logical_alias,
            generation=GenerationSettings(temperature=None),
        )
        input_limit = budget.model_work(request, owner=uuid4(), round_number=6).bound.input_tokens

    def prefix_settings() -> V3Settings:
        settings = original_settings()
        return settings.model_copy(
            update={
                "round_limits": settings.round_limits.model_copy(
                    update={"selection_input_tokens": input_limit}
                ),
            }
        )

    monkeypatch.setattr(test_v3_budget, "settings", prefix_settings)
    monkeypatch.setattr(v3_selection, "frontier_capacity", lambda b, groups: min(1, len(groups)))
    with owner(tmp_path / "prefix.db") as budget:

        class Selector(Adapter):
            def generate(self, request: LLMRequest) -> V2SourceSelectionModelOutput:
                self.sends += 1
                assert request.input_artifact_ids == tuple(c.item_id for c in candidates[:2])
                return V2SourceSelectionModelOutput(
                    recommendations=(
                        V2SourceSelectionRecommendation(
                            source_id=candidates[1].item_id, rationale="Direct"
                        ),
                    )
                )

        provider = Selector(budget)
        args = dict(
            action_id=uuid4(),
            round_number=6,
            candidates=candidates,
            gaps=(),
            steps=tuple(pair(budget) for _ in candidates),
            provider=provider,
        )
        expected = (
            candidates[1].item_id,
            candidates[0].item_id,
            candidates[2].item_id,
            candidates[3].item_id,
        )
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert v3_selection.prioritize_frontier(budget, **args) == expected
        assert provider.sends == 1
