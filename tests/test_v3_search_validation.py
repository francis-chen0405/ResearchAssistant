"""Search proposals must compile before their model attempt is marked complete."""

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel
from test_v3_coordinator import admit, capacity, next_round, session

from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.query_planning import V2QueryConceptGroup, V2QueryConcepts
from researchassistant.contracts.v3_transition import SearchAnswer, SearchProposal
from researchassistant.providers.llm import LLMRequest, LLMStage


def test_long_initial_claim_uses_a_bounded_exact_focus() -> None:
    from researchassistant.agents.v2_coverage import claim_component_focus
    from researchassistant.agents.v3_search import _bounded_initial_focus
    from researchassistant.contracts.query_planning import V2InitialPlannerConceptsOutput
    from researchassistant.contracts.research_coverage import (
        V2ClaimCoverageDimension,
        V2InitialPlannerClaimComponent,
    )

    claim = "Observed exposure is associated with measured outcomes. " * 30
    response = V2InitialPlannerConceptsOutput(
        queries=(
            V2QueryConcepts(
                purpose="broad", required_concepts=(V2QueryConceptGroup(concept="exposure"),)
            ),
        )
    )
    with pytest.raises(ValueError):
        claim_component_focus(claim, response.claim_coverage_focus, require_exact_components=True)
    fixed = _bounded_initial_focus(claim, response)
    focus = claim_component_focus(claim, fixed.claim_coverage_focus, require_exact_components=True)
    assert len(focus[0].claim_component) <= 500
    assert focus[0].claim_component in claim

    supplied = response.model_copy(
        update={
            "claim_coverage_focus": (
                V2InitialPlannerClaimComponent(
                    dimension=V2ClaimCoverageDimension.EFFECT_OR_ASSOCIATION,
                    claim_component="measured outcomes",
                ),
            )
        }
    )
    assert _bounded_initial_focus(claim, supplied) == supplied


def test_coordinator_does_not_convert_integrity_errors_to_recoverable_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import researchassistant.research.v3_coordinator as coordinator
    from researchassistant.contracts.v3_common import IncompatibleRun

    with session(tmp_path / "integrity.db", uuid4()) as (owner, _):
        for error in (ValueError("corrupt journal"), IncompatibleRun("changed authority")):

            def fail(*args: object, error: Exception = error, **kwargs: object) -> None:
                raise error

            monkeypatch.setattr(coordinator, "transition", fail)
            with pytest.raises(type(error), match=str(error)):
                owner._plan(capacity(owner.budget, 1), True)
        assert not owner.director.checkpoint().rounds


@pytest.mark.parametrize("field", ["concept", "alias", "method", "outcome"])
def test_uncompilable_search_is_measured_and_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    # Exercise the journal and admission with a disposable local database and
    # fake provider. No external model or discovery calls are made.
    with session(tmp_path / "search.db", uuid4()) as (owner, roles):
        first = next_round(owner, 1)
        original = roles.generate
        attempts = 0
        long = " ".join(["word"] * (17 if field == "concept" else 16))

        def generate(request: LLMRequest) -> BaseModel:
            nonlocal attempts
            if request.stage != LLMStage.SEARCH_AGENT:
                return original(request)
            attempts += 1
            brief = request.input_artifact
            group = V2QueryConceptGroup(
                concept=long if attempts == 1 and field == "concept" else "measured effects",
                aliases=(long,) if attempts == 1 and field == "alias" else (),
            )
            return SearchAnswer(
                queries=(
                    SearchProposal(
                        gap_id=brief.priorities[0].gap_id,
                        provider=DiscoveryProvider.EXA,
                        concepts=V2QueryConcepts(
                            purpose="gap",
                            required_concepts=(group,),
                            methods=(long,) if attempts == 1 and field == "method" else (),
                            outcomes=(long,) if attempts == 1 and field == "outcome" else (),
                        ),
                    ),
                )
            )

        monkeypatch.setattr(roles, "generate", generate)
        second = next_round(owner, 2)
        assert first.number == 1 and second.number == 2 and attempts == 2
        finishes = owner.director.checkpoint().budget.finishes
        search_finishes = [f for f in finishes if f.validation_code == "semantic_validation"]
        assert len(search_finishes) == 1
        assert search_finishes[0].state == "invalid_output"
        assert search_finishes[0].result_json is None
        assert not any(
            q.work.stage == "search_agent"
            for hold in owner.director.checkpoint().budget.holds
            for q in hold.quotes
        )
        assert "measured effects" in second.searches[0].compiled.query_text


def test_valid_search_sibling_survives_uncompilable_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session(tmp_path / "siblings.db", uuid4()) as (owner, roles):
        next_round(owner, 1)
        original = roles.generate
        attempts = 0

        def generate(request: LLMRequest) -> BaseModel:
            nonlocal attempts
            if request.stage != LLMStage.SEARCH_AGENT:
                return original(request)
            attempts += 1
            gap = request.input_artifact.priorities[0].gap_id
            return SearchAnswer(
                queries=tuple(
                    SearchProposal(
                        gap_id=gap,
                        provider=DiscoveryProvider.EXA,
                        concepts=V2QueryConcepts(
                            purpose="gap", required_concepts=(V2QueryConceptGroup(concept=text),)
                        ),
                    )
                    for text in (" ".join(["word"] * 17), "measured effects")
                )
            )

        monkeypatch.setattr(roles, "generate", generate)
        second = next_round(owner, 2)
        assert attempts == 1
        assert len(second.searches) == 1
        assert "measured effects" in second.searches[0].compiled.query_text
        assert second.searches[0].compiled.conceptual_query.identity_key == "search/2/1"


def test_exhausted_followup_releases_existing_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session(tmp_path / "partial.db", uuid4()) as (owner, roles):
        first = next_round(owner, 1)
        admit(owner, first)
        original = roles.generate
        attempts = 0

        def generate(request: LLMRequest) -> BaseModel:
            nonlocal attempts
            if request.stage != LLMStage.SEARCH_AGENT:
                return original(request)
            attempts += 1
            return SearchAnswer(
                queries=(
                    SearchProposal(
                        gap_id=request.input_artifact.priorities[0].gap_id,
                        provider=DiscoveryProvider.EXA,
                        concepts=V2QueryConcepts(
                            purpose="gap",
                            required_concepts=(
                                V2QueryConceptGroup(concept=" ".join(["word"] * 17)),
                            ),
                        ),
                    ),
                )
            )

        monkeypatch.setattr(roles, "generate", generate)
        c = capacity(owner.budget, 2)
        review = owner.advance(c)
        assert review and review.result().authorization
        planning = owner.advance(c)
        assert planning and planning.result() is None
        assert attempts == 2
        assert owner.reconcile().reason == "no_path"
        assert owner.release().publication


def test_exhausted_director_releases_existing_evidence(tmp_path: Path) -> None:
    from test_v3_budget import usage

    from researchassistant.contracts.model_contracts import ModelUsageMetadata
    from researchassistant.providers.mimo import MimoFailureCode, MimoProviderError

    with session(tmp_path / "director-partial.db", uuid4()) as (owner, _):
        first = next_round(owner, 1)
        admit(owner, first)

        class Malformed:
            sends = 0

            def generate(self, request: LLMRequest) -> BaseModel:
                self.sends += 1
                raise MimoProviderError(MimoFailureCode.SCHEMA, "invalid response", retryable=True)

            def failure_usage_for(self) -> ModelUsageMetadata | None:
                return usage()

        provider = Malformed()
        owner.director.provider = provider
        c = capacity(owner.budget, 2)
        review = owner.advance(c)
        assert review and review.result().rejected == "invalid"
        assert owner.advance(c) is None
        assert provider.sends == 2
        assert owner.reconcile().reason == "no_path"
        assert owner.release().publication
