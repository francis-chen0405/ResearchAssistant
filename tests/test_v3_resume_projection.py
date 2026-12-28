"""Offline checks for reconstructing desktop resume inputs from saved settings."""

from test_v3_execution_settings import settings

from researchassistant.api.live_progress import _v3_resume_settings
from researchassistant.contracts.model_contracts import ResearchControls, ResearchMode
from researchassistant.contracts.v3_common import digest


def test_resume_projection_preserves_saved_inputs() -> None:
    original = settings()
    controls = ResearchControls(
        seed_expansion_enabled=True,
        research_mode=ResearchMode.BALANCED,
        metadata_depth=30,
        scholarly_search_mode="lexical",
    )
    encoded = controls.canonical_json()
    saved = original.model_copy(
        update={
            "product_controls_json": encoded,
            "controls_fingerprint": digest(encoded),
            "expansion_permissions": original.expansion_permissions.model_copy(
                update={"citation_providers": ()}
            ),
        }
    )
    resume = _v3_resume_settings(saved)
    assert resume is not None
    assert resume.controls == controls
    assert resume.directions == saved.directions
    assert resume.semantic_retrieval == saved.local_retrieval.embedding_enabled
    assert resume.max_tokens == saved.round_limits.model_tokens_per_run
    assert resume.max_llm_calls == saved.round_limits.physical_calls_per_run
    assert resume.max_cost_usd == saved.budgets.max_model_cost_usd
    choices = {route.stage: route.choice for route in saved.routes}
    selected = resume.stage_models.model_dump(mode="json")
    assert {stage: choices[stage] for stage in selected} == selected
    assert choices["synthesizer"] == selected["analyst"]
    assert choices["reviewer"] == selected["research_director"]
    changed = tuple(
        route.model_copy(update={"choice": selected["scout"]})
        if route.stage == "synthesizer"
        else route
        for route in saved.routes
    )
    assert _v3_resume_settings(saved.model_copy(update={"routes": changed})) is None


def test_resume_projection_does_not_invent_missing_or_unsupported_settings() -> None:
    original = settings()
    assert _v3_resume_settings(original) is None
    controls = ResearchControls(seed_expansion_enabled=True, research_mode=ResearchMode.BALANCED)
    encoded = controls.canonical_json()
    saved = original.model_copy(
        update={"product_controls_json": encoded, "controls_fingerprint": digest(encoded)}
    )
    assert _v3_resume_settings(saved) is None
